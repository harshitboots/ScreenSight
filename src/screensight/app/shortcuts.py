"""Desktop / Start-menu / login shortcuts for the app (Windows)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..config import BASE_DIR
from . import icons

APP_NAME = "ScreenSight"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def launch_target() -> tuple[str, str]:
    """(executable, arguments) that start the app without a console window."""
    if getattr(sys, "frozen", False):  # standalone ScreenSight.exe
        return sys.executable, ""
    gui_exe = Path(sys.executable).with_name("Scripts") / "screensight-app.exe"
    found = shutil.which("screensight-app")
    if found and found.lower().endswith(".exe"):
        return found, ""
    if gui_exe.exists():
        return str(gui_exe), ""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pythonw) if pythonw.exists() else sys.executable
    return exe, "-m screensight.app"


def _folder(name: str) -> Path:
    if name == "Startup":
        return Path(os.environ["APPDATA"]) / r"Microsoft\Windows\Start Menu\Programs\Startup"
    if name == "Programs":
        return Path(os.environ["APPDATA"]) / r"Microsoft\Windows\Start Menu\Programs"
    # Desktop may be redirected (e.g. OneDrive); ask the shell.
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
        capture_output=True,
        text=True,
        check=False,
        creationflags=_NO_WINDOW,
    ).stdout.strip()
    return Path(out) if out else Path.home() / "Desktop"


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _make_link(link: Path, target: str, args: str, icon: Path, desc: str) -> None:
    script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut("
        f"{_ps_quote(str(link))});"
        f"$s.TargetPath={_ps_quote(target)};"
        f"$s.Arguments={_ps_quote(args)};"
        f"$s.IconLocation={_ps_quote(str(icon))};"
        f"$s.Description={_ps_quote(desc)};"
        f"$s.WorkingDirectory={_ps_quote(str(Path.home()))};"
        "$s.Save()"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", script],
        check=True,
        capture_output=True,
        creationflags=_NO_WINDOW,
    )


def install(
    desktop: bool = True,
    start_menu: bool = True,
    login: bool = False,
    target: tuple[str, str] | None = None,
) -> list[Path]:
    if sys.platform != "win32":
        raise RuntimeError("Shortcut install is Windows-only for now.")
    target_exe, args = target or launch_target()
    # The standalone exe carries its own icon; pip installs get a generated one.
    icon = (
        Path(target_exe)
        if target_exe.lower().endswith("screensight.exe")
        else icons.write_ico(BASE_DIR / "screensight.ico")
    )
    made: list[Path] = []
    desc = "ScreenSight - ask AI about what's on your screen"
    places = []
    if desktop:
        places.append((_folder("Desktop"), args))
    if start_menu:
        places.append((_folder("Programs"), args))
    if login:
        places.append((_folder("Startup"), (args + " --background").strip()))
    for folder, link_args in places:
        folder.mkdir(parents=True, exist_ok=True)
        link = folder / f"{APP_NAME}.lnk"
        _make_link(link, target_exe, link_args, icon, desc)
        made.append(link)
    return made


def uninstall() -> list[Path]:
    if sys.platform != "win32":
        return []
    removed = []
    for name in ("Desktop", "Programs", "Startup"):
        link = _folder(name) / f"{APP_NAME}.lnk"
        if link.exists():
            link.unlink()
            removed.append(link)
    return removed
