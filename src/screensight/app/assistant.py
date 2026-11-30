"""Chat backend for the desktop app: a long-lived headless Claude Code process.

Why Claude Code instead of the raw API: it reuses the login the user already
has (Pro/Max subscription or API key), so the app needs no key of its own.

Privacy choices, all deliberate:
- ``--no-session-persistence``: the conversation (including screenshots) lives
  only in the child process's memory. Nothing is written to Claude Code's
  transcript directory, which keeps the "no screenshots accumulate" invariant.
- ``--tools ""`` and ``--strict-mcp-config``: the assistant can only read what
  we send it. It cannot run commands, read files or call MCP servers.
- The screenshot is passed inline as an image block, never as a file path.
- The user's text goes over stdin as JSON, never through a shell or argv.
"""

from __future__ import annotations

import base64
import collections
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

from ..config import BASE_DIR

SYSTEM_PROMPT = (
    "You are ScreenSight Assistant, a friendly desktop copilot that lives in a small "
    "chat window next to the user's work. With most messages the user attaches a "
    "screenshot of one of their monitors. Use it to give precise, practical guidance: "
    "name the exact button, menu, tab or field and say where it is on screen "
    "(for example 'top-right', 'left sidebar', 'below the cell output'). "
    "Prefer short numbered steps (one to five), then tell the user to send the next "
    "screenshot once they have done them. Quote error messages you can see and explain "
    "the fix. You can only see; you cannot click or type, so never say you did. "
    "If the screenshot shows secrets such as API keys, access tokens or passwords, "
    "warn the user and never repeat them. If you need to see the screen and no "
    "screenshot is attached, ask the user to turn on screen sharing. "
    "Keep a warm, concise tone and use Markdown."
)

# Environment variables that make a child `claude` think it is nested inside
# another Claude Code session (e.g. when the app is started from its terminal).
_NESTING_ENV_VARS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_claude() -> str | None:
    """Locate the Claude Code executable.

    On Windows the npm shim is a ``.cmd`` batch file; running user-influenced
    processes through cmd.exe is fragile, so prefer the native ``claude.exe``
    the shim points at.
    """
    override = os.environ.get("SCREENSIGHT_CLAUDE", "").strip()
    if override:
        return override if Path(override).exists() else None

    if sys.platform == "win32":
        exe = shutil.which("claude.exe")
        if exe:
            return exe
        shim = shutil.which("claude")
        if shim:
            native = (
                Path(shim).parent
                / "node_modules"
                / "@anthropic-ai"
                / "claude-code"
                / "bin"
                / "claude.exe"
            )
            if native.exists():
                return str(native)
        local = Path.home() / ".local" / "bin" / "claude.exe"
        return str(local) if local.exists() else None

    return shutil.which("claude")


def build_command(exe: str, model: str | None = None) -> list[str]:
    cmd = [
        exe,
        "-p",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--tools",
        "",
        "--append-system-prompt",
        SYSTEM_PROMPT,
    ]
    if model:
        cmd += ["--model", model]
    return cmd


def build_user_message(text: str, image_jpeg: bytes | None) -> str:
    content: list[dict] = []
    if image_jpeg is not None:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.b64encode(image_jpeg).decode("ascii"),
                },
            }
        )
    content.append({"type": "text", "text": text})
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}})


def parse_event(line: str) -> dict | None:
    """Map one stream-json line from Claude Code to an app event, or None."""
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    kind = data.get("type")
    if kind == "stream_event":
        event = data.get("event") or {}
        delta = event.get("delta") or {}
        if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            return {"type": "delta", "text": delta.get("text", "")}
        return None
    if kind == "system" and data.get("subtype") == "init":
        return {"type": "ready", "model": data.get("model")}
    if kind == "result":
        if data.get("is_error"):
            message = data.get("result") or data.get("subtype") or "unknown error"
            return {"type": "error", "error": str(message)}
        return {"type": "done"}
    return None


class Assistant:
    """One conversation = one child process. ``reset()`` starts a new one."""

    def __init__(self, model: str | None = None) -> None:
        self.model = model
        self._proc: subprocess.Popen[str] | None = None
        self._stderr: collections.deque[str] = collections.deque(maxlen=20)
        self._lock = threading.Lock()
        self.busy = False

    # ── availability ────────────────────────────────────────────────────
    @staticmethod
    def check() -> tuple[bool, str]:
        exe = find_claude()
        if exe is None:
            return (
                False,
                (
                    "Claude Code isn't installed. Install it with "
                    "`npm install -g @anthropic-ai/claude-code`, run `claude` once to sign in, "
                    "then reopen ScreenSight."
                ),
            )
        return True, exe

    # ── process management ─────────────────────────────────────────────
    def _start(self) -> subprocess.Popen[str]:
        exe = find_claude()
        if exe is None:
            raise FileNotFoundError("claude executable not found")
        workdir = BASE_DIR / "assistant"
        workdir.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k not in _NESTING_ENV_VARS}
        proc = subprocess.Popen(
            build_command(exe, self.model),
            cwd=str(workdir),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=_NO_WINDOW,
        )
        self._stderr.clear()
        threading.Thread(target=self._drain_stderr, args=(proc,), daemon=True).start()
        return proc

    def _drain_stderr(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            line = line.strip()
            if line:
                self._stderr.append(line)

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def reset(self) -> None:
        """Forget the conversation (kills the child; next ask starts fresh)."""
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()

    stop = reset

    # ── chat ───────────────────────────────────────────────────────────
    def ask(self, text: str, image_jpeg: bytes | None = None) -> Iterator[dict]:
        """Send one user turn; yield ``delta`` events then ``done`` or ``error``."""
        if not self._lock.acquire(blocking=False):
            yield {"type": "error", "error": "Still answering the previous message."}
            return
        self.busy = True
        try:
            if not self._alive():
                try:
                    self._proc = self._start()
                except (FileNotFoundError, OSError) as exc:
                    yield {"type": "error", "error": f"Couldn't start Claude Code: {exc}"}
                    return
            proc = self._proc
            assert proc is not None and proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(build_user_message(text, image_jpeg) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                self.reset()
                yield {"type": "error", "error": self._stderr_summary("Claude Code exited.")}
                return

            while True:
                line = proc.stdout.readline()
                if not line:  # EOF: killed by stop() or crashed
                    stopped = self._proc is not proc
                    self.reset()
                    if stopped:
                        yield {"type": "stopped"}
                    else:
                        yield {
                            "type": "error",
                            "error": self._stderr_summary("Claude Code stopped unexpectedly."),
                        }
                    return
                event = parse_event(line)
                if event is None or event["type"] == "ready":
                    continue
                yield event
                if event["type"] in ("done", "error"):
                    return
        finally:
            self.busy = False
            self._lock.release()

    def _stderr_summary(self, fallback: str) -> str:
        tail = " ".join(list(self._stderr)[-3:])
        if "login" in tail.lower() or "auth" in tail.lower():
            return "Claude Code isn't signed in. Open a terminal, run `claude`, sign in, and retry."
        return f"{fallback} {tail}".strip()
