"""ScreenSight desktop app: a Copilot-style chat window + tray icon.

    screensight-app                 open the app (tray icon + chat window)
    screensight-app --background    start in the tray only (used at login)
    screensight-app --install       add Desktop + Start-menu shortcuts
    screensight-app --install --login   ...and start with Windows
    screensight-app --uninstall     remove the shortcuts

Optional extra: ``pip install "screensight[app]"`` (adds the tray icon).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.request

from ..config import BASE_DIR, ensure_base_dir

LOCK_FILE = BASE_DIR / "app.lock"


def _existing_instance_url() -> str | None:
    """URL of an already-running app, if one answers on its recorded port."""
    try:
        info = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
        port, token = int(info["port"]), str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/state", headers={"X-ScreenSight-Token": token}
    )
    try:
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            if resp.status == 200:
                return f"http://127.0.0.1:{port}/?t={token}"
    except OSError:
        return None
    return None


def _write_lock(port: int, token: str) -> None:
    ensure_base_dir()
    LOCK_FILE.write_text(
        json.dumps({"port": port, "token": token, "pid": os.getpid()}), encoding="utf-8"
    )
    try:
        os.chmod(LOCK_FILE, 0o600)
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screensight-app", description=__doc__.splitlines()[0])
    parser.add_argument("--background", action="store_true", help="start in the tray only")
    parser.add_argument("--install", action="store_true", help="create Desktop/Start shortcuts")
    parser.add_argument("--login", action="store_true", help="with --install: start at login")
    parser.add_argument("--uninstall", action="store_true", help="remove shortcuts")
    parser.add_argument(
        "--portable", action="store_true", help="(exe) run without installing a copy"
    )
    args = parser.parse_args(argv)

    from . import installer

    if installer.is_frozen():
        # Standalone ScreenSight.exe: double-click = install (or update) + launch.
        if args.uninstall:
            installer.uninstall(LOCK_FILE)
            return 0
        if not args.portable and not installer.running_from_install_dir():
            try:
                exe = installer.self_install(LOCK_FILE)
            except Exception as exc:  # surface any failure to the user
                installer.message(f"ScreenSight couldn't install:\n\n{exc}", error=True)
                return 1
            installer.launch(exe)
            return 0

    if args.install or args.uninstall:
        from . import shortcuts

        if args.uninstall:
            for path in shortcuts.uninstall():
                print(f"removed {path}")
            return 0
        for path in shortcuts.install(login=args.login):
            print(f"created {path}")
        return 0

    from . import tray, window, winutil
    from .server import AppServer

    existing = _existing_instance_url()
    if existing:
        if not args.background:
            window.open_window(existing)
        return 0

    server = AppServer()
    url = server.start()
    _write_lock(server.port, server.app.token)

    def show() -> None:
        window.open_window(url)

    hotkey_ok = winutil.start_hotkey_listener(show)
    if not args.background:
        show()

    done = threading.Event()
    quit_once = threading.Lock()

    def quit_app() -> None:
        from .. import state

        if not quit_once.acquire(blocking=False):
            return
        state.turn_off()  # leaving the app never leaves sharing on
        server.stop()
        LOCK_FILE.unlink(missing_ok=True)
        done.set()  # also stops the tray icon if quit came from elsewhere

    server.app.on_quit = quit_app  # lets an updater/uninstaller close us

    if tray.tray_available():
        tray.run_tray(show, quit_app, winutil.HOTKEY_LABEL if hotkey_ok else None, done)
    else:
        print(
            f"ScreenSight running at {url}  (Ctrl+C to quit; install 'screensight[app]' for a tray icon)"
        )
        try:
            done.wait()
        except KeyboardInterrupt:
            quit_app()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
