"""System-tray icon: always-visible on/off indicator plus quick controls.

Green dot = Claude may capture your screen when you send a message (master
switch on). Grey dot = off. The icon also reflects changes made from the CLI
or MCP tools, because it polls the same state file.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from .. import state
from . import icons


def tray_available() -> bool:
    try:
        import pystray  # noqa: F401
    except Exception:
        return False
    return True


def run_tray(
    on_open: Callable[[], None],
    on_quit: Callable[[], None],
    hotkey: str | None,
    stop: threading.Event | None = None,
) -> None:
    """Blocks the calling (main) thread until Quit (menu, or ``stop`` set elsewhere)."""
    import pystray

    stop = stop or threading.Event()

    def _title(on: bool) -> str:
        status = "screen sharing ON" if on else "screen sharing off"
        tip = f" — {hotkey} to open" if hotkey else ""
        return f"ScreenSight ({status}){tip}"

    def _toggle(icon: pystray.Icon, _item: object) -> None:
        if state.is_on():
            state.turn_off()
        else:
            state.turn_on()
        _refresh(icon)

    def _open(_icon: pystray.Icon, _item: object) -> None:
        on_open()

    def _quit(icon: pystray.Icon, _item: object) -> None:
        on_quit()
        stop.set()
        icon.stop()

    last: list[bool | None] = [None]

    def _refresh(icon: pystray.Icon) -> None:
        on = state.is_on()
        if on != last[0]:
            last[0] = on
            icon.icon = icons.logo(64, status=on)
            icon.title = _title(on)
            icon.update_menu()

    menu = pystray.Menu(
        pystray.MenuItem("Open ScreenSight", _open, default=True),
        pystray.MenuItem("Share my screen", _toggle, checked=lambda _i: state.is_on()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit (turns sharing off)", _quit),
    )
    initial = state.is_on()
    icon = pystray.Icon("screensight", icons.logo(64, status=initial), _title(initial), menu)
    last[0] = initial

    def _poll() -> None:
        while not stop.wait(1.5):
            try:
                _refresh(icon)
            except Exception:
                pass
        icon.stop()  # quit requested from outside the menu (update/uninstall)

    def _setup(ic: pystray.Icon) -> None:
        ic.visible = True
        threading.Thread(target=_poll, daemon=True).start()

    icon.run(setup=_setup)
