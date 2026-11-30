"""Local HTTP server behind the chat window.

Bound to 127.0.0.1 on a random port. Every request must carry a random
per-launch token and a localhost Host header, so web pages open in the user's
browser can't drive the API (CSRF / DNS-rebinding).

Screenshots go through ``core.capture_once()`` like every other surface; the
master switch, blocklist and redaction all still apply.
"""

from __future__ import annotations

import base64
import hmac
import io
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

from PIL import Image

from .. import core, state
from . import icons, keystore, providers, winutil
from .assistant import Assistant
from .settings import AppSettings
from .window import WINDOW_TITLE

MAX_BODY = 64 * 1024
MAX_TEXT = 8000


def _thumbnail(path: Path, long_edge: int = 640) -> str:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((long_edge, long_edge))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class AppState:
    """Everything the request handlers share."""

    def __init__(self, assistant: providers.Provider | None = None) -> None:
        self.token = secrets.token_urlsafe(24)
        self.settings = AppSettings.load()
        if self.settings.provider not in providers.BY_ID:
            self.settings.provider = "claude-code"
        self._injected = assistant is not None  # tests pass a fake
        self.assistant: providers.Provider = assistant or self._build()
        self.history: list[dict[str, Any]] = []
        self._displays: list[dict] | None = None
        self.lock = threading.Lock()
        self.on_quit: Callable[[], None] | None = None

    def _build(self) -> providers.Provider:
        s = self.settings
        return providers.make_provider(s.provider, s.model, s.base_urls)

    def rebuild(self) -> None:
        """Apply provider/model/key changes: new backend, fresh conversation."""
        self.assistant.reset()
        if not self._injected:
            self.assistant = self._build()
        self.history.clear()

    def displays(self) -> list[dict]:
        if self._displays is None:
            try:
                self._displays = core.list_displays()
            except Exception:
                self._displays = []
        return self._displays

    def snapshot(self) -> dict[str, Any]:
        statuses = [providers.status(p, self.settings.base_urls) for p in providers.PROVIDERS]
        current = next(p for p in statuses if p["id"] == self.settings.provider)
        ok = current["state"] == "ready"
        message = None
        if not ok:
            message = (
                Assistant.check()[1]
                if current["kind"] == "claude-code"
                else f"**{current['label']}**: {current['note']}. Open ⚙ Settings to fix it."
            )
        return {
            "enabled": state.is_on(),
            "display": self.settings.display,
            "hide_window": self.settings.hide_window,
            "provider": self.settings.provider,
            "model": self.settings.model,
            "base_urls": self.settings.base_urls,
            "providers": statuses,
            "assistant_ok": ok,
            "assistant_message": message,
            "busy": self.assistant.busy,
            "history": self.history,
            "hotkey": winutil.HOTKEY_LABEL if winutil.IS_WINDOWS else None,
        }

    def capture(self) -> tuple[bytes | None, dict[str, Any]]:
        """Take one screenshot for a chat turn. Returns (jpeg bytes, event)."""
        with winutil.hidden(WINDOW_TITLE, enabled=self.settings.hide_window):
            outcome = core.capture_once(display=self.settings.display)
        if not outcome.ok or outcome.path is None:
            error = outcome.error or "capture failed"
            if error == "off":
                error = "Screen sharing is off. Turn it on to let Claude see your screen."
            elif error.startswith("blocked"):
                error = (
                    "Skipped: the window in front looks sensitive "
                    f"({outcome.active_window_title}). Nothing was captured."
                )
            return None, {"type": "capture_error", "error": error}
        path = Path(outcome.path)
        return path.read_bytes(), {
            "type": "screenshot",
            "thumb": _thumbnail(path),
            "window": outcome.active_window_title,
        }


def make_handler(app: AppState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"  # one response per connection; streams end on close
        server_version = "ScreenSight"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # quiet: runs windowless

        # ── guards ─────────────────────────────────────────────────────
        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _token_ok(self, token: str | None) -> bool:
            return bool(token) and hmac.compare_digest(str(token), app.token)

        def _authorized(self) -> bool:
            return self._host_ok() and self._token_ok(self.headers.get("X-ScreenSight-Token"))

        # ── responses ──────────────────────────────────────────────────
        def _send(self, code: int, body: bytes, ctype: str, cache: bool = False) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            if not cache:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, code: int = 200) -> None:
            self._send(code, json.dumps(data).encode("utf-8"), "application/json")

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY:
                return {}
            try:
                data = json.loads(self.rfile.read(length))
            except ValueError:
                return {}
            return data if isinstance(data, dict) else {}

        # ── routes ─────────────────────────────────────────────────────
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._host_ok():
                return self._send(403, b"forbidden", "text/plain")
            if parsed.path == "/icon.png":
                return self._send(200, icons.logo_png_bytes(128), "image/png", cache=True)
            if parsed.path == "/":
                token = parse_qs(parsed.query).get("t", [None])[0]
                if not self._token_ok(token):
                    return self._send(403, b"Open ScreenSight from its shortcut.", "text/plain")
                html = resources.files("screensight.app").joinpath("static/index.html")
                body = html.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                    "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
                )
                self.end_headers()
                self.wfile.write(body)
                return None
            if not self._authorized():
                return self._json({"error": "unauthorized"}, 401)
            if parsed.path == "/api/state":
                return self._json(app.snapshot())
            if parsed.path == "/api/displays":
                return self._json({"displays": app.displays()})
            if parsed.path == "/api/models":
                pid = parse_qs(parsed.query).get("provider", [app.settings.provider])[0]
                if pid not in providers.BY_ID:
                    return self._json({"error": "unknown provider"}, 400)
                try:
                    models = providers.list_models(pid, app.settings.base_urls)
                except providers.ProviderError as err:
                    return self._json({"error": str(err)}, 400)
                except (OSError, ValueError) as err:
                    return self._json({"error": f"Couldn't load models: {err}"}, 400)
                return self._json({"models": models})
            return self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized():
                return self._json({"error": "unauthorized"}, 401)
            path = urlparse(self.path).path
            body = self._body()
            if path == "/api/screen":
                if body.get("enabled"):
                    state.turn_on()
                else:
                    state.turn_off()
                return self._json(app.snapshot())
            if path == "/api/settings":
                if "display" in body:
                    d = body["display"]
                    app.settings.display = d if d is None or isinstance(d, int) else 0
                if "hide_window" in body:
                    app.settings.hide_window = bool(body["hide_window"])
                app.settings.save()
                return self._json(app.snapshot())
            if path == "/api/quit":
                if app.on_quit is None:
                    return self._json({"error": "not supported"}, 400)
                self._json({"ok": True})
                threading.Thread(target=app.on_quit, daemon=True).start()
                return None
            if path == "/api/provider":
                return self._set_provider(body)
            if path == "/api/key":
                return self._set_key(body)
            if path == "/api/test":
                return self._test()
            if path == "/api/new":
                app.assistant.reset()
                app.history.clear()
                return self._json(app.snapshot())
            if path == "/api/stop":
                app.assistant.stop()
                return self._json({"ok": True})
            if path == "/api/chat":
                return self._chat(body)
            return self._json({"error": "not found"}, 404)

        # ── provider / model / key management ──────────────────────────
        def _set_provider(self, body: dict[str, Any]) -> None:
            pid = str(body.get("provider") or app.settings.provider)
            info = providers.BY_ID.get(pid)
            if info is None:
                return self._json({"error": "unknown provider"}, 400)
            if "model" in body:
                model = str(body.get("model") or "").strip()
                if not providers.valid_model(model):
                    return self._json({"error": "That model name has invalid characters."}, 400)
                if model:
                    app.settings.models[pid] = model
                else:
                    app.settings.models.pop(pid, None)
            if "base_url" in body and info.base_url_editable:
                url = str(body.get("base_url") or "").strip()
                if url and not url.startswith(("http://", "https://")):
                    return self._json(
                        {"error": "Base URL must start with http:// or https://"}, 400
                    )
                if url:
                    app.settings.base_urls[pid] = url
                else:
                    app.settings.base_urls.pop(pid, None)
            if body.get("select", True):
                app.settings.provider = pid
            app.settings.save()
            app.rebuild()
            return self._json(app.snapshot())

        def _set_key(self, body: dict[str, Any]) -> None:
            pid = str(body.get("provider") or "")
            info = providers.BY_ID.get(pid)
            if info is None or info.kind not in ("anthropic", "openai-compat"):
                return self._json({"error": "This provider doesn't take an API key."}, 400)
            key = body.get("key")
            if isinstance(key, str) and key.strip():
                if len(key) > 512 or any(c.isspace() for c in key.strip()):
                    return self._json({"error": "That doesn't look like an API key."}, 400)
                keystore.set_key(pid, key)
            else:
                keystore.delete_key(pid)
            if pid == app.settings.provider:
                app.rebuild()
            return self._json(app.snapshot())

        def _test(self) -> None:
            """Send a tiny prompt through a throwaway backend (chat untouched)."""
            s = app.settings
            probe = providers.make_provider(s.provider, s.model, s.base_urls)
            reply, error = [], None
            for event in probe.ask("Reply with exactly the word: OK"):
                if event["type"] == "delta":
                    reply.append(event["text"])
                elif event["type"] == "error":
                    error = event["error"]
            probe.reset()
            if error:
                return self._json({"ok": False, "error": error})
            return self._json({"ok": True, "reply": "".join(reply).strip()[:200]})

        # ── chat stream (newline-delimited JSON) ───────────────────────
        def _chat(self, body: dict[str, Any]) -> None:
            text = str(body.get("text") or "").strip()[:MAX_TEXT]
            include_screen = bool(body.get("include_screen"))
            if not text:
                return self._json({"error": "empty message"}, 400)
            if app.assistant.busy:
                return self._json({"error": "busy"}, 409)

            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

            def emit(event: dict[str, Any]) -> bool:
                try:
                    self.wfile.write((json.dumps(event) + "\n").encode("utf-8"))
                    self.wfile.flush()
                    return True
                except OSError:
                    return False  # window closed mid-answer

            image: bytes | None = None
            seen_window: str | None = None
            if include_screen:
                emit({"type": "status", "text": "Looking at your screen…"})
                image, event = app.capture()
                emit(event)
                if image is None:
                    emit({"type": "done"})
                    return
                seen_window = event.get("window")

            prompt = text
            if seen_window:
                prompt = f"{text}\n\n(Active window when the screenshot was taken: {seen_window})"

            app.history.append({"role": "user", "text": text, "screen": image is not None})
            reply: list[str] = []
            emit({"type": "status", "text": "Thinking…"})
            for event in app.assistant.ask(prompt, image):
                if event["type"] == "delta":
                    reply.append(event["text"])
                if not emit(event):
                    app.assistant.stop()
                    break
            if reply:
                app.history.append({"role": "assistant", "text": "".join(reply)})

    return Handler


class AppServer:
    def __init__(self, app: AppState | None = None, port: int = 0) -> None:
        self.app = app or AppState()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(self.app))
        self.httpd.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?t={self.app.token}"

    def start(self) -> str:
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        self.app.assistant.reset()
        self.httpd.shutdown()
        self.httpd.server_close()
