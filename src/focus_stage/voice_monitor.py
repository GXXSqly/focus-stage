"""Privacy-first dual-trigger 20ms Voice-Only Ducking monitor:
1. Lazy Built-in Mic VAD: ONLY opens the built-in microphone when Voice/Dual mode is active
   (and immediately closes & releases the mic when switching back to Original/Focus/Midnight!).
   Never records audio to disk, never runs speech recognition, and never opens Bluetooth HFP mics.
2. Windows WASAPI per-app audio peak meter via pycaw (Tencent Meeting / QQ / WeChat / Discord / Zoom / Teams):
   ONLY reads the scalar 0.0-1.0 volume peak meter — never captures or reads call audio.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import sys
import threading
import time
from typing import Optional

import numpy as np
from scipy.signal import butter, lfilter
import sounddevice as sd

from focus_stage.audio_devices import AudioDeviceInfo, list_audio_devices


# Voice / meeting apps whose audio output immediately ducks song vocals (lowercase)
DEFAULT_VOICE_APPS: frozenset[str] = frozenset(
    {
        "wemeetapp.exe",
        "wemeet.exe",
        "qq.exe",
        "qqex.exe",
        "weixin.exe",
        "wechat.exe",
        "wechatappex.exe",
        "discord.exe",
        "kook.exe",
        "kaiheila.exe",
        "zoom.exe",
        "teams.exe",
        "ms-teams.exe",
        "feishu.exe",
        "dingtalk.exe",
    }
)


@dataclass(frozen=True)
class VoiceMonitorSnapshot:
    enabled: bool
    mic_vad_enabled: bool
    mic_open: bool
    mic_device_name: str
    mic_db: float
    mic_noise_floor_db: float
    mic_speaking: bool
    remote_speaking: bool
    remote_app_name: str
    remote_peak: float
    ducking_active: bool
    vocal_duck_gain: float          # 1.0 = normal, ~0.05 = vocals ducked while accompaniment stays full
    vbcable_default_mic_warn: bool  # True if Windows default mic is accidentally CABLE Output
    last_error: str = ""


def find_safe_builtin_mic(prefer_keyword: Optional[str] = None) -> Optional[AudioDeviceInfo]:
    """Find built-in/wired microphone while STRICTLY avoiding VB-Cable and Bluetooth mics.

    Avoiding Bluetooth mics is critical on Windows so wireless headphones stay in
    high-quality A2DP stereo instead of dropping into 16kHz Hands-Free mono mode.
    """
    devs = list_audio_devices(wasapi_only=False)
    mics = [
        d
        for d in devs
        if d.max_input_channels >= 1
        and not d.is_vbcable_input
        and "cable" not in d.name.lower()
        and not d.is_hands_free
        and not d.is_bluetooth_hint
        and "mapper" not in d.name.lower()
        and "主声音捕获" not in d.name
    ]
    if not mics:
        return None

    if prefer_keyword:
        kw = prefer_keyword.lower()
        matched = [d for d in mics if kw in d.name.lower()]
        if matched:
            matched.sort(key=lambda d: (0 if d.is_wasapi else 1))
            return matched[0]

    # Prefer WASAPI built-in Microphone Array
    mics.sort(
        key=lambda d: (
            0 if d.is_wasapi else 1,
            0 if ("realtek" in d.name.lower() or "麦克风阵列" in d.name or "array" in d.name.lower()) else 1,
        )
    )
    return mics[0]


def is_windows_default_mic_vbcable() -> bool:
    """Detect the common VB-Cable trap where Windows makes CABLE Output the default system mic."""
    try:
        default_in = sd.default.device[0]
        if default_in is not None and default_in >= 0:
            dev = sd.query_devices(default_in)
            return "cable output" in str(dev["name"]).lower()
    except Exception:
        pass
    return False


class VoiceActivityMonitor:
    """Monitors local mic speech (lazy open!) AND remote voice app peak meters with 20ms vocal ducking."""

    def __init__(
        self,
        voice_apps: frozenset[str] = DEFAULT_VOICE_APPS,
        mic_keyword: Optional[str] = None,
        mic_vad_enabled: bool = True,
        duck_vocal_level: float = 0.05,
        hold_sec: float = 0.75,
        mic_margin_db: float = 10.5,
        mic_abs_floor_db: float = -44.0,
        remote_peak_thresh: float = 0.012,
    ) -> None:
        self._voice_apps = set(voice_apps)
        self._mic_keyword = mic_keyword
        self._mic_vad_enabled = bool(mic_vad_enabled)
        self._duck_vocal_level = float(np.clip(duck_vocal_level, 0.0, 0.5))
        self._hold_sec = float(hold_sec)
        self._mic_margin_db = float(mic_margin_db)
        self._mic_abs_floor_db = float(mic_abs_floor_db)
        self._remote_peak_thresh = float(remote_peak_thresh)

        self._lock = threading.Lock()
        self._mic_op_lock = threading.Lock()
        self._running = False
        self._enabled = False
        self._mic_dev: Optional[AudioDeviceInfo] = None
        self._mic_stream: Optional[sd.InputStream] = None
        self._session_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

        # Voice-band filter (250 Hz - 3400 Hz) state for mic VAD
        self._bp_b: Optional[np.ndarray] = None
        self._bp_a: Optional[np.ndarray] = None
        self._bp_z: Optional[np.ndarray] = None

        self._noise_floor_db = -55.0
        self._mic_db = -80.0
        self._mic_speaking = False
        self._remote_speaking = False
        self._remote_app = ""
        self._remote_peak = 0.0
        self._last_voice_time = 0.0
        self._vbcable_default_warn = False
        self._last_error = ""

    def set_enabled(self, enabled: bool) -> None:
        want = bool(enabled)
        with self._lock:
            self._enabled = want
            if not want:
                self._last_voice_time = 0.0
                self._mic_speaking = False
            running = self._running
            use_mic = self._mic_vad_enabled

        if running:
            if want and use_mic:
                self._open_mic_stream()
            else:
                self._close_mic_stream()

    def set_mic_vad_enabled(self, enabled: bool) -> None:
        want_mic = bool(enabled)
        with self._lock:
            self._mic_vad_enabled = want_mic
            if not want_mic:
                self._mic_speaking = False
            running = self._running
            active_mode = self._enabled

        if running:
            if active_mode and want_mic:
                self._open_mic_stream()
            else:
                self._close_mic_stream()

    def is_enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def is_mic_open(self) -> bool:
        with self._mic_op_lock:
            return self._mic_stream is not None

    def get_vocal_duck_gain(self) -> float:
        """Return immediate target vocal gain multiplier: ~0.05 when speaking, 1.0 when silent."""
        now = time.perf_counter()
        with self._lock:
            if not self._enabled:
                return 1.0
            active = self._mic_speaking or self._remote_speaking or ((now - self._last_voice_time) < self._hold_sec)
            return self._duck_vocal_level if active else 1.0

    def snapshot(self) -> VoiceMonitorSnapshot:
        now = time.perf_counter()
        mic_open = self.is_mic_open()
        with self._lock:
            active = self._enabled and (
                self._mic_speaking
                or self._remote_speaking
                or ((now - self._last_voice_time) < self._hold_sec)
            )
            return VoiceMonitorSnapshot(
                enabled=self._enabled,
                mic_vad_enabled=self._mic_vad_enabled,
                mic_open=mic_open,
                mic_device_name=self._mic_dev.name if self._mic_dev else "未启用（按需开启）",
                mic_db=self._mic_db,
                mic_noise_floor_db=self._noise_floor_db,
                mic_speaking=self._mic_speaking,
                remote_speaking=self._remote_speaking,
                remote_app_name=self._remote_app,
                remote_peak=self._remote_peak,
                ducking_active=active,
                vocal_duck_gain=self._duck_vocal_level if active else 1.0,
                vbcable_default_mic_warn=self._vbcable_default_warn,
                last_error=self._last_error,
            )

    def _open_mic_stream(self) -> None:
        with self._mic_op_lock:
            if self._mic_stream is not None:
                return
            self._mic_dev = find_safe_builtin_mic(self._mic_keyword)
            if self._mic_dev is None:
                return
            sr = self._mic_dev.default_samplerate
            nyq = 0.5 * sr
            lo = min(250.0 / nyq, 0.45)
            hi = min(3400.0 / nyq, 0.90)
            b, a = butter(2, [lo, hi], btype="bandpass")
            self._bp_b = b.astype(np.float32)
            self._bp_a = a.astype(np.float32)
            self._bp_z = np.zeros(max(len(a), len(b)) - 1, dtype=np.float32)
            try:
                block = max(160, int(round(0.015 * sr)))
                stream = sd.InputStream(
                    device=self._mic_dev.index,
                    samplerate=sr,
                    channels=1,
                    dtype="float32",
                    blocksize=block,
                    latency="low",
                    callback=self._mic_callback,
                )
                stream.start()
                self._mic_stream = stream
                with self._lock:
                    self._last_error = ""
            except Exception as exc:
                with self._lock:
                    self._last_error = f"麦克风监听打开失败: {exc}"
                self._mic_stream = None

    def _close_mic_stream(self) -> None:
        with self._mic_op_lock:
            if self._mic_stream is not None:
                try:
                    self._mic_stream.stop()
                    self._mic_stream.close()
                except Exception:
                    pass
                self._mic_stream = None
        with self._lock:
            self._mic_speaking = False
            self._mic_db = -80.0

    def pause_mic_for_portaudio_refresh(self) -> None:
        """Temporarily close mic stream before PortAudio re-initialization."""
        self._close_mic_stream()

    def resume_mic_after_portaudio_refresh(self) -> None:
        """Re-open mic stream after PortAudio refresh ONLY if voice mode + mic VAD are enabled."""
        with self._lock:
            should_open = self._running and self._enabled and self._mic_vad_enabled
        if should_open:
            self._open_mic_stream()

    def start(self) -> None:
        self._stop_event.clear()
        self._vbcable_default_warn = is_windows_default_mic_vbcable()
        with self._lock:
            self._running = True
            should_open_mic = self._enabled and self._mic_vad_enabled

        # Privacy guarantee: ONLY open mic if already in Voice/Dual mode!
        if should_open_mic:
            self._open_mic_stream()
        else:
            # Record detected safe mic name without opening hardware stream
            self._mic_dev = find_safe_builtin_mic(self._mic_keyword)

        # Start Windows WASAPI per-process session peak meter thread (zero audio capture!)
        if sys.platform == "win32" and (self._session_thread is None or not self._session_thread.is_alive()):
            self._session_thread = threading.Thread(
                target=self._session_meter_loop, name="FocusStage-VoiceSessions", daemon=True
            )
            self._session_thread.start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
        self._stop_event.set()
        self._close_mic_stream()
        if self._session_thread is not None and self._session_thread.is_alive():
            self._session_thread.join(timeout=1.5)
        self._session_thread = None

    def _mic_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        # Privacy: compute scalar energy only and discard PCM samples immediately
        mono = indata[:, 0].astype(np.float32, copy=False)
        assert self._bp_b is not None and self._bp_a is not None and self._bp_z is not None
        filtered, self._bp_z = lfilter(self._bp_b, self._bp_a, mono, zi=self._bp_z)
        rms = float(np.sqrt(np.mean(filtered * filtered) + 1e-12))
        db = 20.0 * math.log10(max(rms, 1e-6))

        now = time.perf_counter()
        with self._lock:
            self._mic_db = db
            thresh = max(self._mic_abs_floor_db, self._noise_floor_db + self._mic_margin_db)
            speaking = db > thresh
            self._mic_speaking = speaking
            if speaking:
                if self._enabled:
                    self._last_voice_time = now
                self._noise_floor_db = 0.999 * self._noise_floor_db + 0.001 * min(db, -32.0)
            else:
                self._noise_floor_db = 0.97 * self._noise_floor_db + 0.03 * max(-70.0, min(db, -38.0))

    def _session_meter_loop(self) -> None:
        """Poll Windows Core Audio session peak meters for meeting/voice apps."""
        try:
            import comtypes
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

            comtypes.CoInitialize()
        except Exception as exc:
            with self._lock:
                self._last_error = f"语音软件电平接口初始化失败: {exc}"
            return

        cached_meters: list[tuple[str, object]] = []
        last_enum = 0.0
        last_warn_check = 0.0

        try:
            while not self._stop_event.is_set():
                now = time.perf_counter()

                if now - last_enum >= 1.2:
                    new_meters: list[tuple[str, object]] = []
                    try:
                        for sess in AudioUtilities.GetAllSessions():
                            if sess.Process is None:
                                continue
                            try:
                                pname = sess.Process.name().lower()
                            except Exception:
                                continue
                            if pname in self._voice_apps:
                                try:
                                    meter = sess._ctl.QueryInterface(IAudioMeterInformation)
                                    new_meters.append((pname, meter))
                                except Exception:
                                    pass
                    except Exception:
                        pass
                    cached_meters = new_meters
                    last_enum = now

                if now - last_warn_check >= 3.0:
                    warn = is_windows_default_mic_vbcable()
                    with self._lock:
                        self._vbcable_default_warn = warn
                    last_warn_check = now

                best_peak = 0.0
                best_app = ""
                for pname, meter in cached_meters:
                    try:
                        pk = float(meter.GetPeakValue())
                        if pk > best_peak:
                            best_peak = pk
                            best_app = pname
                    except Exception:
                        pass

                remote_active = best_peak >= self._remote_peak_thresh
                with self._lock:
                    self._remote_peak = best_peak
                    self._remote_app = best_app if remote_active else ""
                    self._remote_speaking = remote_active
                    if remote_active and self._enabled:
                        self._last_voice_time = now

                time.sleep(0.033)
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
