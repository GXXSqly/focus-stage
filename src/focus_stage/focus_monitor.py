"""Privacy-first 5D continuous cognitive-load & flow-state perception for FocusStage.

Replaces rigid 3-step jumps with smooth, organic continuous vocal distance adaptation:
1. Content Cognitive Tiers: distinguishes writing/coding (0.90-0.95), paper/doc reading (0.65-0.70),
   light office/visual tasks (0.42-0.46), and leisure/chat (0.0).
2. Continuous Work Intensity via GetLastInputInfo().dwTime transitions (4 Hz):
   Measures rolling interaction density (0.0 -> 1.0) with ZERO keylogging — mathematically
   impossible to know which keys were pressed!
3. Flow Momentum Accumulator + Context-Switch Fragmentation Penalty:
   Smoothly sinks into deep flow over ~25s ("fast" default) or ~90s ("gentle"), preserves flow
   across brief <8s chat glances, and penalizes fragmented rapid alt-tabbing.
4. Organic Asymmetric Damping + Deadzone: glides silently without jarring jumps or wobble.
   (Dimension 5 — acoustic vocal-density coupling — runs in RealtimeStemMixer with an A/B toggle.)
"""

from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
import os
import sys
import threading
import time
from typing import Literal, Optional

import psutil


# Tiered cognitive weights: process_name_lower -> (base_weight, human_friendly_label)
PROCESS_COGNITIVE_TIERS: dict[str, tuple[float, str]] = {
    # Tier A1: Intensive writing / verbal composition (highest conflict with song lyrics!)
    "winword.exe": (0.95, "文档写作"),
    "wps.exe": (0.95, "文档写作"),
    "typora.exe": (0.94, "文档写作"),
    "obsidian.exe": (0.92, "笔记写作"),
    "notion.exe": (0.90, "文档写作"),
    "logseq.exe": (0.90, "笔记思考"),
    "texstudio.exe": (0.95, "论文写作"),
    "onenote.exe": (0.88, "笔记整理"),
    # Tier A2: Deep coding / software engineering
    "code.exe": (0.92, "深度编码"),
    "cursor.exe": (0.92, "深度编码"),
    "antigravity.exe": (0.90, "深度开发"),
    "pycharm64.exe": (0.92, "深度编码"),
    "idea64.exe": (0.92, "深度编码"),
    "clion64.exe": (0.92, "深度编码"),
    "webstorm64.exe": (0.92, "深度编码"),
    "goland64.exe": (0.92, "深度编码"),
    "devenv.exe": (0.92, "深度编码"),
    "sublime_text.exe": (0.88, "代码编辑"),
    "notepad++.exe": (0.84, "代码编辑"),
    "matlab.exe": (0.90, "科学计算"),
    # Tier B: Paper reading / study / technical comprehension
    "acrobat.exe": (0.72, "文献阅读"),
    "foxitpdfreader.exe": (0.72, "文献阅读"),
    "sumatrapdf.exe": (0.72, "文献阅读"),
    "cajviewer.exe": (0.74, "论文阅读"),
    "zotero.exe": (0.72, "文献研究"),
    # Tier C: Light office / visual / mechanical tasks (gentle push-back)
    "excel.exe": (0.48, "表格处理"),
    "et.exe": (0.48, "表格处理"),
    "powerpnt.exe": (0.46, "幻灯片编辑"),
    "wpp.exe": (0.46, "幻灯片编辑"),
    "windowsterminal.exe": (0.50, "终端操作"),
    "powershell.exe": (0.48, "终端操作"),
    "pwsh.exe": (0.48, "终端操作"),
    "wt.exe": (0.50, "终端操作"),
    "notepad.exe": (0.56, "轻度笔记"),
    "figma.exe": (0.42, "视觉设计"),
    "photoshop.exe": (0.38, "图像处理"),
    "blender.exe": (0.40, "三维设计"),
}

DEFAULT_WORK_PROCESSES: frozenset[str] = frozenset(PROCESS_COGNITIVE_TIERS.keys())

# Browser processes optionally matched by tab title keywords into tiered cognitive weights
BROWSER_PROCESSES: frozenset[str] = frozenset(
    {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "arc.exe", "360chrome.exe"}
)

# Ordered from highest cognitive load to lightest (first match wins)
BROWSER_TITLE_TIERS: tuple[tuple[tuple[str, ...], float, str], ...] = (
    # Deep writing & online coding
    (
        ("overleaf", "google docs", "腾讯文档", "飞书文档", "语雀", "石墨", "notion", "leetcode", "colab", "jupyter"),
        0.90,
        "在线写作/编码",
    ),
    # Academic papers & deep reading
    (
        ("arxiv", "知网", "scholar", "论文", ".pdf", "pdf", "ieee", "springer", "pubmed", "nature"),
        0.72,
        "文献阅读",
    ),
    # Technical docs & AI reasoning
    (
        ("github", "gitlab", "stackoverflow", "stack overflow", "chatgpt", "claude", "gemini", "deepseek", "文档", "docs", "wiki"),
        0.64,
        "资料思考",
    ),
    # Light web office
    (
        ("飞书", "gmail", "outlook", "mail", "jira", "figma", "canva", "表格", "云盘"),
        0.44,
        "轻度办公",
    ),
)


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _get_os_last_input_info() -> tuple[int, float]:
    """Return (dwTime_tick_ms, idle_seconds) via GetLastInputInfo() (mathematically zero keylogging)."""
    if sys.platform != "win32":
        return 0, 0.0
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0, 0.0
        now_tick = int(kernel32.GetTickCount()) & 0xFFFFFFFF
        dw_time = int(lii.dwTime) & 0xFFFFFFFF
        elapsed_ms = (now_tick - dw_time) & 0xFFFFFFFF
        return dw_time, elapsed_ms / 1000.0
    except Exception:
        return 0, 0.0


@dataclass(frozen=True)
class FocusSnapshot:
    enabled: bool
    mode: Literal["off", "auto", "force"]
    focus_score: float       # Continuous smoothed 0.0 (relaxed) -> 1.0 (deep flow)
    target_score: float
    depth: float             # User max multiplier 0.0 -> 1.0
    effective_amount: float  # focus_score * depth (fed to VocalDistanceProcessor)
    app_name: str
    window_title: str
    is_work_app: bool
    typing_kpm: float        # Legacy compatibility field (always 0.0; no key counting)
    state_label: str         # Human-friendly Chinese status label
    idle_seconds: float = 0.0
    context_label: str = "放松听歌"
    content_weight: float = 0.0
    activity_intensity: float = 0.0   # Continuous 0.0 -> 1.0 interaction density
    flow_momentum: float = 0.0        # Continuous 0.0 -> 1.0 sustained flow buildup
    pace: str = "fast"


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


def classify_cognitive_context(
    proc_name: str,
    title: str,
    read_titles: bool = True,
) -> tuple[float, str]:
    """Classify active window into continuous (cognitive_weight, Chinese_label)."""
    p = (proc_name or "").lower()
    if p in PROCESS_COGNITIVE_TIERS:
        return PROCESS_COGNITIVE_TIERS[p]
    if read_titles and p in BROWSER_PROCESSES and title:
        low_t = title.lower()
        for keywords, weight, label in BROWSER_TITLE_TIERS:
            if any(kw in low_t for kw in keywords):
                return weight, label
    return 0.0, "放松听歌"


class FocusMonitor:
    """5D continuous privacy-safe cognitive-load & flow-state engine."""

    def __init__(
        self,
        read_browser_titles: bool = True,
        pace: Literal["fast", "gentle"] = "gentle",
    ) -> None:
        self._read_browser_titles = bool(read_browser_titles)
        self._pace: Literal["fast", "gentle"] = "fast" if pace == "fast" else "gentle"

        self._lock = threading.Lock()
        self._mode: Literal["off", "auto", "force"] = "off"
        self._depth: float = 0.80
        self._focus_score: float = 0.0
        self._target_score: float = 0.0
        self._app_name: str = ""
        self._window_title: str = ""
        self._is_work_app: bool = False
        self._idle_seconds: float = 0.0
        self._context_label: str = "放松听歌"
        self._content_weight: float = 0.0
        self._activity_intensity: float = 0.0
        self._flow_momentum: float = 0.0

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def set_mode(self, mode: Literal["off", "auto", "force"]) -> None:
        with self._lock:
            self._mode = mode
            if mode == "off":
                self._target_score = 0.0
            elif mode == "force":
                self._target_score = 1.0

    def set_pace(self, pace: str) -> None:
        with self._lock:
            self._pace = "fast" if pace == "fast" else "gentle"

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
            elif eff >= 0.55:
                label = f"{self._context_label} · 深度心流"
            elif eff >= 0.22:
                label = f"{self._context_label} · 温和聚焦"
            elif eff >= 0.06:
                label = f"{self._context_label} · 轻度微推"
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
                context_label=self._context_label,
                content_weight=self._content_weight,
                activity_intensity=self._activity_intensity,
                flow_momentum=self._flow_momentum,
                pace=self._pace,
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

    @staticmethod
    def compute_reading_presence(idle_sec: float) -> float:
        """Continuous desk/reading presence curve (never abrupt 5s/60s cliffs)."""
        if idle_sec <= 22.0:
            return 1.0
        if idle_sec <= 120.0:
            # Smooth cosine glide from 1.0 -> 0.42 over 22s..120s
            frac = (idle_sec - 22.0) / 98.0
            return 0.42 + 0.58 * 0.5 * (1.0 + math.cos(math.pi * frac))
        # Gentle tail toward 0.22 when away > 2 min
        extra = min(1.0, (idle_sec - 120.0) / 180.0)
        return 0.42 - 0.20 * extra

    def step_model(
        self,
        dt: float,
        content_weight: float,
        activity_intensity: float,
        idle_sec: float,
        switches_30s: int,
        away_sec: float,
        pace: Literal["fast", "gentle"],
    ) -> tuple[float, float]:
        """Pure mathematical step for flow_momentum & continuous target_focus (unit-testable!)."""
        # Pace parameters:
        # - "fast":   ~25s to reach ~85% deep flow, 8s brief-chat grace, nimble 2.2s glide
        # - "gentle": ~90s smooth immersion, 12s brief-chat grace, silky 5.5s glide
        if pace == "gentle":
            min_entry = 0.22
            rise_tau = 56.0
            grace_sec = 12.0
            away_decay_tau = 7.5
        else:
            min_entry = 0.36
            rise_tau = 16.0
            grace_sec = 8.0
            away_decay_tau = 3.8

        reading_pres = self.compute_reading_presence(idle_sec)

        # Update flow momentum accumulator
        if content_weight > 0.05:
            # Faster immersion when actively interacting; gentle immersion when reading calmly
            speed_boost = 0.65 + 0.70 * activity_intensity
            step_up = 1.0 - math.exp(-(dt * speed_boost) / rise_tau)
            self._flow_momentum += (1.0 - self._flow_momentum) * step_up
        else:
            # Brief < grace_sec glance at QQ/WeChat preserves flow momentum softly; longer away relaxes cleanly
            decay_tau = (away_decay_tau * 3.5) if away_sec < grace_sec else away_decay_tau
            step_dn = 1.0 - math.exp(-dt / decay_tau)
            self._flow_momentum *= (1.0 - step_dn)
            if self._flow_momentum < 0.005:
                self._flow_momentum = 0.0

        if content_weight <= 0.05:
            # During brief < 3s glance away, keep slight cushion; beyond grace_sec drop smoothly to 0
            if away_sec < grace_sec * 0.45 and self._flow_momentum > 0.35:
                return self._flow_momentum, self._target_score * 0.85
            return self._flow_momentum, 0.0

        # Context-switch fragmentation penalty (zero penalty for <= 4 switches/30s like IDE <-> docs)
        frag_mult = 1.0 if switches_30s <= 4 else max(0.55, 1.0 - 0.075 * (switches_30s - 4))

        # Continuous intensity modulation: 0.56 (calm reading) .. 1.00 (intense continuous editing)
        effort = 0.56 + 0.44 * (0.68 * activity_intensity + 0.32 * reading_pres)
        flow_curve = min_entry + (1.0 - min_entry) * self._flow_momentum

        raw_target = content_weight * effort * flow_curve * frag_mult
        return self._flow_momentum, float(min(1.0, max(0.0, raw_target)))

    def _loop(self) -> None:
        my_pid = os.getpid()
        last_win_poll = 0.0
        last_act_poll = 0.0
        last_tick = time.perf_counter()

        cur_app = ""
        cur_title = ""
        cur_weight = 0.0
        cur_ctx_label = "放松听歌"
        away_since: Optional[float] = None

        # 16-second rolling activity window sampled every 250ms (64 slots)
        act_samples: deque[float] = deque(maxlen=64)
        prev_dw_time = -1
        activity_intensity = 0.0

        # Rolling 30s window switch timestamps for fragmentation detection
        switch_times: deque[float] = deque()
        last_fg_sig = ""

        while not self._stop_event.is_set():
            now = time.perf_counter()
            dt = max(0.01, min(0.30, now - last_tick))
            last_tick = now

            with self._lock:
                mode = self._mode
                read_titles = self._read_browser_titles
                pace = self._pace

            idle_sec = 0.0
            if mode == "auto":
                # 1) 4 Hz privacy-safe interaction density via GetLastInputInfo().dwTime changes
                if now - last_act_poll >= 0.25:
                    dw_time, idle_sec = _get_os_last_input_info()
                    if prev_dw_time >= 0:
                        changed = 1.0 if (dw_time != prev_dw_time and idle_sec < 1.2) else 0.0
                        act_samples.append(changed)
                    prev_dw_time = dw_time
                    last_act_poll = now

                    if act_samples:
                        n = len(act_samples)
                        # Weight recent 6s (last 24 slots) higher than older 10s for responsive yet smooth feel
                        recent_slice = list(act_samples)[-24:]
                        recent_avg = sum(recent_slice) / len(recent_slice)
                        full_avg = sum(act_samples) / n
                        raw_dens = 0.65 * recent_avg + 0.35 * full_avg
                        # Continuous active typing/editing (~2.4+ ticks/sec = 0.60 slot hit rate) saturates to 1.0
                        activity_intensity = min(1.0, raw_dens / 0.58)
                else:
                    _, idle_sec = _get_os_last_input_info()

                # 2) Foreground window classification every 0.45s
                if now - last_win_poll >= 0.45:
                    fg_pid, fg_app, fg_title = _get_foreground_window_info(read_title=read_titles)
                    if fg_pid != my_pid and fg_title != "FocusStage":
                        sig = f"{fg_app}|{(fg_title[:24] if fg_app in BROWSER_PROCESSES else '')}"
                        if last_fg_sig and sig != last_fg_sig:
                            switch_times.append(now)
                        last_fg_sig = sig

                        cur_app = fg_app
                        cur_title = fg_title if read_titles else ""
                        cur_weight, cur_ctx_label = classify_cognitive_context(cur_app, cur_title, read_titles)
                        if cur_weight > 0.05:
                            away_since = None
                        elif away_since is None:
                            away_since = now
                    last_win_poll = now

                while switch_times and (now - switch_times[0]) > 30.0:
                    switch_times.popleft()

            away_sec = 0.0 if away_since is None else (now - away_since)

            with self._lock:
                mode = self._mode
                pace = self._pace
                if mode == "off":
                    target = 0.0
                    self._flow_momentum = 0.0
                    tau = 0.70
                elif mode == "force":
                    target = 1.0
                    tau = 0.55
                else:
                    _, target = self.step_model(
                        dt=dt,
                        content_weight=cur_weight,
                        activity_intensity=activity_intensity,
                        idle_sec=idle_sec,
                        switches_30s=len(switch_times),
                        away_sec=away_sec,
                        pace=pace,
                    )
                    # Organic slow damping so changes feel effortless and never twitchy
                    if pace == "gentle":
                        tau = 5.2 if target > self._focus_score else 3.8
                    else:
                        tau = 2.4 if target > self._focus_score else 1.8

                # Tiny micro-deadzone (1.2%) prevents imperceptible jitter while staying smooth
                diff = target - self._focus_score
                if mode == "auto" and abs(diff) < 0.012 and target > 0.02:
                    pass
                else:
                    alpha = 1.0 - math.exp(-dt / max(tau, 0.1))
                    self._focus_score += diff * alpha
                    if abs(self._focus_score - target) < 0.004:
                        self._focus_score = target

                self._target_score = target
                self._app_name = cur_app
                self._window_title = cur_title[:42] if read_titles else ""
                self._is_work_app = cur_weight > 0.05
                self._idle_seconds = idle_sec
                self._context_label = cur_ctx_label
                self._content_weight = cur_weight
                self._activity_intensity = activity_intensity

            time.sleep(0.08)
