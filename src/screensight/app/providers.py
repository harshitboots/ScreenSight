"""Chat providers for the desktop app. The user picks one and a model.

Every provider exposes the same small interface the server uses:

    ask(text, image_jpeg) -> Iterator[event]   # delta* then done | error | stopped
    reset()                                     # forget the conversation
    stop()                                      # abort the current answer
    busy: bool

Kinds:
- ``claude-code``  local Claude Code login (subscription), see assistant.py
- ``codex``        local Codex CLI login (ChatGPT subscription)
- ``anthropic``    Anthropic Messages API with an API key
- ``openai-compat`` any OpenAI-style /chat/completions endpoint: OpenAI,
  Google Gemini, OpenRouter, Ollama, LM Studio, Groq, ... (key + base URL)

HTTP providers keep the conversation in memory. Only the most recent
screenshot is re-sent each turn; older ones are replaced by a placeholder so
cost doesn't grow with every message.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..config import BASE_DIR
from . import keystore
from .assistant import SYSTEM_PROMPT, Assistant

MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,128}$")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TIMEOUT = 180


class Provider(Protocol):
    busy: bool

    def ask(self, text: str, image_jpeg: bytes | None = None) -> Iterator[dict]: ...
    def reset(self) -> None: ...
    def stop(self) -> None: ...


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    label: str
    kind: str  # claude-code | codex | anthropic | openai-compat
    tagline: str
    default_model: str = ""
    suggestions: tuple[str, ...] = ()
    needs_key: bool = False
    key_env: str | None = None
    key_url: str | None = None
    base_url: str | None = None
    base_url_editable: bool = False
    beta: bool = False


PROVIDERS: tuple[ProviderInfo, ...] = (
    ProviderInfo(
        id="claude-code",
        label="Claude Code",
        kind="claude-code",
        tagline="Uses your Claude subscription. No key needed.",
        suggestions=(
            "opus",
            "sonnet",
            "haiku",
            "claude-opus-5-5",
            "claude-sonnet-5-5",
            "claude-haiku-5-5",
            "claude-fable-5-2",
        ),
    ),
    ProviderInfo(
        id="anthropic",
        label="Anthropic API",
        kind="anthropic",
        tagline="Claude models with your own API key.",
        default_model="claude-sonnet-5-5",
        suggestions=(
            "claude-opus-5-5",
            "claude-sonnet-5-5",
            "claude-haiku-5-5",
            "claude-fable-5-2",
        ),
        needs_key=True,
        key_env="ANTHROPIC_API_KEY",
        key_url="https://console.anthropic.com/settings/keys",
        base_url="https://api.anthropic.com",
    ),
    ProviderInfo(
        id="openai",
        label="OpenAI",
        kind="openai-compat",
        tagline="GPT models with your OpenAI API key.",
        needs_key=True,
        key_env="OPENAI_API_KEY",
        key_url="https://platform.openai.com/api-keys",
        base_url="https://api.openai.com/v1",
    ),
    ProviderInfo(
        id="gemini",
        label="Google Gemini",
        kind="openai-compat",
        tagline="Gemini models with a Google AI Studio key.",
        needs_key=True,
        key_env="GEMINI_API_KEY",
        key_url="https://aistudio.google.com/apikey",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
    ),
    ProviderInfo(
        id="openrouter",
        label="OpenRouter",
        kind="openai-compat",
        tagline="Hundreds of models behind one key.",
        needs_key=True,
        key_env="OPENROUTER_API_KEY",
        key_url="https://openrouter.ai/keys",
        base_url="https://openrouter.ai/api/v1",
    ),
    ProviderInfo(
        id="ollama",
        label="Ollama (local)",
        kind="openai-compat",
        tagline="Free, private, runs on your PC. Needs a vision model.",
        base_url="http://localhost:11434/v1",
        base_url_editable=True,
    ),
    ProviderInfo(
        id="custom",
        label="Custom endpoint",
        kind="openai-compat",
        tagline="Any OpenAI-compatible API: LM Studio, Groq, Azure…",
        needs_key=False,
        base_url="",
        base_url_editable=True,
    ),
    ProviderInfo(
        id="codex",
        label="Codex CLI",
        kind="codex",
        tagline="Uses your ChatGPT login via the Codex CLI.",
        beta=True,
    ),
)

BY_ID = {p.id: p for p in PROVIDERS}


class ProviderError(Exception):
    pass


def valid_model(model: str) -> bool:
    return model == "" or bool(MODEL_RE.match(model))


# ── HTTP helpers ────────────────────────────────────────────────────────────


def _http_error_message(err: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(err.read().decode("utf-8", "replace"))
    except ValueError:
        body = None
    detail = None
    if isinstance(body, dict):
        e = body.get("error")
        if isinstance(e, dict):
            detail = e.get("message")
        elif isinstance(e, str):
            detail = e
        detail = detail or body.get("message")
    if isinstance(body, list) and body and isinstance(body[0], dict):
        detail = (body[0].get("error") or {}).get("message")
    hints = {
        401: "The API key was rejected. Check it in Settings.",
        403: "This key isn't allowed to use that model.",
        404: "Model or endpoint not found. Check the model name and base URL.",
        429: "Rate limit or quota reached on this account.",
    }
    base = hints.get(err.code, f"The provider returned HTTP {err.code}.")
    return f"{base} {detail}".strip() if detail else base


def _open(req: urllib.request.Request, timeout: int = _TIMEOUT) -> Any:
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as err:
        raise ProviderError(_http_error_message(err)) from None
    except urllib.error.URLError as err:
        host = urllib.request.urlparse(req.full_url).netloc
        raise ProviderError(f"Can't reach {host}: {err.reason}") from None
    except TimeoutError:
        raise ProviderError("The provider took too long to respond.") from None


def _sse_data(resp: Any, cancel: threading.Event) -> Iterator[str]:
    for raw in resp:
        if cancel.is_set():
            return
        line = raw.decode("utf-8", "replace").strip()
        if line.startswith("data:"):
            yield line[5:].strip()


@dataclass
class _Turn:
    role: str
    text: str
    image: bytes | None = None


@dataclass
class _HttpProvider:
    """Shared conversation + cancellation for API providers."""

    info: ProviderInfo
    model: str
    api_key: str | None
    base_url: str
    busy: bool = False
    history: list[_Turn] = field(default_factory=list)
    _cancel: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _resp: Any = None

    def reset(self) -> None:
        self.stop()
        self.history.clear()

    def stop(self) -> None:
        self._cancel.set()
        resp = self._resp
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    def _latest_image_index(self) -> int:
        for i in range(len(self.history) - 1, -1, -1):
            if self.history[i].image is not None:
                return i
        return -1

    def _stream(self, req: urllib.request.Request) -> Iterator[str]:
        raise NotImplementedError

    def _request(self) -> urllib.request.Request:
        raise NotImplementedError

    def ask(self, text: str, image_jpeg: bytes | None = None) -> Iterator[dict]:
        if not self._lock.acquire(blocking=False):
            yield {"type": "error", "error": "Still answering the previous message."}
            return
        self.busy = True
        self._cancel.clear()
        self.history.append(_Turn("user", text, image_jpeg))
        reply: list[str] = []
        try:
            if self.info.needs_key and not self.api_key:
                raise ProviderError(f"No API key for {self.info.label}. Add one in Settings.")
            if not self.model:
                raise ProviderError(f"Choose a model for {self.info.label} in Settings.")
            req = self._request()
            self._resp = _open(req)
            with self._resp:
                for piece in self._stream(self._resp):
                    reply.append(piece)
                    yield {"type": "delta", "text": piece}
            if self._cancel.is_set():
                yield {"type": "stopped"}
            else:
                yield {"type": "done"}
        except ProviderError as err:
            self.history.pop()  # let the user retry the same message
            yield {"type": "error", "error": str(err)}
            return
        except (OSError, ValueError) as err:
            if self._cancel.is_set():
                yield {"type": "stopped"}
            else:
                self.history.pop()
                yield {"type": "error", "error": f"Connection problem: {err}"}
                return
        finally:
            self._resp = None
            self.busy = False
            self._lock.release()
        if reply:
            self.history.append(_Turn("assistant", "".join(reply)))


class AnthropicProvider(_HttpProvider):
    def _request(self) -> urllib.request.Request:
        latest = self._latest_image_index()
        messages = []
        for i, turn in enumerate(self.history):
            if turn.role == "user" and turn.image is not None and i == latest:
                content: Any = [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": base64.b64encode(turn.image).decode("ascii"),
                        },
                    },
                    {"type": "text", "text": turn.text},
                ]
            elif turn.image is not None:
                content = f"[earlier screenshot omitted]\n{turn.text}"
            else:
                content = turn.text
            messages.append({"role": turn.role, "content": content})
        body = {
            "model": self.model,
            "max_tokens": 4096,
            "system": SYSTEM_PROMPT,
            "messages": messages,
            "stream": True,
        }
        return urllib.request.Request(
            self.base_url.rstrip("/") + "/v1/messages",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "x-api-key": self.api_key or "",
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            method="POST",
        )

    def _stream(self, resp: Any) -> Iterator[str]:
        for data in _sse_data(resp, self._cancel):
            try:
                event = json.loads(data)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "content_block_delta" and event["delta"].get("type") == "text_delta":
                yield event["delta"]["text"]
            elif kind == "error":
                raise ProviderError((event.get("error") or {}).get("message", "API error"))
            elif kind == "message_stop":
                return


class OpenAICompatProvider(_HttpProvider):
    def _request(self) -> urllib.request.Request:
        if not self.base_url:
            raise ProviderError("Set the base URL for this endpoint in Settings.")
        latest = self._latest_image_index()
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for i, turn in enumerate(self.history):
            if turn.role == "user" and turn.image is not None and i == latest:
                data_url = "data:image/jpeg;base64," + base64.b64encode(turn.image).decode("ascii")
                content: Any = [
                    {"type": "text", "text": turn.text},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ]
            elif turn.image is not None:
                content = f"[earlier screenshot omitted]\n{turn.text}"
            else:
                content = turn.text
            messages.append({"role": turn.role, "content": content})
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.info.id == "openrouter":
            headers["X-Title"] = "ScreenSight"
        body = {"model": self.model, "messages": messages, "stream": True}
        return urllib.request.Request(
            self.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )

    def _stream(self, resp: Any) -> Iterator[str]:
        for data in _sse_data(resp, self._cancel):
            if data == "[DONE]":
                return
            try:
                event = json.loads(data)
            except ValueError:
                continue
            if event.get("error"):
                err = event["error"]
                raise ProviderError(err.get("message") if isinstance(err, dict) else str(err))
            for choice in event.get("choices") or []:
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    yield piece


# ── Codex CLI ───────────────────────────────────────────────────────────────


def find_codex() -> str | None:
    return shutil.which("codex")


class CodexProvider:
    """One ``codex exec`` per turn, read-only sandbox, prompt over stdin.

    Codex CLI keeps no memory between ``exec`` calls here, so recent turns are
    replayed as text. Answers arrive in one piece (no token streaming).
    """

    def __init__(self, model: str = "") -> None:
        self.model = model
        self.busy = False
        self.history: list[_Turn] = []
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._stopped = False

    def reset(self) -> None:
        self.stop()
        self.history.clear()

    def stop(self) -> None:
        self._stopped = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    def _prompt(self, text: str) -> str:
        lines = [SYSTEM_PROMPT, ""]
        recent = self.history[-8:]
        if recent:
            lines.append("Conversation so far:")
            for turn in recent:
                who = "User" if turn.role == "user" else "Assistant"
                lines.append(f"{who}: {turn.text}")
            lines.append("")
        lines.append(f"User: {text}")
        lines.append("Answer the user's latest message. Do not run commands or edit files.")
        return "\n".join(lines)

    def ask(self, text: str, image_jpeg: bytes | None = None) -> Iterator[dict]:
        if not self._lock.acquire(blocking=False):
            yield {"type": "error", "error": "Still answering the previous message."}
            return
        self.busy = True
        self._stopped = False
        workdir = BASE_DIR / "assistant"
        workdir.mkdir(parents=True, exist_ok=True)
        out_file = workdir / "codex-reply.txt"
        img_file = workdir / "codex-frame.jpg"
        try:
            exe = find_codex()
            if exe is None:
                yield {
                    "type": "error",
                    "error": "Codex CLI isn't installed. Run `npm install -g @openai/codex`, "
                    "then `codex` once to sign in.",
                }
                return
            cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only"]
            cmd += ["--output-last-message", str(out_file)]
            if self.model:
                cmd += ["--model", self.model]
            if image_jpeg is not None:
                img_file.write_bytes(image_jpeg)
                cmd += ["--image", str(img_file)]
            cmd.append("-")  # read the prompt from stdin
            out_file.unlink(missing_ok=True)
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(workdir),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            try:
                _out, err = self._proc.communicate(self._prompt(text), timeout=_TIMEOUT * 2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                yield {"type": "error", "error": "Codex took too long to answer."}
                return
            if self._stopped:
                yield {"type": "stopped"}
                return
            reply = out_file.read_text(encoding="utf-8").strip() if out_file.exists() else ""
            if self._proc.returncode != 0 or not reply:
                tail = " ".join((err or "").strip().splitlines()[-3:])
                yield {"type": "error", "error": f"Codex failed. {tail}".strip()}
                return
            self.history.append(_Turn("user", text))
            self.history.append(_Turn("assistant", reply))
            yield {"type": "delta", "text": reply}
            yield {"type": "done"}
        finally:
            img_file.unlink(missing_ok=True)  # never leave a screenshot behind
            out_file.unlink(missing_ok=True)
            self._proc = None
            self.busy = False
            self._lock.release()


# ── factory, status, model lists ───────────────────────────────────────────


def resolve_base_url(info: ProviderInfo, overrides: dict[str, str]) -> str:
    if info.base_url_editable:
        return (overrides.get(info.id) or info.base_url or "").strip()
    return info.base_url or ""


def make_provider(
    provider_id: str, model: str, base_urls: dict[str, str] | None = None
) -> Provider:
    info = BY_ID.get(provider_id, BY_ID["claude-code"])
    model = model or info.default_model
    if info.kind == "claude-code":
        return Assistant(model=model or None)
    if info.kind == "codex":
        return CodexProvider(model=model)
    key = keystore.get_key(info.id, info.key_env)
    base = resolve_base_url(info, base_urls or {})
    cls = AnthropicProvider if info.kind == "anthropic" else OpenAICompatProvider
    return cls(info=info, model=model, api_key=key, base_url=base)


def status(info: ProviderInfo, base_urls: dict[str, str] | None = None) -> dict[str, Any]:
    """Readiness of one provider for the settings screen (never the key itself)."""
    key = keystore.key_status(info.id, info.key_env)
    overrides = base_urls or {}
    if info.kind == "claude-code":
        ok, detail = Assistant.check()
        state, note = ("ready", "Signed-in Claude Code") if ok else ("missing", detail)
    elif info.kind == "codex":
        state, note = (
            ("ready", "Codex CLI found") if find_codex() else ("missing", "Codex CLI not installed")
        )
    elif info.needs_key:
        state, note = ("ready", key["hint"]) if key["source"] else ("key", "API key needed")
    elif info.id == "ollama":
        # A custom URL may point at Ollama on another machine; otherwise it
        # has to be installed here.
        if overrides.get("ollama") or shutil.which("ollama"):
            state, note = "ready", "No key required"
        else:
            state, note = "missing", "Ollama isn't installed (get it from ollama.com)"
    elif not resolve_base_url(info, overrides):
        state, note = "setup", "Base URL needed"
    else:
        state, note = "ready", "No key required"
    return {
        "id": info.id,
        "label": info.label,
        "kind": info.kind,
        "tagline": info.tagline,
        "default_model": info.default_model,
        "suggestions": list(info.suggestions),
        "needs_key": info.needs_key,
        "accepts_key": info.kind in ("anthropic", "openai-compat"),
        "key_source": key["source"],
        "key_hint": key["hint"],
        "key_url": info.key_url,
        "base_url": info.base_url,
        "base_url_editable": info.base_url_editable,
        "beta": info.beta,
        "state": state,
        "note": note,
    }


_SKIP_MODEL = re.compile(
    r"embed|tts|whisper|dall-e|moderation|transcribe|realtime|audio|search|davinci|babbage|"
    r"image-|imagen|aqa|veo",
    re.IGNORECASE,
)


def list_models(provider_id: str, base_urls: dict[str, str] | None = None) -> list[str]:
    """Live model list from the provider, so names never go stale."""
    info = BY_ID[provider_id]
    if info.kind in ("claude-code", "codex"):
        return list(info.suggestions)
    key = keystore.get_key(info.id, info.key_env)
    if info.needs_key and not key:
        raise ProviderError(f"Add your {info.label} API key first.")
    base = resolve_base_url(info, base_urls or {}).rstrip("/")
    if not base:
        raise ProviderError("Set the base URL first.")
    if info.kind == "anthropic":
        req = urllib.request.Request(
            base + "/v1/models?limit=100",
            headers={"x-api-key": key or "", "anthropic-version": "2023-06-01"},
        )
    else:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        req = urllib.request.Request(base + "/models", headers=headers)
    with _open(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    ids = []
    for item in data.get("data") or data.get("models") or []:
        mid = str(item.get("id") or item.get("name") or "")
        mid = mid.removeprefix("models/")
        if mid and not _SKIP_MODEL.search(mid):
            ids.append(mid)
    return sorted(set(ids))
