"""Shared Windows global hotkey listener (Ctrl+Alt+1..7, Ctrl+Alt+B, Ctrl+Alt+H)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
from typing import Callable, Optional


class WindowsGlobalHotkeyListener:
    """Registers global hotkeys so switching works inside QQ Music, Tencent Meeting, or games."""

    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(self, on_action: Callable[[str], None], include_hide_toggle: bool = True) -> None:
        self._on_action = on_action
        self._include_hide = include_hide_toggle
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self.active = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        ready = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(ready,), name="FocusStage-GlobalHotkeys", daemon=True
        )
        self._thread.start()
        ready.wait(timeout=1.5)
        return self.active

    def stop(self) -> None:
        if sys.platform == "win32" and self._thread_id is not None:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _run(self, ready: threading.Event) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        mods = self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT
        bindings: dict[int, tuple[int, str]] = {
            1: (ord("1"), "1"),
            2: (ord("2"), "2"),
            3: (ord("3"), "3"),
            4: (ord("4"), "4"),
            5: (ord("5"), "5"),
            6: (ord("6"), "6"),
            7: (ord("7"), "7"),
            8: (ord("B"), "b"),
        }
        if self._include_hide:
            bindings[9] = (ord("H"), "toggle_hide")

        registered_ids = []
        for hk_id, (vk, _) in bindings.items():
            if user32.RegisterHotKey(None, hk_id, mods, vk):
                registered_ids.append(hk_id)

        self.active = len(registered_ids) > 0
        ready.set()

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    if hk_id in bindings:
                        try:
                            self._on_action(bindings[hk_id][1])
                        except Exception:
                            pass
        finally:
            for hk_id in registered_ids:
                user32.UnregisterHotKey(None, hk_id)
