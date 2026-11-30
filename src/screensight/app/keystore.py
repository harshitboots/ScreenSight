"""API-key storage for the desktop app (~/.screensight/keys.json).

On Windows each key is encrypted with DPAPI (CryptProtectData), which ties it
to the current Windows user account: another user, or the file copied to
another machine, can't decrypt it. Elsewhere keys are stored base64-encoded
in a file readable only by the owner (chmod 600).

Keys are never sent to the chat window; the UI only ever sees a hint like
"••••a1b2". Environment variables (e.g. ANTHROPIC_API_KEY) are used as a
fallback when no key is stored.
"""

from __future__ import annotations

import base64
import json
import os
import sys

from ..config import BASE_DIR, ensure_base_dir

KEYS_FILE = BASE_DIR / "keys.json"

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CRYPTPROTECT_UI_FORBIDDEN = 0x1

    def _dpapi(data: bytes, protect: bool) -> bytes:
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _Blob()
        fn = _crypt32.CryptProtectData if protect else _crypt32.CryptUnprotectData
        ok = fn(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(blob_out),
        )
        if not ok:
            raise OSError(ctypes.get_last_error(), "DPAPI call failed")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            _kernel32.LocalFree(blob_out.pbData)

    def _seal(secret: str) -> str:
        return base64.b64encode(_dpapi(secret.encode("utf-8"), True)).decode("ascii")

    def _open(sealed: str) -> str:
        return _dpapi(base64.b64decode(sealed), False).decode("utf-8")

    SCHEME = "dpapi"
else:

    def _seal(secret: str) -> str:
        return base64.b64encode(secret.encode("utf-8")).decode("ascii")

    def _open(sealed: str) -> str:
        return base64.b64decode(sealed).decode("utf-8")

    SCHEME = "file"


def _load() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(KEYS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict[str, dict[str, str]]) -> None:
    ensure_base_dir()
    KEYS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(KEYS_FILE, 0o600)
    except OSError:
        pass


def hint(secret: str) -> str:
    return "••••" + secret[-4:] if len(secret) >= 8 else "••••"


def set_key(provider: str, secret: str) -> str:
    secret = secret.strip()
    data = _load()
    data[provider] = {"scheme": SCHEME, "value": _seal(secret), "hint": hint(secret)}
    _save(data)
    return data[provider]["hint"]


def delete_key(provider: str) -> None:
    data = _load()
    if data.pop(provider, None) is not None:
        _save(data)


def get_key(provider: str, env_var: str | None = None) -> str | None:
    entry = _load().get(provider)
    if entry and entry.get("scheme") == SCHEME:
        try:
            return _open(entry["value"])
        except (OSError, ValueError, KeyError):
            pass
    if env_var:
        value = os.environ.get(env_var, "").strip()
        return value or None
    return None


def key_status(provider: str, env_var: str | None = None) -> dict[str, str | None]:
    """What the UI may know: where the key comes from and a masked hint."""
    entry = _load().get(provider)
    if entry and entry.get("scheme") == SCHEME:
        return {"source": "saved", "hint": entry.get("hint")}
    if env_var and os.environ.get(env_var, "").strip():
        return {"source": "env", "hint": f"from {env_var}"}
    return {"source": None, "hint": None}
