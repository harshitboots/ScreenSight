"""Small persisted preferences for the desktop app (~/.screensight/app.json).

API keys are NOT stored here; see keystore.py.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from ..config import BASE_DIR, ensure_base_dir

SETTINGS_FILE = BASE_DIR / "app.json"


def _str_dict(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k): v.strip() for k, v in value.items() if isinstance(v, str) and v.strip()}


@dataclass
class AppSettings:
    # Which monitor to capture. None = the whole virtual desktop.
    display: int | None = 0
    # Minimise the chat window while capturing so it isn't in the screenshot.
    hide_window: bool = True
    # Which chat provider to use (see providers.PROVIDERS).
    provider: str = "claude-code"
    # Chosen model per provider; missing = that provider's default.
    models: dict[str, str] = field(default_factory=dict)
    # Base URL overrides for providers that allow one (Ollama, custom).
    base_urls: dict[str, str] = field(default_factory=dict)

    @property
    def model(self) -> str:
        return self.models.get(self.provider, "")

    @classmethod
    def load(cls) -> AppSettings:
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        s = cls()
        display = data.get("display", s.display)
        s.display = display if display is None or isinstance(display, int) else s.display
        s.hide_window = bool(data.get("hide_window", s.hide_window))
        provider = data.get("provider")
        s.provider = provider if isinstance(provider, str) and provider else s.provider
        s.models = _str_dict(data.get("models"))
        s.base_urls = _str_dict(data.get("base_urls"))
        legacy = data.get("model")  # v1 stored a single Claude Code model
        if isinstance(legacy, str) and legacy.strip() and "claude-code" not in s.models:
            s.models["claude-code"] = legacy.strip()
        return s

    def save(self) -> None:
        ensure_base_dir()
        SETTINGS_FILE.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
