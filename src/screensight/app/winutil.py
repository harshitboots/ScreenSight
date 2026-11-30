"""Windows-only window helpers via ctypes (no pywin32 dependency).

Every function is a safe no-op on other platforms, so callers don't branch.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = [_EnumWindowsProc, wintypes.LPARAM]
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.GetForegroundWindow.restype = wintypes.HWND

SW_MINIMIZE = 6
SW_RESTORE = 9
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20

HOTKEY_LABEL = "Ctrl+Alt+Space"


def find_window(title: str) -> int | None:
    """Top-level visible window whose title is exactly ``title``."""
    if not IS_WINDOWS:
        return None
    found: list[int] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        length = _user32.GetWindowTextLengthW(hwnd)
        if length != len(title):
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, buf, length + 1)
        if buf.value == title:
            found.append(hwnd)
            return False
        return True

    _user32.EnumWindows(_EnumWindowsProc(_cb), 0)
    return found[0] if found else None


def focus_window(hwnd: int) -> None:
    if not IS_WINDOWS:
        return
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, SW_RESTORE)
    _user32.SetForegroundWindow(hwnd)


@contextmanager
def hidden(title: str, enabled: bool = True) -> Iterator[None]:
    """Minimise the window titled ``title`` for the duration of the block.

    Used around a capture so the chat window isn't in its own screenshot; the
    window that was behind it becomes the foreground (and blocklist-checked)
    window, which is exactly what the user was looking at.
    """
    hwnd = find_window(title) if (enabled and IS_WINDOWS) else None
    if hwnd is None:
        yield
        return
    _user32.ShowWindow(hwnd, SW_MINIMIZE)
    time.sleep(0.45)  # let the minimise animation finish before capturing
    try:
        yield
    finally:
        _user32.ShowWindow(hwnd, SW_RESTORE)
        _user32.SetForegroundWindow(hwnd)


def work_area() -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the primary monitor minus the taskbar."""
    if not IS_WINDOWS:
        return None
    rect = wintypes.RECT()
    SPI_GETWORKAREA = 0x0030
    if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    return None


def start_hotkey_listener(callback: Callable[[], None]) -> bool:
    """Register Ctrl+Alt+Space system-wide; call ``callback`` when pressed.

    Returns False if another app already owns the combination.
    """
    if not IS_WINDOWS:
        return False
    ready = threading.Event()
    ok: list[bool] = []

    def _loop() -> None:
        registered = bool(
            _user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE)
        )
        ok.append(registered)
        ready.set()
        if not registered:
            return
        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                try:
                    callback()
                except Exception:  # never let a UI hiccup kill the listener
                    pass

    threading.Thread(target=_loop, name="screensight-hotkey", daemon=True).start()
    ready.wait(2)
    return bool(ok and ok[0])
