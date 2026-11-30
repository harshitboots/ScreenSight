"""Self-install / uninstall for the standalone ScreenSight.exe (Windows).

Double-clicking the downloaded exe copies it to
%LOCALAPPDATA%\\Programs\\ScreenSight, adds Desktop + Start-menu shortcuts,
registers it under "Installed apps" (per-user, no admin needed) and starts
it. Running a newer download over an open older copy asks the running copy
to quit first, so updating is the same double-click.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from .. import __version__
from ..config import BASE_DIR

APP_NAME = "ScreenSight"
_UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ScreenSight"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
_NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / APP_NAME


def installed_exe() -> Path:
    return install_dir() / f"{APP_NAME}.exe"


def running_from_install_dir() -> bool:
    try:
        return Path(sys.executable).resolve() == installed_exe().resolve()
    except OSError:
        return False


def message(text: str, title: str = APP_NAME, error: bool = False) -> None:
    """Native message box (the exe has no console to print to)."""
    if sys.platform != "win32":
        print(text)
        return
    import ctypes

    flags = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
    ctypes.windll.user32.MessageBoxW(None, text, title, flags)


def ask_running_instance_to_quit(lock_file: Path) -> None:
    """Politely stop an already-running copy so its exe can be replaced."""
    try:
        info = json.loads(lock_file.read_text(encoding="utf-8"))
        req = urllib.request.Request(
            f"http://127.0.0.1:{int(info['port'])}/api/quit",
            data=b"{}",
            headers={"X-ScreenSight-Token": str(info["token"]), "Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=3).close()
    except (OSError, ValueError, KeyError, TypeError):
        return
    for _ in range(30):  # wait up to ~6 s for it to exit
        if not lock_file.exists():
            break
        time.sleep(0.2)
    time.sleep(0.5)


def _register_uninstaller(exe: Path) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _UNINSTALL_KEY) as key:
        values = {
            "DisplayName": APP_NAME,
            "DisplayVersion": __version__,
            "Publisher": "ScreenSight",
            "DisplayIcon": str(exe),
            "InstallLocation": str(exe.parent),
            "UninstallString": f'"{exe}" --uninstall',
            "URLInfoAbout": "https://github.com/harshitboots/ScreenSight",
        }
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        size_kb = max(1, exe.stat().st_size // 1024)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, size_kb)


def self_install(lock_file: Path) -> Path:
    """Copy this exe into place, add shortcuts and the uninstall entry."""
    from . import shortcuts

    target = installed_exe()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        ask_running_instance_to_quit(lock_file)
    for attempt in range(5):
        try:
            shutil.copy2(sys.executable, target)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(1)
    shortcuts.install(target=(str(target), ""))
    _register_uninstaller(target)
    return target


def launch(exe: Path) -> None:
    subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=_DETACHED, close_fds=True)


def uninstall(lock_file: Path) -> None:
    """Remove shortcuts, the uninstall entry, app data and the program folder."""
    from .. import state
    from . import shortcuts

    ask_running_instance_to_quit(lock_file)
    try:
        state.turn_off()
    except OSError:
        pass
    shortcuts.uninstall()
    if sys.platform == "win32":
        import winreg

        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _UNINSTALL_KEY)
        except OSError:
            pass
    # App-specific data only (keys, settings, browser profile). The shared
    # CLI/MCP state in ~/.screensight is left for a pip install, if any.
    for name in ("keys.json", "app.json", "app.lock", "screensight.ico"):
        (BASE_DIR / name).unlink(missing_ok=True)
    for name in ("app-profile", "assistant"):
        shutil.rmtree(BASE_DIR / name, ignore_errors=True)

    folder = install_dir()
    if folder.exists():
        # A running exe can't delete itself: a helper waits for this process
        # to exit (after the message box is dismissed), then removes the folder.
        quoted = str(folder).replace("'", "''")
        script = (
            f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
            f"Start-Sleep -Seconds 1; "
            f"Remove-Item -LiteralPath '{quoted}' -Recurse -Force -ErrorAction SilentlyContinue"
        )
        # CREATE_NO_WINDOW gives PowerShell a hidden console; DETACHED_PROCESS
        # would leave it with none, and it exits before doing anything.
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            creationflags=_NO_WINDOW | _NEW_GROUP,
            close_fds=True,
        )
    message("ScreenSight has been uninstalled.")
