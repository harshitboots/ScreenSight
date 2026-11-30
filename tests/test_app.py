"""Tests for the desktop app (src/screensight/app). No real Claude, no real capture."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image

from screensight import core, state
from screensight.app import assistant as assistant_mod
from screensight.app import keystore, providers
from screensight.app import server as server_mod
from screensight.app import settings as settings_mod
from screensight.app.icons import logo
from screensight.capture import windows as windows_capture

# ── assistant: command line & protocol ─────────────────────────────────────


def test_command_keeps_assistant_sandboxed() -> None:
    cmd = assistant_mod.build_command("claude")
    assert "--no-session-persistence" in cmd  # nothing (incl. screenshots) saved to disk
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--tools") + 1] == ""  # no tools at all
    assert "--model" not in cmd
    assert assistant_mod.build_command("claude", model="opus")[-2:] == ["--model", "opus"]


def test_user_message_inlines_image_and_text() -> None:
    msg = json.loads(assistant_mod.build_user_message("hi", b"\xff\xd8jpeg"))
    content = msg["message"]["content"]
    assert content[0]["type"] == "image"
    assert base64.b64decode(content[0]["source"]["data"]) == b"\xff\xd8jpeg"
    assert content[1] == {"type": "text", "text": "hi"}
    text_only = json.loads(assistant_mod.build_user_message("hi", None))
    assert [c["type"] for c in text_only["message"]["content"]] == ["text"]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            (
                '{"type":"stream_event","event":{"type":"content_block_delta",'
                '"delta":{"type":"text_delta","text":"Hel"}}}'
            ),
            {"type": "delta", "text": "Hel"},
        ),
        ('{"type":"result","is_error":false,"result":"x"}', {"type": "done"}),
        (
            '{"type":"result","is_error":true,"result":"Invalid API key"}',
            {"type": "error", "error": "Invalid API key"},
        ),
        ('{"type":"rate_limit_event"}', None),
        ("not json", None),
    ],
)
def test_parse_event(line: str, expected: dict | None) -> None:
    assert assistant_mod.parse_event(line) == expected


def test_find_claude_prefers_native_exe_over_cmd_shim(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(assistant_mod.sys, "platform", "win32")
    monkeypatch.delenv("SCREENSIGHT_CLAUDE", raising=False)
    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off")
    native = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    native.parent.mkdir(parents=True)
    native.write_text("")
    monkeypatch.setattr(
        assistant_mod.shutil, "which", lambda name: str(shim) if name == "claude" else None
    )
    assert assistant_mod.find_claude() == str(native)


# ── settings ────────────────────────────────────────────────────────────────


def test_settings_round_trip_and_bad_file(tmp_path, monkeypatch) -> None:
    f = tmp_path / "app.json"
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", f)
    assert settings_mod.AppSettings.load().display == 0
    s = settings_mod.AppSettings(
        display=None,
        hide_window=False,
        provider="openai",
        models={"openai": "gpt-x"},
        base_urls={"ollama": "http://localhost:11434/v1"},
    )
    s.save()
    assert settings_mod.AppSettings.load() == s
    assert s.model == "gpt-x"
    f.write_text('{"display": "evil", "models": {"a": 5}, "provider": 3}')
    loaded = settings_mod.AppSettings.load()
    assert loaded.display == 0 and loaded.models == {} and loaded.provider == "claude-code"


def test_settings_migrates_v1_single_model(tmp_path, monkeypatch) -> None:
    f = tmp_path / "app.json"
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", f)
    f.write_text('{"model": "opus"}')
    loaded = settings_mod.AppSettings.load()
    assert loaded.provider == "claude-code" and loaded.model == "opus"


# ── Windows capture honours the display index ─────────────────────────────


def test_windows_capture_passes_display_index(monkeypatch) -> None:
    scripts: list[str] = []

    class Proc:
        returncode, stdout, stderr = 0, "Title", ""

    def fake_run(cmd, **kwargs):
        scripts.append(cmd[-1])
        return Proc()

    monkeypatch.setattr(windows_capture.subprocess, "run", fake_run)
    backend = windows_capture.WindowsCapture()
    backend.screenshot("C:\\x\\frame.jpg", display=2)
    backend.screenshot("C:\\x\\frame.jpg", display=None)
    assert "$displayIndex = 2" in scripts[0]
    assert "$displayIndex = -1" in scripts[1]
    assert "{display_index}" not in scripts[0]


# ── icon ────────────────────────────────────────────────────────────────────


def test_logo_sizes() -> None:
    assert logo(32).size == (32, 32)
    assert logo(64, status=True).mode == "RGBA"


# ── HTTP server ─────────────────────────────────────────────────────────────


class FakeAssistant:
    busy = False

    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes | None]] = []

    def ask(self, text: str, image: bytes | None = None) -> Iterator[dict]:
        self.calls.append((text, image))
        yield {"type": "delta", "text": "Click "}
        yield {"type": "delta", "text": "**Create job**."}
        yield {"type": "done"}

    def reset(self) -> None:
        pass

    stop = reset


@pytest.fixture
def running(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(state, "FRAME_PATH", tmp_path / "frame.jpg")
    monkeypatch.setattr(state, "AUDIO_PATH", tmp_path / "audio.wav")
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", tmp_path / "app.json")
    monkeypatch.setattr(keystore, "KEYS_FILE", tmp_path / "keys.json")
    monkeypatch.setattr(server_mod.Assistant, "check", staticmethod(lambda: (True, "claude")))
    frame = tmp_path / "frame.jpg"

    def fake_capture(display=None):
        Image.new("RGB", (40, 20), "red").save(frame, "JPEG")
        return core.CaptureOutcome(ok=True, path=str(frame), active_window_title="Databricks")

    monkeypatch.setattr(server_mod.core, "capture_once", fake_capture)
    fake = FakeAssistant()
    srv = server_mod.AppServer(server_mod.AppState(assistant=fake))  # type: ignore[arg-type]
    srv.start()
    yield srv, fake
    srv.httpd.shutdown()
    srv.httpd.server_close()


def _call(
    srv, path: str, body: dict | None = None, token: str | None = None, host: str | None = None
):
    headers = {"X-ScreenSight-Token": token if token is not None else srv.app.token}
    if host:
        headers["Host"] = host
    data = None if body is None else json.dumps(body).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def test_server_rejects_missing_token_and_foreign_host(running) -> None:
    srv, _ = running
    assert _call(srv, "/api/state", token="wrong")[0] == 401
    assert _call(srv, "/api/state", host="attacker.example")[0] == 403
    assert _call(srv, "/?t=wrong")[0] == 403
    assert _call(srv, f"/?t={srv.app.token}")[0] == 200


def test_toggle_screen_and_settings(running) -> None:
    srv, _ = running
    code, body = _call(srv, "/api/screen", {"enabled": True})
    assert code == 200 and json.loads(body)["enabled"] is True and state.is_on()
    code, body = _call(srv, "/api/settings", {"display": None, "hide_window": False})
    snap = json.loads(body)
    assert snap["display"] is None and snap["hide_window"] is False
    _call(srv, "/api/screen", {"enabled": False})
    assert not state.is_on()


def test_chat_with_screen_sends_image_and_streams(running) -> None:
    srv, fake = running
    state.turn_on()
    code, body = _call(srv, "/api/chat", {"text": "what next?", "include_screen": True})
    events = [json.loads(line) for line in body.splitlines()]
    types = [e["type"] for e in events]
    assert code == 200
    assert "screenshot" in types and types[-1] == "done"
    shot = next(e for e in events if e["type"] == "screenshot")
    assert shot["thumb"].startswith("data:image/jpeg;base64,") and shot["window"] == "Databricks"
    text, image = fake.calls[0]
    assert image is not None and image[:2] == b"\xff\xd8"
    assert "Databricks" in text
    snap = json.loads(_call(srv, "/api/state")[1])
    assert [h["role"] for h in snap["history"]] == ["user", "assistant"]
    assert snap["history"][1]["text"] == "Click **Create job**."
    assert "thumb" not in json.dumps(snap["history"])  # no images kept in history


def test_chat_with_screen_while_off_does_not_capture(running) -> None:
    srv, fake = running
    called = []
    server_mod.core.capture_once = lambda display=None: (
        called.append(1) or core.CaptureOutcome(ok=False, error="off")
    )
    _code, body = _call(srv, "/api/chat", {"text": "hi", "include_screen": True})
    events = [json.loads(line) for line in body.splitlines()]
    assert any(e["type"] == "capture_error" and "off" in e["error"] for e in events)
    assert fake.calls == []  # nothing sent to Claude


def test_new_chat_clears_history(running) -> None:
    srv, _ = running
    _call(srv, "/api/chat", {"text": "hi", "include_screen": False})
    snap = json.loads(_call(srv, "/api/new", {})[1])
    assert snap["history"] == []


def test_static_ui_is_packaged() -> None:
    html = Path(server_mod.__file__).parent / "static" / "index.html"
    assert "ScreenSight Assistant" in html.read_text(encoding="utf-8")


# ── keystore ────────────────────────────────────────────────────────────────


def test_keystore_round_trip_never_stores_plaintext(tmp_path, monkeypatch) -> None:
    f = tmp_path / "keys.json"
    monkeypatch.setattr(keystore, "KEYS_FILE", f)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert keystore.get_key("openai", "OPENAI_API_KEY") is None
    assert keystore.set_key("openai", "  sk-test-1234567890abcd  ") == "••••abcd"
    assert "sk-test-1234567890abcd" not in f.read_text()
    assert keystore.get_key("openai") == "sk-test-1234567890abcd"
    assert keystore.key_status("openai") == {"source": "saved", "hint": "••••abcd"}
    keystore.delete_key("openai")
    assert keystore.get_key("openai") is None


def test_keystore_env_fallback(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(keystore, "KEYS_FILE", tmp_path / "keys.json")
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    assert keystore.get_key("gemini", "GEMINI_API_KEY") == "g-key"
    assert keystore.key_status("gemini", "GEMINI_API_KEY")["source"] == "env"


# ── HTTP providers against a fake streaming server ─────────────────────────


@pytest.fixture
def fake_api():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen: list[dict] = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append({"path": self.path, "headers": dict(self.headers)})
            body = json.dumps(
                {"data": [{"id": "vision-1"}, {"id": "text-embedding-3"}, {"id": "models/gem-2"}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"path": self.path, "headers": dict(self.headers), "body": body})
            if body.get("model") == "bad":
                err = json.dumps({"error": {"message": "model not found"}}).encode()
                self.send_response(404)
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if self.path.endswith("/v1/messages"):
                events = [
                    {"type": "message_start"},
                    {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi "}},
                    {
                        "type": "content_block_delta",
                        "delta": {"type": "text_delta", "text": "there"},
                    },
                    {"type": "message_stop"},
                ]
                for e in events:
                    self.wfile.write(f"event: x\ndata: {json.dumps(e)}\n\n".encode())
            else:
                for piece in ("Hi ", "there"):
                    chunk = {"choices": [{"delta": {"content": piece}}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", seen
    srv.shutdown()
    srv.server_close()


def _collect(provider, text, image=None):
    return list(provider.ask(text, image))


def test_anthropic_provider_streams_and_only_resends_latest_image(fake_api) -> None:
    base, seen = fake_api
    p = providers.AnthropicProvider(
        info=providers.BY_ID["anthropic"], model="claude-x", api_key="k", base_url=base
    )
    events = _collect(p, "first", b"img1")
    assert [e["type"] for e in events] == ["delta", "delta", "done"]
    _collect(p, "second", b"img2")
    req = seen[-1]
    headers = {k.lower(): v for k, v in req["headers"].items()}
    assert headers["x-api-key"] == "k" and headers["anthropic-version"] and req["body"]["system"]
    msgs = req["body"]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert isinstance(msgs[0]["content"], str) and "omitted" in msgs[0]["content"]
    assert msgs[1]["content"] == "Hi there"
    assert msgs[2]["content"][0]["type"] == "image"
    assert base64.b64decode(msgs[2]["content"][0]["source"]["data"]) == b"img2"


def test_openai_compat_provider_streams_with_bearer_and_image_url(fake_api) -> None:
    base, seen = fake_api
    p = providers.OpenAICompatProvider(
        info=providers.BY_ID["openai"], model="gpt-x", api_key="sk", base_url=base
    )
    events = _collect(p, "look", b"img")
    assert "".join(e.get("text", "") for e in events) == "Hi there" and events[-1]["type"] == "done"
    req = seen[-1]
    assert req["path"] == "/chat/completions"
    assert req["headers"]["Authorization"] == "Bearer sk"
    user = req["body"]["messages"][1]["content"]
    assert user[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_provider_errors_are_readable_and_retryable(fake_api) -> None:
    base, _ = fake_api
    p = providers.OpenAICompatProvider(
        info=providers.BY_ID["openai"], model="bad", api_key="sk", base_url=base
    )
    events = _collect(p, "hi")
    assert events[-1]["type"] == "error" and "model not found" in events[-1]["error"]
    assert p.history == []  # failed turn not kept
    nokey = providers.OpenAICompatProvider(
        info=providers.BY_ID["openai"], model="m", api_key=None, base_url=base
    )
    assert "API key" in _collect(nokey, "hi")[-1]["error"]


def test_list_models_filters_non_chat_models(fake_api, tmp_path, monkeypatch) -> None:
    base, _ = fake_api
    monkeypatch.setattr(keystore, "KEYS_FILE", tmp_path / "keys.json")
    models = providers.list_models("custom", {"custom": base})
    assert models == ["gem-2", "vision-1"]


def test_model_name_validation() -> None:
    assert providers.valid_model("claude-sonnet-5-5")
    assert providers.valid_model("meta-llama/llama-3.2-vision:free")
    assert providers.valid_model("")
    assert not providers.valid_model("gpt & calc.exe")


def test_codex_missing_gives_install_hint(monkeypatch) -> None:
    monkeypatch.setattr(providers, "find_codex", lambda: None)
    events = list(providers.CodexProvider().ask("hi"))
    assert events[-1]["type"] == "error" and "npm install -g @openai/codex" in events[-1]["error"]


# ── server: provider / key endpoints ───────────────────────────────────────


def test_provider_switch_and_validation(running) -> None:
    srv, _ = running
    code, body = _call(srv, "/api/provider", {"provider": "openai", "model": "gpt-x"})
    snap = json.loads(body)
    assert code == 200 and snap["provider"] == "openai" and snap["model"] == "gpt-x"
    assert snap["assistant_ok"] is False  # no key yet
    assert _call(srv, "/api/provider", {"provider": "nope"})[0] == 400
    assert _call(srv, "/api/provider", {"provider": "openai", "model": "x & y"})[0] == 400
    assert _call(srv, "/api/provider", {"provider": "ollama", "base_url": "file:///etc"})[0] == 400


def test_key_endpoint_never_returns_the_key(running) -> None:
    srv, _ = running
    _call(srv, "/api/provider", {"provider": "anthropic"})
    secret = "sk-ant-secret-value-9876"
    code, body = _call(srv, "/api/key", {"provider": "anthropic", "key": secret})
    assert code == 200 and secret not in body
    snap = json.loads(body)
    anth = next(p for p in snap["providers"] if p["id"] == "anthropic")
    assert anth["key_hint"] == "••••9876" and anth["state"] == "ready"
    assert snap["assistant_ok"] is True
    assert secret not in _call(srv, "/api/state")[1]
    assert _call(srv, "/api/key", {"provider": "claude-code", "key": "x"})[0] == 400
    _call(srv, "/api/key", {"provider": "anthropic", "key": None})
    assert keystore.get_key("anthropic") is None


def test_status_flags_unconfigured_local_endpoints(monkeypatch) -> None:
    monkeypatch.setattr(providers.shutil, "which", lambda name: None)
    assert providers.status(providers.BY_ID["ollama"])["state"] == "missing"
    assert (
        providers.status(providers.BY_ID["ollama"], {"ollama": "http://box:11434/v1"})["state"]
        == "ready"
    )
    assert providers.status(providers.BY_ID["custom"])["state"] == "setup"
    assert (
        providers.status(providers.BY_ID["custom"], {"custom": "http://x/v1"})["state"] == "ready"
    )
