"""Privacy-first Windows auto-focus perception (foreground work apps + OS idle timer).

Privacy guarantee:
- Uses ONLY Windows GetLastInputInfo() (returns an opaque idle timestamp — it is
  mathematically impossible to observe which keys are pressed).
- Zero keyboard hooks, zero GetAsyncKeyState polling, zero logging of window titles.
- Optional strict mode (`read_browser_titles=False`) skips reading window titles entirely
  and inspects only the foreground executable name.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
import sys
import threading
import time
from typing import Literal, Optional

import psutil


# Common productivity / coding / reading applications (lowercase process names)
DEFAULT_WORK_PROCESSES: frozenset[str] = frozenset(
    {
        "code.exe",
        "cursor.exe",
        "antigravity.exe",
        "pycharm64.exe",
        "idea64.exe",
        "clion64.exe",
        "webstorm64.exe",
        "goland64.exe",
        "devenv.exe",
        "sublime_text.exe",
        "notepad++.exe",
        "notepad.exe",
        "winword.exe",
        "wps.exe",
        "et.exe",
        "wpp.exe",
        "excel.exe",
        "powerpnt.exe",
        "onenote.exe",
        "notion.exe",
        "obsidian.exe",
        "typora.exe",
        "logseq.exe",
        "acrobat.exe",
        "foxitpdfreader.exe",
        "sumatrapdf.exe",
        "cajviewer.exe",
        "zotero.exe",
        "windowsterminal.exe",
        "powershell.exe",
        "pwsh.exe",
        "wt.exe",
        "matlab.exe",
        "texstudio.exe",
    }
)

# Browser processes optionally checked by tab title keywords for work/study tabs
BROWSER_PROCESSES: frozenset[str] = frozenset(
    {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "arc.exe", "360chrome.exe"}
)

DEFAULT_BROWSER_WORK_KEYWORDS: tuple[str, ...] = (
    "github",
    "gitlab",
    "stackoverflow",
    "stack overflow",
    "leetcode",
    "notion",
    "overleaf",
    "google docs",
    "feishu",
    "飞书",
    "语雀",
    "腾讯文档",
    "石墨",
    "知网",
    "arxiv",
    "scholar",
    "论文",
    "文档",
    "pdf",
    "jupyter",
    "colab",
    "chatgpt",
    "claude",
    "gemini",
)


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _get_os_idle_seconds() -> float:
    """Return seconds since last OS user input using GetLastInputInfo() (zero key inspection)."""
    if sys.platform != "win32":
        return 0.0
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        now_tick = int(kernel32.GetTickCount()) & 0xFFFFFFFF
        elapsed_ms = (now_tick - int(lii.dwTime)) & 0xFFFFFFFF
        return elapsed_ms / 1000.0
    except Exception:
        return 0.0


@dataclass(frozen=True)
class FocusSnapshot:
    enabled: bool
    mode: Literal["off", "auto", "force"]
    focus_score: float       # Smoothed 0.0 (relaxed) -> 1.0 (deep focus)
    target_score: float
    depth: float             # User multiplier 0.0 -> 1.0
    effective_amount: float  # focus_score * depth (fed directly to VocalDistanceProcessor)
    app_name: str
    window_title: str
    is_work_app: bool
    typing_kpm: float        # Kept as 0.0 or activity indicator for backward compatibility
    state_label: str         # Human-friendly Chinese label
    idle_seconds: float = 0.0


def _get_foreground_window_info(read_title: bool = True) -> tuple[int, str, str]:
    """Return (pid, process_name_lower, window_title) of the active Windows foreground window."""
    if sys.platform != "win32":
        return 0, "", ""
    try:
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0, "", ""

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            try:
                proc_name = psutil.Process(pid.value).name().lower()
            except Exception:
                proc_name = ""

        title = ""
        if read_title:
            user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
            user32.GetWindowTextLengthW.restype = ctypes.c_int
            user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetWindowTextW.restype = ctypes.c_int
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(min(length + 1, 256))
                user32.GetWindowTextW(hwnd, buf, len(buf))
                title = buf.value

        return int(pid.value), proc_name, title
    except Exception:
        return 0, "", ""


class FocusMonitor:
    """Privacy-safe background monitor computing NieR-style focus score from active app + OS idle time."""

    def __init__(
        self,
        work_processes: frozenset[str] = DEFAULT_WORK_PROCESSES,
        browser_keywords: tuple[str, ...] = DEFAULT_BROWSER_WORK_KEYWORDS,
        read_browser_titles: bool = True,
    ) -> None:
        self._work_processes = set(work_processes)
        self._browser_keywords = tuple(k.lower() for k in browser_keywords)
        self._read_browser_titles = bool(read_browser_titles)

        self._lock = threading.Lock()
        self._mode: Literal["off", "auto", "force"] = "off"
        self._depth: float = 0.85
        self._focus_score: float = 0.0
        self._target_score: float = 0.0
        self._app_name: str = ""
        self._window_title: str = ""
        self._is_work_app: bool = False
        self._idle_seconds: float = 0.0

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def set_mode(self, mode: Literal["off", "auto", "force"]) -> None:
        with self._lock:
            self._mode = mode
            if mode == "off":
                self._target_score = 0.0
            elif mode == "force":
                self._target_score = 1.0

    def set_read_browser_titles(self, enabled: bool) -> None:
        with self._lock:
            self._read_browser_titles = bool(enabled)
            if not self._read_browser_titles:
                self._window_title = ""

    def set_depth(self, depth: float) -> float:
        with self._lock:
            self._depth = float(min(1.0, max(0.0, depth)))
            return self._depth

    def nudge_depth(self, delta: float) -> float:
        with self._lock:
            self._depth = float(min(1.0, max(0.0, self._depth + delta)))
            return self._depth

    def get_effective_focus(self) -> float:
        with self._lock:
            if self._mode == "off":
                return 0.0
            return float(self._focus_score * self._depth)

    def snapshot(self) -> FocusSnapshot:
        with self._lock:
            eff = 0.0 if self._mode == "off" else float(self._focus_score * self._depth)
            if self._mode == "off":
                label = "已关闭"
            elif self._mode == "force":
                label = "手动专注（人声推远）"
            elif eff >= 0.65:
                label = "深度专注（主唱已退入音乐厅）"
            elif eff >= 0.25:
                label = "轻度阅读/思考（人声微柔化）"
            else:
                label = "放松/切屏（主唱在舞台中央）"

            return FocusSnapshot(
                enabled=self._mode != "off",
                mode=self._mode,
                focus_score=self._focus_score,
                target_score=self._target_score,
                depth=self._depth,
                effective_amount=eff,
                app_name=self._app_name,
                window_title=self._window_title,
                is_work_app=self._is_work_app,
                typing_kpm=0.0,
                state_label=label,
                idle_seconds=self._idle_seconds,
            )

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="FocusStage-FocusMon", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _is_work_context(self, proc_name: str, title: str, read_titles: bool) -> bool:
        if proc_name in self._work_processes:
            return True
        if read_titles and proc_name in BROWSER_PROCESSES and title:
            low_t = title.lower()
            if any(kw in low_t for kw in self._browser_keywords):
                return True
        return False

    def _loop(self) -> None:
        my_pid = os.getpid()
        last_win_poll = 0.0
        last_tick = time.perf_counter()
        cur_app = ""
        cur_title = ""
        cur_is_work = False

        while not self._stop_event.is_set():
            now = time.perf_counter()
            dt = max(0.01, min(0.25, now - last_tick))
            last_tick = now

            with self._lock:
                mode = self._mode
                read_titles = self._read_browser_titles

            # Only query foreground window & OS idle timestamp when auto-sensing is active
            idle_sec = _get_os_idle_seconds() if mode == "auto" else 0.0

            if mode == "auto" and (now - last_win_poll >= 0.40):
                fg_pid, fg_app, fg_title = _get_foreground_window_info(read_title=read_titles)
                if fg_pid != my_pid and fg_title != "FocusStage":
                    cur_app = fg_app
                    cur_title = fg_title if read_titles else ""
                    cur_is_work = self._is_work_context(cur_app, cur_title, read_titles)
                last_win_poll = now

            with self._lock:
                mode = self._mode
                if mode == "off":
                    target = 0.0
                elif mode == "force":
                    target = 1.0
                else:
                    # Privacy-safe focus scoring via process name + OS interaction recency:
                    # - Work app + recent interaction (< 5s): deep focus 1.0
                    # - Work app + reading / thinking (5s - 60s): gentle focus 0.72
                    # - Work app + idle away (> 60s): soft focus 0.55
                    # - Non-work / entertainment / chat app: 0.0 (back to full vocals)
                    if cur_is_work:
                        if idle_sec < 5.0:
                            target = 1.0
                        elif idle_sec < 60.0:
                            target = 0.72
                        else:
                            target = 0.55
                    else:
                        target = 0.0

                tau = 0.55 if target > self._focus_score else 0.85
                alpha = 1.0 - (2.718281828 ** (-dt / tau))
                self._focus_score += (target - self._focus_score) * alpha
                if abs(self._focus_score - target) < 0.005:
                    self._focus_score = target

                self._target_score = target
                self._app_name = cur_app
                self._window_title = cur_title[:42] if read_titles else ""
                self._is_work_app = cur_is_work
                self._idle_seconds = idle_sec

            time.sleep(0.08)
