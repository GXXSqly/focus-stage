"""FocusStage Phase 3: Warm Vintage Paper / Analog Hi-Fi floating capsule + system tray."""

from __future__ import annotations

import ctypes
import math
import random
import sys
import time
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QActionGroup,
    QBrush,
    QColor,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from focus_stage.audio_devices import (
    AudioDeviceInfo,
    _is_bluetooth_hint,
    get_live_active_output_endpoints,
    get_live_default_output_endpoint,
    is_safe_playback_endpoint_name,
    list_audio_devices,
)
from focus_stage.engine import FocusStageEngine, detect_gpu_short_name
from focus_stage.hotkeys import WindowsGlobalHotkeyListener
from focus_stage.mixer import PRESETS
from focus_stage.process_loopback import (
    KNOWN_PLAYER_LABELS,
    is_process_loopback_supported,
    list_capturable_audio_processes,
)
from focus_stage.separator import StreamingConfig
from focus_stage.settings import UserSettings
from focus_stage.system_integration import (
    ICON_PATH,
    create_desktop_shortcut,
    ensure_vintage_icon,
    is_autostart_enabled,
    set_autostart,
)


LATENCY_PROFILES: dict[str, tuple[float, float, float]] = {
    "fast": (0.22, 0.15, 0.08),
    "balanced": (0.48, 0.22, 0.10),
}

MODEL_LABELS: list[tuple[str, str, str]] = [
    ("scnet", "SCNet 4轨", "轻量 4 轨 · SCNet-Large（省卡推荐）"),
    ("roformer", "RoFormer", "极致清唱 · RoFormer（发烧高负载）"),
    ("vocals_ft", "Demucs", "经典精调人声 · Demucs"),
]

# Warm vintage stationery & analog Hi-Fi accent palette
# (key, label, accent_hex, tooltip)
COMPACT_MODE_BUTTONS: list[tuple[str, str, str, str]] = [
    ("1", "原声", "#4D7C5B", "100% 透明无损原声 (Ctrl+Alt+1)"),
    ("2", "专注", "#B85D3B", "主唱立刻温和推远（默认 50%），保留伴奏律动 (Ctrl+Alt+2)"),
    ("3", "连麦", "#C96A2B", "平时清晰原声，开口或腾讯会议/QQ/微信出声 20ms 消原唱 (Ctrl+Alt+3)"),
    ("4", "双开", "#8B4553", "干活窗口自动推远（上限 80%）+ 开口/开会 20ms 消原唱 (Ctrl+Alt+4)"),
    ("5", "深夜", "#6B5B7B", "柔化高频齿音与突袭鼓点，深夜护耳 (Ctrl+Alt+5)"),
    ("b", "直通", "#A67C2E", "零 AI 延迟直出，看视频 / MV 专用 (Ctrl+Alt+B)"),
]

MODE_ACCENT: dict[str, str] = {k: col for k, _, col, _ in COMPACT_MODE_BUTTONS}
MODE_ACCENT["6"] = "#5A7D6C"
MODE_ACCENT["7"] = "#A65363"


def _build_paper_grain_pixmap(size: int = 96) -> QPixmap:
    """Create a subtle organic warm cotton-paper fiber texture tile (cached once)."""
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    rng = random.Random(2026)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, False)

    # Fine warm speckle grain
    for _ in range(size * size // 3):
        x = rng.randrange(size)
        y = rng.randrange(size)
        if rng.random() < 0.55:
            # Subtle warm kraft fiber speck
            p.setPen(QColor(115, 82, 50, rng.randint(5, 13)))
        else:
            # Subtle cotton bright highlight speck
            p.setPen(QColor(255, 250, 240, rng.randint(7, 16)))
        p.drawPoint(x, y)

    # A few tiny delicate paper fibers
    for _ in range(18):
        x = rng.uniform(0, size)
        y = rng.uniform(0, size)
        dx = rng.uniform(-6, 6)
        dy = rng.uniform(-2, 2)
        p.setPen(QPen(QColor(130, 96, 62, 10), 0.7))
        p.drawLine(QPointF(x, y), QPointF(x + dx, y + dy))

    p.end()
    return QPixmap.fromImage(img)


def _make_orb_icon(color_hex: str, size: int = 64) -> QIcon:
    """Crisp mini vinyl record tray icon tinted with warm state color."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    cx, cy = size / 2.0, size / 2.0
    r = size * 0.44

    # Dark espresso vinyl body
    p.setPen(QPen(QColor("#D8C3A5"), 2.0))
    p.setBrush(QColor("#3A2E26"))
    p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

    # Subtle vinyl groove ring
    p.setPen(QPen(QColor(255, 245, 230, 48), 1.4))
    p.setBrush(Qt.NoBrush)
    gr = r * 0.72
    p.drawEllipse(QRectF(cx - gr, cy - gr, gr * 2, gr * 2))

    # Warm colored record center label
    lr = r * 0.44
    p.setPen(QPen(QColor(255, 250, 240, 180), 1.2))
    p.setBrush(QColor(color_hex))
    p.drawEllipse(QRectF(cx - lr, cy - lr, lr * 2, lr * 2))

    # Brass spindle hole
    hr = r * 0.13
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#FAF3E6"))
    p.drawEllipse(QRectF(cx - hr, cy - hr, hr * 2, hr * 2))
    p.end()
    return QIcon(pm)


class VinylIndicator(QWidget):
    """Animated mini vintage vinyl record & warm vacuum-tube glow indicator."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(26, 26)
        self._color = QColor("#B85D3B")
        self._angle = 0.0
        self._pulse_phase = 0.0
        self._spinning = True
        self._fast_pulse = False

    def set_state(self, color_hex: str, spinning: bool = True, fast_pulse: bool = False) -> None:
        self._color = QColor(color_hex)
        self._spinning = spinning
        self._fast_pulse = fast_pulse

    def step_animation(self) -> None:
        if self._spinning:
            self._angle = (self._angle + 3.2) % 360.0
        self._pulse_phase = (self._pulse_phase + (0.26 if self._fast_pulse else 0.08)) % (2.0 * math.pi)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        pulse = 0.5 + 0.5 * math.sin(self._pulse_phase)

        # Warm ambient glow halo behind vinyl when active/ducking
        halo_r = 10.5 + (2.2 * pulse if self._fast_pulse else 1.0 * pulse)
        glow = QRadialGradient(cx, cy, halo_r)
        c_in = QColor(self._color)
        c_in.setAlpha(int(65 + 55 * pulse) if self._fast_pulse else 42)
        c_out = QColor(self._color)
        c_out.setAlpha(0)
        glow.setColorAt(0.2, c_in)
        glow.setColorAt(1.0, c_out)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QRectF(cx - halo_r, cy - halo_r, halo_r * 2, halo_r * 2))

        # Spinning vinyl disc
        p.save()
        p.translate(cx, cy)
        p.rotate(self._angle)

        r = 9.4
        p.setPen(QPen(QColor(138, 108, 78, 160), 0.9))
        p.setBrush(QColor("#3B2F26"))
        p.drawEllipse(QRectF(-r, -r, r * 2, r * 2))

        # Vinyl sheen arc so rotation is subtly visible
        p.setPen(QPen(QColor(255, 244, 226, 75), 1.0, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(-6.7, -6.7, 13.4, 13.4), 25 * 16, 65 * 16)
        p.drawArc(QRectF(-6.7, -6.7, 13.4, 13.4), 205 * 16, 65 * 16)

        # Warm colored center record label
        lr = 4.2
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(QRectF(-lr, -lr, lr * 2, lr * 2))

        # Warm ivory center spindle
        p.setBrush(QColor("#FAF3E6"))
        p.drawEllipse(QRectF(-1.25, -1.25, 2.5, 2.5))
        p.restore()
        p.end()


class VectorIconButton(QPushButton):
    """Minimal warm-ink antialiased hairline vector icon button."""

    def __init__(self, kind: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._kind = kind
        self._hovered = False
        self.setFixedSize(26, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)

        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(184, 93, 59, 34))
            p.drawEllipse(r)
        elif self._hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(92, 68, 46, 22))
            p.drawEllipse(r)

        stroke = (
            QColor("#B85D3B")
            if self.isChecked()
            else (QColor("#3B2F26") if self._hovered else QColor("#7C6A58"))
        )
        p.setPen(QPen(stroke, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)

        cx, cy = self.width() / 2.0, self.height() / 2.0

        if self._kind == "chevron_down":
            path = QPainterPath()
            path.moveTo(cx - 4.0, cy - 1.5)
            path.lineTo(cx, cy + 2.3)
            path.lineTo(cx + 4.0, cy - 1.5)
            p.drawPath(path)
        elif self._kind == "chevron_up":
            path = QPainterPath()
            path.moveTo(cx - 4.0, cy + 1.8)
            path.lineTo(cx, cy - 2.0)
            path.lineTo(cx + 4.0, cy + 1.8)
            p.drawPath(path)
        elif self._kind == "hide":
            p.drawLine(QPointF(cx - 4.3, cy), QPointF(cx + 4.3, cy))
        elif self._kind == "pin":
            p.save()
            p.translate(cx, cy)
            p.rotate(0 if self.isChecked() else 35)
            p.drawLine(QPointF(-3.0, -4.0), QPointF(3.0, -4.0))
            p.drawLine(QPointF(-2.0, -4.0), QPointF(-2.6, 0.6))
            p.drawLine(QPointF(2.0, -4.0), QPointF(2.6, 0.6))
            p.drawLine(QPointF(-3.8, 0.6), QPointF(3.8, 0.6))
            p.drawLine(QPointF(0.0, 0.6), QPointF(0.0, 4.8))
            p.restore()
        elif self._kind == "prev":
            p.drawLine(QPointF(cx - 4.0, cy - 3.6), QPointF(cx - 4.0, cy + 3.6))
            tri = QPainterPath()
            tri.moveTo(cx + 3.6, cy - 3.6)
            tri.lineTo(cx - 2.2, cy)
            tri.lineTo(cx + 3.6, cy + 3.6)
            tri.closeSubpath()
            p.setBrush(stroke)
            p.drawPath(tri)
        elif self._kind == "next":
            p.drawLine(QPointF(cx + 4.0, cy - 3.6), QPointF(cx + 4.0, cy + 3.6))
            tri = QPainterPath()
            tri.moveTo(cx - 3.6, cy - 3.6)
            tri.lineTo(cx + 2.2, cy)
            tri.lineTo(cx - 3.6, cy + 3.6)
            tri.closeSubpath()
            p.setBrush(stroke)
            p.drawPath(tri)
        elif self._kind == "play":
            tri = QPainterPath()
            tri.moveTo(cx - 2.8, cy - 4.0)
            tri.lineTo(cx + 4.2, cy)
            tri.lineTo(cx - 2.8, cy + 4.0)
            tri.closeSubpath()
            p.setBrush(stroke)
            p.drawPath(tri)
        elif self._kind == "pause":
            p.drawLine(QPointF(cx - 2.4, cy - 3.8), QPointF(cx - 2.4, cy + 3.8))
            p.drawLine(QPointF(cx + 2.4, cy - 3.8), QPointF(cx + 2.4, cy + 3.8))
        p.end()


class _EngineStarterThread(QThread):
    status_message = Signal(str)
    started_ok = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        settings: UserSettings,
        old_engine: Optional[FocusStageEngine] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._old_engine = old_engine

    def run(self) -> None:
        try:
            if self._old_engine is not None:
                self.status_message.emit("正在切换声场引擎...")
                self._old_engine.stop()

            model = self._settings.model_name
            lat = self._settings.latency if self._settings.latency in LATENCY_PROFILES else "balanced"
            hop, la, fade = LATENCY_PROFILES[lat]
            if model == "roformer":
                ctx = 2.2 if lat == "fast" else 3.0
                if lat == "balanced":
                    # 0.52s hop halves RoFormer GPU load (~60% -> ~32%) & raises anti-stutter ceiling to 520ms!
                    hop = 0.52
            elif model == "scnet":
                ctx = 2.4 if lat == "fast" else 3.2
                if lat == "balanced":
                    # 0.52s hop + 3.2s ctx keeps SCNet ultra-light (~0.4-0.5 GB VRAM, ~14% GPU, ~440ms headroom!)
                    hop = 0.52
            else:
                ctx = None

            cfg = StreamingConfig(
                model_name=model,
                hop_sec=hop,
                lookahead_sec=la,
                fade_sec=fade,
                context_sec=ctx,
                precision="bf16" if model == "roformer" else "fp16",
            )
            engine = FocusStageEngine(
                streaming_config=cfg,
                output_device_spec=self._settings.output_device_keyword,
                mic_keyword=self._settings.mic_keyword,
                capture_mode=self._settings.capture_mode,
                capture_process_name=self._settings.capture_process_name,
            )
            # Load & warm up CUDA GPU model in background QThread; WASAPI streams open on Qt Main Thread!
            engine.prepare_model(status_cb=lambda msg: self.status_message.emit(msg))
            self.started_ok.emit(engine)
        except Exception as exc:
            self.failed.emit(str(exc))


class FocusStagePillWindow(QWidget):
    """Warm vintage paper translucent desktop capsule + system tray."""

    hotkey_received = Signal(str)
    _SHADOW_MARGIN = 10

    def __init__(self) -> None:
        super().__init__()
        self.settings = UserSettings.load()
        self.engine: Optional[FocusStageEngine] = None
        self._starter: Optional[_EngineStarterThread] = None
        self._engine_loading = False
        self._gpu_label = detect_gpu_short_name()
        self._status_override = f"正在唤醒 {self._gpu_label}..."
        self._last_tray_color = ""
        self._drag_offset: Optional[QPoint] = None
        self._updating_controls = False
        self._tray_tip_shown = False
        self._last_dev_check = 0.0
        self._auto_recover_pending = False
        self._known_safe_output_ids: set[str] = set()
        self._pending_prefer_output: Optional[str] = None
        self._pending_retries: int = 0
        self._endpoint_gone_strikes: int = 0
        self._paper_grain = _build_paper_grain_pixmap(96)

        self._setup_window_flags()
        self._build_ui()
        self._apply_styles()
        self._setup_tray()
        self._restore_position()

        self.hotkey_received.connect(self._on_global_action)
        self._hotkeys = WindowsGlobalHotkeyListener(
            on_action=lambda act: self.hotkey_received.emit(act),
            include_hide_toggle=True,
        )
        self._hotkeys.start()

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(66)
        self._ui_timer.timeout.connect(self._on_ui_tick)
        self._ui_timer.start()

        QTimer.singleShot(80, self._start_or_reload_engine)

    def _setup_window_flags(self) -> None:
        flags = Qt.FramelessWindowHint | Qt.Tool
        if self.settings.always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("FocusStage")

    def _build_ui(self) -> None:
        m = self._SHADOW_MARGIN
        root = QVBoxLayout(self)
        root.setContentsMargins(m + 12, m + 9, m + 12, m + 9)
        root.setSpacing(8)

        # ---- Top Vintage Stationery Capsule Row ----
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.vinyl = VinylIndicator(self)
        top_row.addWidget(self.vinyl)

        # Recessed warm kraft-paper segmented groove
        self.seg_track = QFrame()
        self.seg_track.setObjectName("segTrack")
        seg_lay = QHBoxLayout(self.seg_track)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(2)

        self.mode_buttons: dict[str, QPushButton] = {}
        for key, label, _, tip in COMPACT_MODE_BUTTONS:
            btn = QPushButton(label)
            btn.setObjectName(f"segBtn_{key}")
            btn.setProperty("segRole", "true")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(tip)
            btn.setFixedHeight(28)
            btn.setMinimumWidth(46)
            btn.clicked.connect(lambda checked=False, k=key: self._on_mode_clicked(k))
            self.mode_buttons[key] = btn
            seg_lay.addWidget(btn)

        top_row.addWidget(self.seg_track, 1)

        self.btn_expand = VectorIconButton("chevron_up" if self.settings.expanded else "chevron_down", self)
        self.btn_expand.setToolTip("展开 / 收起调音台")
        self.btn_expand.clicked.connect(self._toggle_drawer)
        top_row.addWidget(self.btn_expand)

        self.btn_pin = VectorIconButton("pin", self)
        self.btn_pin.setCheckable(True)
        self.btn_pin.setChecked(self.settings.always_on_top)
        self.btn_pin.setToolTip("窗口置顶")
        self.btn_pin.clicked.connect(self._toggle_pin)
        top_row.addWidget(self.btn_pin)

        self.btn_hide = VectorIconButton("hide", self)
        self.btn_hide.setToolTip("收进右下角托盘 (Ctrl+Alt+H 随时呼出)")
        self.btn_hide.clicked.connect(self._hide_to_tray)
        top_row.addWidget(self.btn_hide)

        root.addLayout(top_row)

        # Compact 1-line subtitle (shown only for helpful status/ducking/loading)
        self.compact_hint = QLabel(f"正在唤醒 {self._gpu_label}...")
        self.compact_hint.setObjectName("compactHint")
        self.compact_hint.setAlignment(Qt.AlignCenter)
        root.addWidget(self.compact_hint)

        # ---- Expanded Vintage Analog Control Sheet ----
        self.drawer = QFrame()
        self.drawer.setObjectName("drawerPanel")
        d_lay = QVBoxLayout(self.drawer)
        d_lay.setContentsMargins(13, 11, 13, 10)
        d_lay.setSpacing(9)

        self.lbl_mic_warn = QLabel("提示：系统默认麦克风仍是 CABLE Output，请去 Windows 声音设置改回 Realtek 麦克风阵列")
        self.lbl_mic_warn.setObjectName("warnBanner")
        self.lbl_mic_warn.setWordWrap(True)
        self.lbl_mic_warn.setVisible(False)
        d_lay.addWidget(self.lbl_mic_warn)

        self.lbl_echo_warn = QLabel("")
        self.lbl_echo_warn.setObjectName("warnBanner")
        self.lbl_echo_warn.setWordWrap(True)
        self.lbl_echo_warn.setVisible(False)
        d_lay.addWidget(self.lbl_echo_warn)

        # Vintage editorial Now-Playing + minimal media transport bar (SMTC linked)
        np_row = QHBoxLayout()
        np_row.setSpacing(4)
        self.lbl_now_playing = QLabel("♪ 等待音乐播放...")
        self.lbl_now_playing.setObjectName("nowPlayingLabel")
        np_row.addWidget(self.lbl_now_playing, 1)

        self.btn_prev = VectorIconButton("prev", self)
        self.btn_prev.setFixedSize(22, 22)
        self.btn_prev.setToolTip("上一首")
        self.btn_prev.clicked.connect(lambda: self._send_media_cmd("prev"))
        np_row.addWidget(self.btn_prev)

        self.btn_play_pause = VectorIconButton("pause", self)
        self.btn_play_pause.setFixedSize(22, 22)
        self.btn_play_pause.setToolTip("播放 / 暂停")
        self.btn_play_pause.clicked.connect(lambda: self._send_media_cmd("play_pause"))
        np_row.addWidget(self.btn_play_pause)

        self.btn_next = VectorIconButton("next", self)
        self.btn_next.setFixedSize(22, 22)
        self.btn_next.setToolTip("下一首")
        self.btn_next.clicked.connect(lambda: self._send_media_cmd("next"))
        np_row.addWidget(self.btn_next)
        d_lay.addLayout(np_row)

        div_top = QFrame()
        div_top.setObjectName("paperRule")
        div_top.setFixedHeight(1)
        d_lay.addWidget(div_top)

        # 4 tactile analog faders
        self.lbl_vocals_title, self.sld_vocals, self.lbl_vocals_val = self._make_fader_row(
            d_lay, "主唱音量", 0, 130, 100, self._on_vocals_slider
        )
        self.lbl_accomp_title, self.sld_accomp, self.lbl_accomp_val = self._make_fader_row(
            d_lay, "伴奏音量", 0, 130, 100, self._on_accomp_slider
        )
        init_f = int(
            round(
                (self.settings.focus_depth_dual_max if self.settings.preset_key == "4" else self.settings.focus_depth_manual)
                * 100
            )
        )
        self.lbl_focus_title, self.sld_focus, self.lbl_focus_val = self._make_fader_row(
            d_lay,
            "推远上限" if self.settings.preset_key == "4" else "推远深度",
            0,
            100,
            init_f,
            self._on_focus_depth_slider,
        )
        _, self.sld_opacity, self.lbl_opacity_val = self._make_fader_row(
            d_lay,
            "纸面透光",
            40,
            96,
            int(round(self.settings.glass_opacity * 100)),
            self._on_opacity_slider,
        )

        # Editorial hairline rule
        div = QFrame()
        div.setObjectName("paperRule")
        div.setFixedHeight(1)
        d_lay.addWidget(div)

        # Single warm status line + subtle terracotta meter
        st_row = QHBoxLayout()
        st_row.setSpacing(8)
        self.lbl_live_status = QLabel("声场待命中")
        self.lbl_live_status.setObjectName("statusLine")
        self.bar_focus = QProgressBar()
        self.bar_focus.setObjectName("miniBar")
        self.bar_focus.setRange(0, 100)
        self.bar_focus.setTextVisible(False)
        self.bar_focus.setFixedSize(64, 5)
        st_row.addWidget(self.lbl_live_status, 1)
        st_row.addWidget(self.bar_focus)
        d_lay.addLayout(st_row)

        # Row 1: Capture Source / Pure Accomp / Pure Vocals / Warm Paper Tone switcher
        chip_row1 = QHBoxLayout()
        chip_row1.setSpacing(6)

        self.btn_source_chip = QPushButton()
        self.btn_source_chip.setObjectName("chipMenuBtn")
        self.btn_source_chip.setCursor(Qt.PointingHandCursor)
        self.btn_source_chip.setToolTip("选择音频抓取方式：免 VB-Cable 单进程直抓 / 指定播放器 / VB-Cable")
        self.btn_source_chip.clicked.connect(self._popup_source_menu)
        chip_row1.addWidget(self.btn_source_chip, 1)

        self.btn_ktv = QPushButton("纯伴奏")
        self.btn_ktv.setObjectName("chipBtn")
        self.btn_ktv.setCursor(Qt.PointingHandCursor)
        self.btn_ktv.setToolTip("纯伴奏 KTV 模式 (Ctrl+Alt+6)")
        self.btn_ktv.clicked.connect(lambda: self._on_mode_clicked("6"))
        chip_row1.addWidget(self.btn_ktv)

        self.btn_acapella = QPushButton("纯人声")
        self.btn_acapella.setObjectName("chipBtn")
        self.btn_acapella.setCursor(Qt.PointingHandCursor)
        self.btn_acapella.setToolTip("仅听纯人声模式 (Ctrl+Alt+7)")
        self.btn_acapella.clicked.connect(lambda: self._on_mode_clicked("7"))
        chip_row1.addWidget(self.btn_acapella)

        self.btn_tone = QPushButton("旧书牛皮" if self.settings.paper_tone == "kraft" else "宣纸暖白")
        self.btn_tone.setObjectName("chipBtn")
        self.btn_tone.setCursor(Qt.PointingHandCursor)
        self.btn_tone.setToolTip("切换复古纸色（宣纸暖白 / 旧书牛皮）")
        self.btn_tone.clicked.connect(self._toggle_paper_tone)
        chip_row1.addWidget(self.btn_tone)

        d_lay.addLayout(chip_row1)

        # Row 2: Compact menu chips (Engine, Latency, Output Headphones) + GPU stamp
        chip_row2 = QHBoxLayout()
        chip_row2.setSpacing(6)

        self.btn_model_chip = QPushButton()
        self.btn_model_chip.setObjectName("chipMenuBtn")
        self.btn_model_chip.setCursor(Qt.PointingHandCursor)
        self.btn_model_chip.clicked.connect(self._popup_model_menu)
        chip_row2.addWidget(self.btn_model_chip)

        self.btn_latency_chip = QPushButton()
        self.btn_latency_chip.setObjectName("chipMenuBtn")
        self.btn_latency_chip.setCursor(Qt.PointingHandCursor)
        self.btn_latency_chip.clicked.connect(self._popup_latency_menu)
        chip_row2.addWidget(self.btn_latency_chip)

        self.btn_output_chip = QPushButton()
        self.btn_output_chip.setObjectName("chipMenuBtn")
        self.btn_output_chip.setCursor(Qt.PointingHandCursor)
        self.btn_output_chip.clicked.connect(self._popup_output_menu)
        chip_row2.addWidget(self.btn_output_chip, 1)

        self.lbl_perf = QLabel(self._gpu_label)
        self.lbl_perf.setObjectName("perfBadge")
        chip_row2.addWidget(self.lbl_perf)

        d_lay.addLayout(chip_row2)

        root.addWidget(self.drawer)
        self.drawer.setVisible(self.settings.expanded)
        self._refresh_chip_labels()
        self.setFixedWidth(452 + 2 * m)
        self.adjustSize()

    def _make_fader_row(
        self,
        parent_layout: QVBoxLayout,
        title: str,
        min_v: int,
        max_v: int,
        init_v: int,
        on_change,
    ) -> tuple[QLabel, QSlider, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(10)
        lbl = QLabel(title)
        lbl.setObjectName("sliderLabel")
        lbl.setFixedWidth(56)

        sld = QSlider(Qt.Horizontal)
        sld.setObjectName("vintageFader")
        sld.setRange(min_v, max_v)
        sld.setValue(init_v)
        sld.setCursor(Qt.PointingHandCursor)
        sld.valueChanged.connect(on_change)

        val_lbl = QLabel(f"{init_v}%")
        val_lbl.setObjectName("sliderVal")
        val_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        val_lbl.setFixedWidth(36)

        row.addWidget(lbl)
        row.addWidget(sld, 1)
        row.addWidget(val_lbl)
        parent_layout.addLayout(row)
        return lbl, sld, val_lbl

    def _apply_styles(self) -> None:
        mode_rules = []
        for key, _, accent, _ in COMPACT_MODE_BUTTONS:
            mode_rules.append(
                f"""
                QPushButton#segBtn_{key}:checked {{
                    background-color: rgba(255, 252, 245, 245);
                    color: {accent};
                    border: 1px solid rgba(180, 146, 112, 95);
                }}
                """
            )

        self.setStyleSheet(
            """
            QWidget {
                font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
                color: #3B2F26;
            }
            QFrame#segTrack {
                background-color: rgba(116, 86, 56, 22);
                border: 1px solid rgba(138, 106, 74, 48);
                border-radius: 17px;
            }
            QPushButton[segRole="true"] {
                background-color: transparent;
                color: #6B5847;
                border: 1px solid transparent;
                border-radius: 14px;
                padding: 0 8px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton[segRole="true"]:hover {
                background-color: rgba(255, 250, 240, 125);
                color: #3B2F26;
            }
            QLabel#compactHint {
                color: #7C6A58;
                font-size: 11px;
                font-weight: 500;
                padding: 0 6px;
            }
            QLabel#nowPlayingLabel {
                color: #3B2F26;
                font-size: 12px;
                font-weight: 600;
            }
            QFrame#drawerPanel {
                background-color: rgba(255, 251, 243, 120);
                border: 1px solid rgba(154, 122, 88, 65);
                border-radius: 16px;
            }
            QFrame#paperRule {
                background-color: rgba(140, 108, 76, 42);
                border: none;
            }
            QLabel#warnBanner {
                background-color: rgba(252, 228, 220, 235);
                color: #9A3412;
                border: 1px solid rgba(217, 119, 87, 160);
                border-radius: 9px;
                padding: 5px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            QLabel#sliderLabel {
                color: #544335;
                font-size: 12px;
                font-weight: 500;
            }
            QLabel#sliderVal {
                color: #A85232;
                font-size: 11px;
                font-weight: 700;
            }
            QSlider#vintageFader::groove:horizontal {
                height: 4px;
                border-radius: 2px;
                background: rgba(116, 86, 56, 36);
            }
            QSlider#vintageFader::sub-page:horizontal {
                height: 4px;
                border-radius: 2px;
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #C88A55, stop:1 #B85D3B);
            }
            QSlider#vintageFader::handle:horizontal {
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 7px;
                background: #FFFDF8;
                border: 2px solid #B85D3B;
            }
            QLabel#statusLine {
                color: #5C4B3B;
                font-size: 11px;
                font-weight: 500;
            }
            QProgressBar#miniBar {
                background-color: rgba(116, 86, 56, 30);
                border-radius: 2px;
                border: none;
            }
            QProgressBar#miniBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #C88A55, stop:1 #B85D3B);
                border-radius: 2px;
            }
            QPushButton#chipBtn, QPushButton#chipMenuBtn {
                background-color: rgba(255, 251, 243, 175);
                color: #4D3D30;
                border: 1px solid rgba(154, 122, 88, 72);
                border-radius: 11px;
                padding: 4px 10px;
                font-size: 11px;
                font-weight: 500;
            }
            QPushButton#chipBtn:hover, QPushButton#chipMenuBtn:hover {
                background-color: rgba(255, 253, 248, 242);
                color: #2E231B;
                border: 1px solid rgba(184, 93, 59, 130);
            }
            QLabel#perfBadge {
                color: #8C7865;
                font-size: 10px;
                font-weight: 600;
                padding: 0 3px;
            }
            QMenu {
                background-color: #FAF3E6;
                color: #3B2F26;
                border: 1px solid #CBB69C;
                border-radius: 10px;
                padding: 5px;
                font-size: 12px;
            }
            QMenu::item {
                padding: 6px 18px 6px 12px;
                border-radius: 6px;
            }
            QMenu::item:selected {
                background-color: rgba(184, 93, 59, 32);
                color: #9A4223;
            }
            """
            + "\n".join(mode_rules)
        )

    def paintEvent(self, event) -> None:
        """Draw translucent warm vintage cotton-paper card with organic grain & warm shadow."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        m = self._SHADOW_MARGIN
        card = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        radius = 24.0 if not self.drawer.isVisible() else 20.0

        # Warm sepia diffused ambient shadow
        for i in range(4):
            pad = (4 - i) * 2.0
            s_rect = card.adjusted(-pad, -pad + 2.0, pad, pad + 3.0)
            s_path = QPainterPath()
            s_path.addRoundedRect(s_rect, radius + pad * 0.5, radius + pad * 0.5)
            p.fillPath(s_path, QColor(58, 40, 24, 6 + i * 3))

        path = QPainterPath()
        path.addRoundedRect(card, radius, radius)

        alpha = int(round(max(0.40, min(0.96, self.settings.glass_opacity)) * 255))
        grad = QLinearGradient(card.topLeft(), card.bottomRight())
        if self.settings.paper_tone == "kraft":
            # Warm aged book page / light kraft stationery
            grad.setColorAt(0.0, QColor(242, 228, 204, min(252, alpha + 12)))
            grad.setColorAt(1.0, QColor(229, 209, 180, alpha))
        else:
            # Warm sunlit cream rice paper / cotton stationery
            grad.setColorAt(0.0, QColor(252, 246, 234, min(252, alpha + 14)))
            grad.setColorAt(1.0, QColor(243, 232, 214, alpha))

        p.fillPath(path, QBrush(grad))

        # Overlay organic fine cotton-paper fiber texture inside card clip
        p.save()
        p.setClipPath(path)
        p.drawTiledPixmap(card.toRect(), self._paper_grain)

        # Gentle sunlit top sheen
        gloss = QLinearGradient(card.topLeft(), QPointF(card.left(), card.top() + 24))
        gloss.setColorAt(0.0, QColor(255, 252, 245, 90))
        gloss.setColorAt(1.0, QColor(255, 252, 245, 0))
        p.fillPath(path, QBrush(gloss))
        p.restore()

        # Letterpress double hairline border (warm kraft outer + warm ivory inner)
        p.setPen(QPen(QColor(148, 118, 86, 120), 1.0))
        p.drawPath(path)
        inner = card.adjusted(1.0, 1.0, -1.0, -1.0)
        inner_path = QPainterPath()
        inner_path.addRoundedRect(inner, radius - 1.0, radius - 1.0)
        p.setPen(QPen(QColor(255, 251, 244, 195), 1.1))
        p.drawPath(inner_path)
        p.end()

    # ---- Draggable capsule with screen edge snap ----
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            target = event.globalPosition().toPoint() - self._drag_offset
            screen = QApplication.screenAt(event.globalPosition().toPoint()) or QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                snap = 16
                if abs(target.x() - avail.left()) < snap:
                    target.setX(avail.left() + 4)
                elif abs((target.x() + self.width()) - avail.right()) < snap:
                    target.setX(avail.right() - self.width() - 4)
                if abs(target.y() - avail.top()) < snap:
                    target.setY(avail.top() + 4)
                elif abs((target.y() + self.height()) - avail.bottom()) < snap:
                    target.setY(avail.bottom() - self.height() - 4)
            self.move(target)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            pos = self.pos()
            self.settings.window_x = pos.x()
            self.settings.window_y = pos.y()
            self.settings.save()

    def _restore_position(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        if self.settings.window_x is not None and self.settings.window_y is not None:
            x = max(avail.left(), min(self.settings.window_x, avail.right() - self.width()))
            y = max(avail.top(), min(self.settings.window_y, avail.bottom() - self.height()))
            self.move(x, y)
        else:
            self.move(avail.right() - self.width() - 24, avail.bottom() - self.height() - 24)

    # ---- System Tray ----
    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(_make_orb_icon("#B85D3B"))
        self.tray.setToolTip("FocusStage · 专注 / 连麦声场伴侣")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray_menu = QMenu()
        self.tray_menu.aboutToShow.connect(self._rebuild_tray_menu)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._toggle_window_visibility()

    def _rebuild_tray_menu(self) -> None:
        self.tray_menu.clear()

        # Live SMTC track display + quick transport controls
        if self.engine is not None:
            ms = self.engine.media_monitor.snapshot()
            if ms.has_track:
                txt = ms.display_text
                if len(txt) > 28:
                    txt = txt[:27] + "…"
                act_song = self.tray_menu.addAction(f"♪ {txt}")
                act_song.setEnabled(False)
                act_pp = self.tray_menu.addAction("暂停播放" if ms.is_playing else "继续播放")
                act_pp.triggered.connect(lambda: self._send_media_cmd("play_pause"))
                act_nx = self.tray_menu.addAction("下一首")
                act_nx.triggered.connect(lambda: self._send_media_cmd("next"))
                self.tray_menu.addSeparator()

        act_show = self.tray_menu.addAction("隐藏悬浮条 (Ctrl+Alt+H)" if self.isVisible() else "显示悬浮条 (Ctrl+Alt+H)")
        act_show.triggered.connect(self._toggle_window_visibility)
        self.tray_menu.addSeparator()

        cur_snap = self.engine.mixer.snapshot() if (self.engine and self.engine.mixer) else {}
        cur_bypass = bool(cur_snap.get("bypass", False))
        cur_key = str(cur_snap.get("preset_key", self.settings.preset_key))

        mode_grp = QActionGroup(self.tray_menu)
        for key, p in PRESETS.items():
            act = self.tray_menu.addAction(f"[{key}] {p.name}")
            act.setCheckable(True)
            act.setChecked((not cur_bypass) and cur_key == key)
            act.triggered.connect(lambda checked=False, k=key: self._on_mode_clicked(k))
            mode_grp.addAction(act)

        act_bp = self.tray_menu.addAction("[B] 直通模式 Bypass")
        act_bp.setCheckable(True)
        act_bp.setChecked(cur_bypass)
        act_bp.triggered.connect(lambda: self._on_mode_clicked("b"))
        self.tray_menu.addSeparator()

        src_menu = self.tray_menu.addMenu("抓取音源（免 VB-Cable）")
        self._populate_source_menu(src_menu)

        m_menu = self.tray_menu.addMenu("分轨引擎")
        m_grp = QActionGroup(m_menu)
        for m_id, _, m_full in MODEL_LABELS:
            a = m_menu.addAction(m_full)
            a.setCheckable(True)
            a.setChecked(self.settings.model_name == m_id)
            a.triggered.connect(lambda checked=False, mid=m_id: self._select_model(mid))
            m_grp.addAction(a)

        out_menu = self.tray_menu.addMenu("输出耳机 / 扬声器")
        out_grp = QActionGroup(out_menu)
        a_auto = out_menu.addAction("自动选择默认耳机")
        a_auto.setCheckable(True)
        a_auto.setChecked(self.settings.output_device_keyword is None)
        a_auto.triggered.connect(lambda: self._select_output(None))
        out_grp.addAction(a_auto)
        for dev in self._get_safe_output_devices():
            a = out_menu.addAction(f"{dev.name} ({dev.default_samplerate} Hz)")
            a.setCheckable(True)
            a.setChecked(self.settings.output_device_keyword == dev.name)
            a.triggered.connect(lambda checked=False, name=dev.name: self._select_output(name))
            out_grp.addAction(a)
        out_menu.addSeparator()
        act_reconn = out_menu.addAction("刷新并重连耳机 / 扬声器")
        act_reconn.triggered.connect(self._reconnect_audio_action)

        flow_menu = self.tray_menu.addMenu("心流节奏")
        pace_grp = QActionGroup(flow_menu)
        act_gentle = flow_menu.addAction("润物细无声（约 90 秒缓沉 · 默认）")
        act_gentle.setCheckable(True)
        act_gentle.setChecked(self.settings.focus_pace != "fast")
        act_gentle.triggered.connect(lambda: self._select_focus_pace("gentle"))
        pace_grp.addAction(act_gentle)

        act_fast = flow_menu.addAction("偏快沉入（约 25 秒到位）")
        act_fast.setCheckable(True)
        act_fast.setChecked(self.settings.focus_pace == "fast")
        act_fast.triggered.connect(lambda: self._select_focus_pace("fast"))
        pace_grp.addAction(act_fast)

        priv_menu = self.tray_menu.addMenu("隐私控制")
        mic_grp = QActionGroup(priv_menu)
        for m_val, m_label in (
            ("call_only", "物理麦：仅语音/会议通话时自动开麦（推荐）"),
            ("off", "物理麦：完全禁用（仅对面说话时消原唱）"),
            ("always", "物理麦：连麦/双开模式始终监听本机麦"),
        ):
            a_m = priv_menu.addAction(m_label)
            a_m.setCheckable(True)
            a_m.setChecked(self.settings.mic_vad_mode == m_val)
            a_m.triggered.connect(lambda checked=False, mv=m_val: self._select_mic_vad_mode(mv))
            mic_grp.addAction(a_m)

        priv_menu.addSeparator()
        act_tab_title = priv_menu.addAction("双开模式识别浏览器工作标签页标题")
        act_tab_title.setCheckable(True)
        act_tab_title.setChecked(self.settings.read_browser_titles)
        act_tab_title.triggered.connect(self._toggle_browser_titles)

        act_pin = self.tray_menu.addAction("悬浮条始终置顶")
        act_pin.setCheckable(True)
        act_pin.setChecked(self.settings.always_on_top)
        act_pin.triggered.connect(self._toggle_pin)

        act_auto = self.tray_menu.addAction("开机自动启动")
        act_auto.setCheckable(True)
        act_auto.setChecked(is_autostart_enabled())
        act_auto.triggered.connect(self._toggle_autostart)

        act_desk = self.tray_menu.addAction("发送到桌面快捷方式")
        act_desk.triggered.connect(self._create_desktop_shortcut_action)

        self.tray_menu.addSeparator()

        act_quit = self.tray_menu.addAction("退出 FocusStage")
        act_quit.triggered.connect(self._quit_app)

    # ---- Popup Chip Menus ----
    def _get_safe_output_devices(self) -> list[AudioDeviceInfo]:
        devs = list_audio_devices(wasapi_only=True)
        return [
            d
            for d in devs
            if d.max_output_channels >= 2 and not d.is_vbcable_output and not d.is_hands_free
        ]

    def _refresh_chip_labels(self, live_target: str = "") -> None:
        if self.settings.capture_mode == "vbcable" or not is_process_loopback_supported():
            self.btn_source_chip.setText("VB-Cable ▾")
        elif self.settings.capture_process_name:
            disp = KNOWN_PLAYER_LABELS.get(
                self.settings.capture_process_name.lower(),
                self.settings.capture_process_name.removesuffix(".exe"),
            )
            self.btn_source_chip.setText(f"直抓: {disp[:8]} ▾")
        else:
            lbl = live_target[:8] if (live_target and live_target != "自动识别") else "自动直抓"
            self.btn_source_chip.setText(f"{lbl} ▾")

        m_short = next((s for mid, s, _ in MODEL_LABELS if mid == self.settings.model_name), self.settings.model_name)
        self.btn_model_chip.setText(f"{m_short} ▾")
        self.btn_latency_chip.setText("极速 ~0.8s ▾" if self.settings.latency == "fast" else "均衡 · 防卡 ▾")
        if self.settings.output_device_keyword:
            short = self.settings.output_device_keyword.replace("(Realtek(R) Audio)", "").replace("耳机", "").strip(" ()")
            self.btn_output_chip.setText(f"{short[:14]} ▾")
        else:
            self.btn_output_chip.setText("自动耳机 ▾")

    def _populate_source_menu(self, menu: QMenu) -> None:
        grp = QActionGroup(menu)
        supported = is_process_loopback_supported()
        if supported:
            a_auto = menu.addAction("自动识别音乐软件（免 VB-Cable · 推荐）")
            a_auto.setCheckable(True)
            a_auto.setChecked(self.settings.capture_mode == "process" and self.settings.capture_process_name is None)
            a_auto.triggered.connect(lambda: self._select_capture_source("process", None))
            grp.addAction(a_auto)

            procs = list_capturable_audio_processes()
            if procs:
                menu.addSeparator()
                for proc in procs[:10]:
                    tag = " · 播放中" if proc.is_active_audio else ""
                    a = menu.addAction(f"直抓：{proc.display_name}{tag}")
                    a.setCheckable(True)
                    a.setChecked(
                        self.settings.capture_mode == "process"
                        and (self.settings.capture_process_name or "").lower() == proc.name
                    )
                    a.triggered.connect(lambda checked=False, nm=proc.name: self._select_capture_source("process", nm))
                    grp.addAction(a)
            menu.addSeparator()

        a_vb = menu.addAction("VB-Cable 虚拟声卡（传统兼容模式）")
        a_vb.setCheckable(True)
        a_vb.setChecked(self.settings.capture_mode == "vbcable" or not supported)
        a_vb.triggered.connect(lambda: self._select_capture_source("vbcable", None))
        grp.addAction(a_vb)

    def _popup_source_menu(self) -> None:
        menu = QMenu(self)
        self._populate_source_menu(menu)
        menu.exec(self.btn_source_chip.mapToGlobal(QPoint(0, self.btn_source_chip.height() + 4)))

    def _select_capture_source(self, mode: str, proc_name: Optional[str]) -> None:
        if mode == self.settings.capture_mode and proc_name == self.settings.capture_process_name:
            return
        self.settings.capture_mode = mode
        self.settings.capture_process_name = proc_name
        self.settings.save()
        self._refresh_chip_labels()
        if self.engine is not None and not self._engine_loading:
            ok = self.engine.hot_swap_audio_streams(
                capture_mode=mode,
                capture_process_name=proc_name,
                update_capture=True,
            )
            self._auto_recover_pending = not ok
            self._sync_ui_from_engine()
        else:
            self._start_or_reload_engine()

    def _popup_model_menu(self) -> None:
        menu = QMenu(self)
        grp = QActionGroup(menu)
        for m_id, _, m_full in MODEL_LABELS:
            a = menu.addAction(m_full)
            a.setCheckable(True)
            a.setChecked(self.settings.model_name == m_id)
            a.triggered.connect(lambda checked=False, mid=m_id: self._select_model(mid))
            grp.addAction(a)
        menu.exec(self.btn_model_chip.mapToGlobal(QPoint(0, self.btn_model_chip.height() + 4)))

    def _popup_latency_menu(self) -> None:
        menu = QMenu(self)
        grp = QActionGroup(menu)
        for key, label in (("balanced", "均衡模式（推荐，省卡防卡，约 1.1 秒）"), ("fast", "极速模式（低延迟，约 0.8 秒）")):
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(self.settings.latency == key)
            a.triggered.connect(lambda checked=False, k=key: self._select_latency(k))
            grp.addAction(a)
        menu.exec(self.btn_latency_chip.mapToGlobal(QPoint(0, self.btn_latency_chip.height() + 4)))

    def _popup_output_menu(self) -> None:
        menu = QMenu(self)
        grp = QActionGroup(menu)
        a_auto = menu.addAction("自动选择默认耳机 / 扬声器")
        a_auto.setCheckable(True)
        a_auto.setChecked(self.settings.output_device_keyword is None)
        a_auto.triggered.connect(lambda: self._select_output(None))
        grp.addAction(a_auto)
        menu.addSeparator()
        for dev in self._get_safe_output_devices():
            a = menu.addAction(f"{dev.name} ({dev.default_samplerate} Hz)")
            a.setCheckable(True)
            a.setChecked(self.settings.output_device_keyword == dev.name)
            a.triggered.connect(lambda checked=False, name=dev.name: self._select_output(name))
            grp.addAction(a)
        menu.addSeparator()
        act_reconn = menu.addAction("刷新并重连耳机 / 扬声器")
        act_reconn.triggered.connect(self._reconnect_audio_action)
        menu.exec(self.btn_output_chip.mapToGlobal(QPoint(0, self.btn_output_chip.height() + 4)))

    # ---- Async Engine Lifecycle ----
    def _start_or_reload_engine(self) -> None:
        if self._engine_loading:
            return
        self._engine_loading = True
        self._status_override = f"正在加载 {self.settings.model_name}..."
        self.compact_hint.setText(self._status_override)
        self.compact_hint.setVisible(True)
        self.adjustSize()

        old = self.engine
        self.engine = None
        self._starter = _EngineStarterThread(self.settings, old_engine=old, parent=self)
        self._starter.status_message.connect(self._on_starter_status)
        self._starter.started_ok.connect(self._on_engine_started)
        self._starter.failed.connect(self._on_engine_failed)
        self._starter.start()

    def _on_starter_status(self, msg: str) -> None:
        self._status_override = msg
        self.compact_hint.setText(msg)

    def _on_engine_started(self, engine: FocusStageEngine) -> None:
        try:
            # Apply privacy & flow preferences BEFORE opening streams/monitors so mic stays closed if disabled
            engine.voice_monitor.set_mic_vad_mode(self.settings.mic_vad_mode)
            engine.focus_monitor.set_read_browser_titles(self.settings.read_browser_titles)
            engine.focus_monitor.set_pace(self.settings.focus_pace)
            # Open WASAPI audio streams on the permanent Qt Main Thread so COM apartment stays alive!
            engine.start_streams(status_cb=self._on_starter_status)
            pkey = self.settings.preset_key if self.settings.preset_key in PRESETS else "2"
            engine.apply_preset(pkey)
            if pkey == "4":
                engine.focus_monitor.set_depth(self.settings.focus_depth_dual_max)
            else:
                engine.focus_monitor.set_depth(self.settings.focus_depth_manual)
        except Exception as exc:
            engine.stop()
            self._on_engine_failed(str(exc))
            return
        self.engine = engine
        self._gpu_label = engine.gpu_label
        self._auto_recover_pending = False
        self._pending_prefer_output = None
        self._pending_retries = 0
        self._endpoint_gone_strikes = 0
        self._known_safe_output_ids = {
            eid
            for eid, ename in get_live_active_output_endpoints()
            if is_safe_playback_endpoint_name(ename)
        }
        self._engine_loading = False
        self._status_override = ""
        self._sync_ui_from_engine()

    def _on_engine_failed(self, err: str) -> None:
        self._engine_loading = False
        self._status_override = f"启动失败：{err.splitlines()[0]}"
        self.compact_hint.setText(self._status_override)
        self.compact_hint.setVisible(True)
        self.vinyl.set_state("#B91C1C", spinning=False, fast_pulse=True)
        self.tray.showMessage("FocusStage 启动失败", err, QSystemTrayIcon.Warning, 5000)

    # ---- Actions ----
    def _on_global_action(self, act: str) -> None:
        if act == "toggle_hide":
            self._toggle_window_visibility()
        else:
            self._on_mode_clicked(act)

    def _on_mode_clicked(self, key: str) -> None:
        if self.engine is None or self.engine.mixer is None:
            if key in PRESETS:
                self.settings.preset_key = key
                self.settings.save()
            return
        if key == "b":
            bypass_on = self.engine.mixer.toggle_bypass()
            self.engine._new_audio_event.set()
            if bypass_on:
                # Privacy: release physical mic immediately while bypassed
                self.engine.voice_monitor.set_enabled(False)
            else:
                cur_key = str(self.engine.mixer.snapshot().get("preset_key", self.settings.preset_key))
                if cur_key in PRESETS:
                    self.engine.voice_monitor.set_enabled(PRESETS[cur_key].voice_duck_enabled)
        elif key in PRESETS:
            self.engine.apply_preset(key)
            # Scheme 2: Focus = immediate 50% default; Dual = auto-sensing up to 80% max
            if key == "2":
                self.engine.focus_monitor.set_depth(self.settings.focus_depth_manual)
            elif key == "4":
                self.engine.focus_monitor.set_depth(self.settings.focus_depth_dual_max)
            self.settings.preset_key = key
            self.settings.save()
        self._sync_ui_from_engine()

    def _toggle_drawer(self) -> None:
        new_vis = not self.drawer.isVisible()
        self.drawer.setVisible(new_vis)
        self.btn_expand.set_kind("chevron_up" if new_vis else "chevron_down")
        self.settings.expanded = new_vis
        self.settings.save()
        self.adjustSize()
        self.update()

    def _toggle_pin(self) -> None:
        self.settings.always_on_top = not self.settings.always_on_top
        self.settings.save()
        self.btn_pin.setChecked(self.settings.always_on_top)
        was_visible = self.isVisible()
        pos = self.pos()
        self._setup_window_flags()
        if was_visible:
            self.move(pos)
            self.show()
            self.raise_()

    def _send_media_cmd(self, cmd: str) -> None:
        if self.engine is not None:
            self.engine.media_monitor.send_command(cmd)

    def _toggle_autostart(self, checked: bool) -> None:
        try:
            enabled = set_autostart(bool(checked))
            self.tray.showMessage(
                "FocusStage 开机自启",
                "已开启开机自动静默启动。" if enabled else "已关闭开机自动启动。",
                QSystemTrayIcon.Information,
                2500,
            )
        except Exception as exc:
            self.tray.showMessage("设置失败", str(exc), QSystemTrayIcon.Warning, 3500)

    def _create_desktop_shortcut_action(self) -> None:
        try:
            lnk = create_desktop_shortcut()
            self.tray.showMessage(
                "桌面快捷方式已创建",
                f"已生成复古黑胶图标快捷方式：{lnk.name}",
                QSystemTrayIcon.Information,
                3000,
            )
        except Exception as exc:
            self.tray.showMessage("创建快捷方式失败", str(exc), QSystemTrayIcon.Warning, 3500)

    def _toggle_paper_tone(self) -> None:
        self.settings.paper_tone = "kraft" if self.settings.paper_tone == "cream" else "cream"
        self.settings.save()
        self.btn_tone.setText("旧书牛皮" if self.settings.paper_tone == "kraft" else "宣纸暖白")
        self.update()

    def _hide_to_tray(self) -> None:
        self.hide()
        if not self._tray_tip_shown:
            self._tray_tip_shown = True
            self.tray.showMessage(
                "FocusStage 已最小化到托盘",
                "左键托盘黑胶图标或按 Ctrl+Alt+H 随时呼出悬浮条。",
                QSystemTrayIcon.Information,
                3000,
            )

    def _toggle_window_visibility(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    def _on_vocals_slider(self, value: int) -> None:
        self.lbl_vocals_val.setText(f"{value}%")
        if self._updating_controls or self.engine is None or self.engine.mixer is None:
            return
        self.engine.mixer.set_stem_gains(vocals=value / 100.0)
        self.engine._new_audio_event.set()

    def _on_accomp_slider(self, value: int) -> None:
        self.lbl_accomp_val.setText(f"{value}%")
        if self._updating_controls or self.engine is None or self.engine.mixer is None:
            return
        g = value / 100.0
        self.engine.mixer.set_stem_gains(drums=g, bass=g, other=g)
        self.engine._new_audio_event.set()

    def _on_focus_depth_slider(self, value: int) -> None:
        self.lbl_focus_val.setText(f"{value}%")
        if self._updating_controls:
            return
        depth = value / 100.0
        if self.settings.preset_key == "4":
            self.settings.focus_depth_dual_max = depth
        else:
            self.settings.focus_depth_manual = depth
        if self.engine is not None:
            self.engine.focus_monitor.set_depth(depth)
        self.settings.save()

    def _on_opacity_slider(self, value: int) -> None:
        self.lbl_opacity_val.setText(f"{value}%")
        self.settings.glass_opacity = value / 100.0
        self.update()
        if not self._updating_controls:
            self.settings.save()

    def _select_model(self, model_id: str) -> None:
        if model_id == self.settings.model_name:
            return
        self.settings.model_name = model_id
        self.settings.save()
        self._refresh_chip_labels()
        self._start_or_reload_engine()

    def _select_latency(self, lat: str) -> None:
        if lat == self.settings.latency:
            return
        self.settings.latency = lat
        self.settings.save()
        self._refresh_chip_labels()
        self._start_or_reload_engine()

    def _select_output(self, dev_name: Optional[str]) -> None:
        if dev_name == self.settings.output_device_keyword:
            return
        self.settings.output_device_keyword = dev_name
        self.settings.save()
        self._refresh_chip_labels()
        if self.engine is not None and not self._engine_loading:
            ok = self.engine.hot_swap_audio_streams(output_device_spec=dev_name, update_spec=True)
            self._auto_recover_pending = not ok
            self._sync_ui_from_engine()
        else:
            self._start_or_reload_engine()

    def _reconnect_audio_action(self) -> None:
        if self.engine is not None and not self._engine_loading:
            ok = self.engine.hot_swap_audio_streams(
                output_device_spec=self.settings.output_device_keyword,
                update_spec=True,
            )
            self._auto_recover_pending = not ok
            self._sync_ui_from_engine()

    def _select_mic_vad_mode(self, mode: str) -> None:
        self.settings.mic_vad_mode = mode if mode in ("call_only", "off", "always") else "call_only"
        self.settings.save()
        if self.engine is not None:
            self.engine.voice_monitor.set_mic_vad_mode(self.settings.mic_vad_mode)

    def _toggle_browser_titles(self, checked: bool) -> None:
        self.settings.read_browser_titles = bool(checked)
        self.settings.save()
        if self.engine is not None:
            self.engine.focus_monitor.set_read_browser_titles(self.settings.read_browser_titles)

    def _select_focus_pace(self, pace: str) -> None:
        self.settings.focus_pace = "fast" if pace == "fast" else "gentle"
        self.settings.save()
        if self.engine is not None:
            self.engine.focus_monitor.set_pace(self.settings.focus_pace)

    def _check_audio_device_health(self) -> None:
        """Auto-recover from Bluetooth disconnect/reconnect, headphone swap, or default switch (<0.3s, no GPU reload)."""
        if self._engine_loading or self.engine is None:
            return
        now = time.perf_counter()
        if now - self._last_dev_check < 1.8:
            return
        self._last_dev_check = now

        active_id = self.engine.active_output_id
        live_endpoints = get_live_active_output_endpoints()
        safe_endpoints = [(eid, ename) for eid, ename in live_endpoints if is_safe_playback_endpoint_name(ename)]
        safe_id_set = {eid for eid, _ in safe_endpoints}
        newly_added = [
            (eid, ename)
            for eid, ename in safe_endpoints
            if self._known_safe_output_ids and eid not in self._known_safe_output_ids and eid != active_id
        ]

        stalled = self.engine.is_output_stalled(timeout_sec=2.0)
        raw_gone = bool(active_id) and bool(live_endpoints) and (active_id not in safe_id_set)
        if raw_gone:
            self._endpoint_gone_strikes += 1
        else:
            self._endpoint_gone_strikes = 0
        # Debounce single transient COM hiccups while the audio stream is still healthy & running
        endpoint_gone = raw_gone and (stalled or self._endpoint_gone_strikes >= 2)

        if safe_endpoints:
            # Keep active_id in known set during a single transient miss so recovery never triggers a bogus swap
            if raw_gone and not endpoint_gone:
                self._known_safe_output_ids = safe_id_set | {active_id}
            else:
                self._known_safe_output_ids = safe_id_set

        # 1) Output WASAPI stream died/stalled or current headphone confirmed gone from Core Audio
        if self._auto_recover_pending or endpoint_gone or stalled:
            reason = (
                "recover_pending"
                if self._auto_recover_pending
                else ("stalled" if stalled else "endpoint_gone")
            )
            hint = None
            if self.settings.output_device_keyword is None:
                if newly_added:
                    hint = next(
                        (ename for _, ename in newly_added if _is_bluetooth_hint(ename)),
                        newly_added[-1][1],
                    )
                elif self._pending_prefer_output:
                    hint = self._pending_prefer_output
            print(
                f"[{time.strftime('%H:%M:%S')}] [AudioHealth] hot_swap reason={reason} hint={hint}",
                file=sys.stderr,
                flush=True,
            )
            self._endpoint_gone_strikes = 0
            ok = self.engine.hot_swap_audio_streams(prefer_recent_output=hint)
            self._auto_recover_pending = not ok
            self._pending_prefer_output = None if ok else hint
            return

        # 2) In '自动耳机' mode, switch immediately when a NEW headphone/playback device connects
        #    (even if Windows default output stays pinned on speakers!)
        if self.settings.output_device_keyword is None:
            if newly_added:
                preferred_pair = next(
                    ((eid, ename) for eid, ename in newly_added if _is_bluetooth_hint(ename)),
                    newly_added[-1],
                )
                target_id, preferred_new = preferred_pair
                print(
                    f"[{time.strftime('%H:%M:%S')}] [AudioHealth] hot_swap reason=newly_added target={preferred_new}",
                    file=sys.stderr,
                    flush=True,
                )
                ok = self.engine.hot_swap_audio_streams(prefer_recent_output=preferred_new)
                landed = ok and (
                    self.engine.active_output_id == target_id
                    or preferred_new.lower() in self.engine.active_output_name.lower()
                )
                if landed:
                    self._auto_recover_pending = False
                    self._pending_prefer_output = None
                    self._pending_retries = 0
                else:
                    self._pending_retries += 1
                    if self._pending_retries <= 3:
                        # Bluetooth A2DP can take ~1-3s to appear in PortAudio after Core Audio PnP
                        self._known_safe_output_ids.discard(target_id)
                        self._pending_prefer_output = preferred_new
                    else:
                        self._pending_retries = 0
                        self._pending_prefer_output = None
                    self._auto_recover_pending = not ok
                return

            # Also follow manual Windows default playback changes (e.g. taskbar volume device switcher)
            live_id, live_name = get_live_default_output_endpoint()
            if is_safe_playback_endpoint_name(live_name) and live_id and active_id and live_id != active_id:
                print(
                    f"[{time.strftime('%H:%M:%S')}] [AudioHealth] hot_swap reason=default_changed to={live_name}",
                    file=sys.stderr,
                    flush=True,
                )
                ok = self.engine.hot_swap_audio_streams()
                self._auto_recover_pending = not ok

    def _sync_ui_from_engine(self) -> None:
        if self.engine is None or self.engine.mixer is None:
            return
        m = self.engine.mixer.snapshot()
        bypass = bool(m["bypass"])
        pkey = str(m["preset_key"])

        for k, btn in self.mode_buttons.items():
            btn.setChecked(bypass if k == "b" else ((not bypass) and pkey == k))

        self._updating_controls = True
        try:
            self.sld_vocals.setValue(int(round(m["vocals"] * 100)))
            self.sld_accomp.setValue(int(round(m["other"] * 100)))
            if pkey == "4":
                self.lbl_focus_title.setText("推远上限")
                self.sld_focus.setValue(int(round(self.settings.focus_depth_dual_max * 100)))
            else:
                self.lbl_focus_title.setText("推远深度")
                self.sld_focus.setValue(int(round(self.settings.focus_depth_manual * 100)))
        finally:
            self._updating_controls = False

    # ---- Live 15 FPS Telemetry & Spinning Mini Vinyl ----
    def _on_ui_tick(self) -> None:
        self.vinyl.step_animation()

        if self._engine_loading or self.engine is None or self.engine.mixer is None:
            self.vinyl.set_state("#B85D3B", spinning=True, fast_pulse=True)
            return

        self._check_audio_device_health()
        t = self.engine.get_telemetry()
        m = self.engine.mixer.snapshot()
        f = self.engine.focus_monitor.snapshot()
        v = self.engine.voice_monitor.snapshot()
        ms = self.engine.media_monitor.snapshot()
        pkey = str(m["preset_key"])
        idle_mode = self.engine.mixer.idle_kind()
        spinning = ms.is_playing or (not t.gpu_sleeping)

        track_short = ms.display_text
        if len(track_short) > 30:
            track_short = track_short[:29] + "…"

        if self._auto_recover_pending:
            color_hex, fast, hint = "#A67C2E", True, "耳机已断开 · 重连后自动恢复..."
        elif t.last_error:
            color_hex, fast, hint = "#B91C1C", True, f"异常：{t.last_error}"
        elif m["bypass"]:
            color_hex, fast, hint = "#A67C2E", False, (f"♪ {track_short} · 直通" if track_short else "直通模式 · 零 AI 延迟")
        elif idle_mode == "original":
            color_hex, fast, hint = "#4D7C5B", False, (f"♪ {track_short}" if track_short else "原声模式 · 0% GPU")
        elif v.ducking_active:
            who = "你开口" if v.mic_speaking else (v.remote_app_name or "保持中")
            color_hex, fast, hint = "#C96A2B", True, f"正在 20ms 压低原唱（{who}）"
        elif t.gpu_sleeping:
            color_hex, fast, hint = "#9A8B7A", False, (f"♪ {track_short} · 已暂停" if track_short else "静音节能休眠 · 等待音乐播放")
        elif pkey == "4":
            color_hex, fast = "#8B4553", False
            tag = f"{f.context_label} · 退远 {int(round(f.effective_amount * 100))}%" if f.effective_amount >= 0.06 else "双开待命"
            hint = f"♪ {track_short} · {tag}" if track_short else f"双开 · {tag} / 说话 20ms 消原唱"
        elif f.enabled and f.effective_amount >= 0.12:
            color_hex, fast = "#B85D3B", False
            hint = (
                f"♪ {track_short} · 退远 {int(f.effective_amount * 100)}%"
                if track_short
                else f"专注模式 · 主唱退远 {int(f.effective_amount * 100)}%"
            )
        elif m["midnight"] > 0.1:
            color_hex, fast = "#6B5B7B", False
            hint = f"♪ {track_short} · 深夜护耳" if track_short else "深夜护耳 · 高频柔化运行中"
        else:
            color_hex, fast = MODE_ACCENT.get(pkey, "#4D7C5B"), False
            hint = f"♪ {track_short}" if track_short else ""

        self.vinyl.set_state(color_hex, spinning=spinning, fast_pulse=fast)
        if color_hex != self._last_tray_color:
            self._last_tray_color = color_hex
            self.tray.setIcon(_make_orb_icon(color_hex))

        if v.vbcable_default_mic_warn and not self.drawer.isVisible():
            hint = "提示：请把系统默认麦克风改回 Realtek 麦克风阵列"
        want_hint = bool(hint) and (not self.drawer.isVisible() or self._engine_loading)
        if want_hint != self.compact_hint.isVisible():
            self.compact_hint.setVisible(want_hint)
            self.adjustSize()
        if want_hint:
            self.compact_hint.setText(hint)

        if self.drawer.isVisible():
            resized = False
            if self.lbl_mic_warn.isVisible() != v.vbcable_default_mic_warn:
                self.lbl_mic_warn.setVisible(v.vbcable_default_mic_warn)
                resized = True
            has_echo = bool(t.echo_warning)
            if self.lbl_echo_warn.isVisible() != has_echo:
                self.lbl_echo_warn.setVisible(has_echo)
                resized = True
            if has_echo:
                self.lbl_echo_warn.setText(t.echo_warning)
            if resized:
                self.adjustSize()

            if t.capture_mode == "process" and self.settings.capture_process_name is None:
                self._refresh_chip_labels(live_target=t.capture_target)

            # Update Now-Playing bar & play/pause icon
            if ms.has_track:
                np_txt = ms.display_text
                if len(np_txt) > 32:
                    np_txt = np_txt[:31] + "…"
                self.lbl_now_playing.setText(f"♪ {np_txt}")
                self.btn_play_pause.set_kind("pause" if ms.is_playing else "play")
            else:
                self.lbl_now_playing.setText("♪ 等待音乐播放...")
                self.btn_play_pause.set_kind("play")

            if self._auto_recover_pending:
                self.lbl_live_status.setText("耳机已断开 · 等待重连自动恢复")
            elif m["bypass"]:
                if t.vram_offloaded:
                    self.lbl_live_status.setText("直通模式 · 0% GPU 算力（模型已暂存内存，显存已释放）")
                else:
                    self.lbl_live_status.setText("直通模式 · 0% GPU 算力（3 秒后自动释放显存）")
            elif v.ducking_active:
                src = "你在说话" if v.mic_speaking else (v.remote_app_name or "语音防抖")
                self.lbl_live_status.setText(f"20ms 消原唱触发中 · {src}")
            elif pkey == "4":
                if f.effective_amount >= 0.06:
                    self.lbl_live_status.setText(
                        f"{f.context_label} · 退远 {int(round(f.effective_amount * 100))}% / 上限 {int(round(f.depth * 100))}%"
                    )
                elif t.coaxial_sleeping:
                    if t.vram_offloaded:
                        self.lbl_live_status.setText("双开休眠 · 0% GPU（显存已释放，干活/说话无感唤醒）")
                    else:
                        self.lbl_live_status.setText("双开休眠 · 0% GPU（同轴待命，干活/说话零跳秒唤醒）")
                else:
                    self.lbl_live_status.setText("双开待命 · 按工作强度润物细无声调节，开口 20ms 消原唱")
            elif f.enabled:
                self.lbl_live_status.setText(f"专注常驻 · 主唱已退远 {int(f.effective_amount * 100)}%")
            elif v.enabled:
                if v.mic_open:
                    call_tag = f"通话中({v.call_app_name.removesuffix('.exe')}) · " if v.call_active else ""
                    mic_info = f"{call_tag}麦克风 {v.mic_db:.0f} dB"
                elif v.mic_vad_mode == "call_only":
                    mic_info = "物理麦已关（通话时自动开，零误触）"
                else:
                    mic_info = "仅语音软件电平监听（已禁用物理麦）"
                self.lbl_live_status.setText(f"连麦待命 · {mic_info}")
            elif m["midnight"] > 0.1:
                self.lbl_live_status.setText("深夜护耳已开启 · 柔化高频与重鼓")
            elif idle_mode == "original":
                if t.vram_offloaded:
                    self.lbl_live_status.setText("原声均衡 · 0% GPU 算力（模型已暂存内存，显存已释放）")
                else:
                    self.lbl_live_status.setText("原声均衡 · 0% GPU 算力（热待命中，切分轨无缝唤醒）")
            else:
                self.lbl_live_status.setText(f"{m['preset']} · 实时分轨运行中")

            self.bar_focus.setValue(int(round(f.effective_amount * 100)) if f.enabled else 0)
            if m["bypass"]:
                self.lbl_perf.setText("直通 · 显存已释" if t.vram_offloaded else "直通 · 0% GPU")
            elif idle_mode == "original":
                self.lbl_perf.setText("原声 · 显存已释" if t.vram_offloaded else "原声 · 0% GPU")
            elif t.coaxial_sleeping:
                self.lbl_perf.setText("休眠 · 显存已释" if t.vram_offloaded else "休眠 · 0% GPU")
            elif t.gpu_sleeping:
                self.lbl_perf.setText("静音 · 0% GPU")
            else:
                self.lbl_perf.setText(f"{self._gpu_label} · {t.infer_ms_avg:.0f}ms")

    def closeEvent(self, event) -> None:
        event.ignore()
        self._hide_to_tray()

    def _quit_app(self) -> None:
        self._ui_timer.stop()
        self._hotkeys.stop()
        self.tray.hide()
        if self.engine is not None:
            self.engine.stop()
            self.engine = None
        QApplication.quit()


def _acquire_single_instance_mutex() -> Optional[int]:
    if sys.platform != "win32":
        return 1
    kernel32 = ctypes.windll.kernel32
    ERROR_ALREADY_EXISTS = 183
    handle = kernel32.CreateMutexW(None, False, "Global\\FocusStageDesktopCompanionMutex")
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return None
    return int(handle)


def _redirect_pythonw_stdio() -> None:
    """In pythonw.exe (no console), stdout/stderr are None; redirect safely to focus_stage.log."""
    from pathlib import Path

    log_path = Path(__file__).resolve().parents[2] / "focus_stage.log"
    try:
        # Keep log small (< 200KB)
        if log_path.exists() and log_path.stat().st_size > 200 * 1024:
            log_path.unlink(missing_ok=True)
        log_f = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_f
        if sys.stderr is None:
            sys.stderr = log_f
    except Exception:
        pass


def launch_gui() -> int:
    _redirect_pythonw_stdio()
    mutex = _acquire_single_instance_mutex()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("FocusStage")
    try:
        icon_file = ICON_PATH if ICON_PATH.exists() else ensure_vintage_icon()
        app.setWindowIcon(QIcon(str(icon_file)))
    except Exception:
        pass

    if mutex is None:
        QMessageBox.information(
            None,
            "FocusStage 已在运行",
            "FocusStage 已经在右下角系统托盘运行中！\n左键托盘黑胶图标，或按 Ctrl+Alt+H 即可呼出悬浮条。",
        )
        return 0

    win = FocusStagePillWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(launch_gui())
