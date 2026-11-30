"""Open the chat UI as a standalone app window (no tabs, no address bar).

Uses Edge or Chrome's ``--app`` mode with a dedicated profile under
~/.screensight so the window remembers its microphone permission and doesn't
mix with the user's normal browsing. Falls back to the default browser.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from ..config import BASE_DIR
from . import winutil

WINDOW_TITLE = "ScreenSight Assistant"
WIDTH, HEIGHT = 460, 780


def _candidates() -> list[str]:
    if sys.platform == "win32":
        roots = [
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rels = [
            r"Microsoft\Edge\Application\msedge.exe",
            r"Google\Chrome\Application\chrome.exe",
        ]
        return [str(Path(r) / rel) for rel in rels for r in roots if r]
    if sys.platform == "darwin":
        return [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    names = ["microsoft-edge", "google-chrome", "chromium", "chromium-browser"]
    return [p for n in names if (p := shutil.which(n))]


def find_browser() -> str | None:
    for path in _candidates():
        if Path(path).exists():
            return path
    return None


def _geometry() -> tuple[int, int, int, int]:
    """Dock the window to the right edge of the primary monitor, Copilot-style."""
    area = winutil.work_area()
    if area is None:
        return WIDTH, HEIGHT, 80, 60
    _left, top, right, bottom = area
    height = min(HEIGHT, bottom - top - 24)
    return WIDTH, height, right - WIDTH - 12, top + 12


def open_window(url: str) -> None:
    """Show the chat window, focusing the existing one if it's already open."""
    hwnd = winutil.find_window(WINDOW_TITLE)
    if hwnd is not None:
        winutil.focus_window(hwnd)
        return

    browser = find_browser()
    if browser is None:
        webbrowser.open(url)
        return
    width, height, x, y = _geometry()
    profile = BASE_DIR / "app-profile"
    subprocess.Popen(
        [
            browser,
            f"--app={url}",
            f"--user-data-dir={profile}",
            f"--window-size={width},{height}",
            f"--window-position={x},{y}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
