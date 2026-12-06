"""End-to-end streaming audio engine (WASAPI + CUDA GPU + Bluetooth Auto-Recovery + Privacy-First Monitors)."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
import sys
import threading
import time
from typing import Optional

import numpy as np
import sounddevice as sd
import soundfile as sf
import soxr
import torch

from focus_stage.audio_devices import (
    AudioDeviceInfo,
    find_preferred_playback_device,
    find_vbcable_capture_device,
    get_live_active_output_endpoints,
    get_live_default_output_endpoint,
    refresh_audio_devices,
    resolve_device_by_spec,
)
from focus_stage.focus_monitor import FocusMonitor
from focus_stage.media_monitor import MediaMonitor, MediaSnapshot
from focus_stage.mixer import MixPreset, RealtimeStemMixer
from focus_stage.process_loopback import (
    ProcessLoopbackStream,
    check_echo_risk,
    is_process_loopback_supported,
)
from focus_stage.ring_buffer import MultiStemRingBuffer, StereoRingBuffer
from focus_stage.separator import StreamingConfig, StreamingDemucsSeparator
from focus_stage.voice_monitor import VoiceActivityMonitor


def _resample_stems_cubic(
    stems: np.ndarray,
    out_len: int,
    prev_tail: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Artifact-free Catmull-Rom cubic ASRC for (N, S, C) -> (out_len, S, C) micro clock-drift compensation."""
    n = stems.shape[0]
    if out_len == n or n < 4 or out_len < 4:
        return stems
    left = prev_tail[-1:] if (prev_tail is not None and prev_tail.shape[0] >= 1) else stems[:1]
    padded = np.concatenate([left, stems, stems[-1:], stems[-1:]], axis=0)
    pos = np.arange(out_len, dtype=np.float64) * (n / out_len) + 1.0
    i1 = np.floor(pos).astype(np.int64)
    t = (pos - i1).astype(np.float32)[:, None, None]
    p0 = padded[i1 - 1]
    p1 = padded[i1]
    p2 = padded[i1 + 1]
    p3 = padded[i1 + 2]
    t2 = t * t
    t3 = t2 * t
    out = 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )
    return out.astype(np.float32, copy=False)


def detect_gpu_short_name() -> str:
    """Return a concise local GPU label (e.g. 'RTX 5060', 'RTX 4070', or 'CUDA GPU')."""
    try:
        if torch.cuda.is_available():
            raw = torch.cuda.get_device_name(0)
            m = re.search(r"(RTX|GTX|Tesla|Quadro|A\d{3,4}|L\d{1,2})\s*\d{3,4}(?:\s*Ti|\s*Super)?", raw, re.I)
            if m:
                return m.group(0).strip()
            return raw.replace("NVIDIA", "").replace("GeForce", "").replace("Laptop GPU", "").strip()[:14] or "GPU"
    except Exception:
        pass
    return "GPU"


@dataclass
class EngineTelemetry:
    running: bool = False
    mode: str = "live"
    capture_mode: str = "process"
    capture_target: str = ""
    echo_warning: str = ""
    model_name: str = "roformer"
    input_device: str = ""
    output_device: str = ""
    input_sr: int = 48000
    model_sr: int = 44100
    output_sr: int = 44100
    infer_ms_last: float = 0.0
    infer_ms_avg: float = 0.0
    infer_ms_max: float = 0.0
    rtf: float = 0.0
    algo_latency_ms: float = 0.0
    out_buffer_ms: float = 0.0
    input_rms_db: float = -100.0
    gpu_sleeping: bool = False
    coaxial_sleeping: bool = False
    vram_offloaded: bool = False
    frames_processed: int = 0
    in_overruns: int = 0
    out_underruns: int = 0
    out_overruns: int = 0
    stream_status_flags: int = 0
    track_flushes: int = 0
    last_error: str = ""


class FocusStageEngine:
    """Real-time dual-stream audio + GPU separation + Focus/Voice monitor orchestrator."""

    def __init__(
        self,
        streaming_config: StreamingConfig | None = None,
        input_device_spec: str | int | None = None,
        output_device_spec: str | int | None = None,
        mic_keyword: str | None = None,
        capture_mode: str = "process",
        capture_process_name: str | None = None,
        input_file: str | None = None,
        loop_file: bool = True,
        block_size: int = 960,
        silence_sleep_db: float = -65.0,
        silence_sleep_sec: float = 2.5,
        bypass_vram_offload_sec: float = 3.0,
        original_vram_offload_sec: float = 25.0,
        dual_sleep_grace_sec: float = 8.0,
        enable_monitors: bool = True,
    ) -> None:
        self.streaming_config = streaming_config or StreamingConfig()
        self.input_device_spec = input_device_spec
        self.output_device_spec = output_device_spec
        self.mic_keyword = mic_keyword
        self.capture_mode = capture_mode if capture_mode in ("process", "vbcable") else "process"
        self.capture_process_name = capture_process_name
        self.input_file = input_file
        self.loop_file = loop_file
        self.block_size = int(block_size)
        self.silence_sleep_db = float(silence_sleep_db)
        self.silence_sleep_sec = float(silence_sleep_sec)
        self.bypass_vram_offload_sec = float(bypass_vram_offload_sec)
        self.original_vram_offload_sec = float(original_vram_offload_sec)
        self.dual_sleep_grace_sec = float(dual_sleep_grace_sec)
        self.enable_monitors = bool(enable_monitors)

        self.separator: Optional[StreamingDemucsSeparator] = None
        self.mixer: Optional[RealtimeStemMixer] = None
        self.focus_monitor = FocusMonitor()
        self.voice_monitor = VoiceActivityMonitor(mic_keyword=mic_keyword)
        self.media_monitor = MediaMonitor()

        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._file_feeder_thread: Optional[threading.Thread] = None
        self._in_stream: Optional[sd.InputStream] = None
        self._out_stream: Optional[sd.OutputStream] = None
        self._loopback_stream: Optional[ProcessLoopbackStream] = None

        self._in_ring_model: Optional[StereoRingBuffer] = None
        self._out_ring_stems: Optional[MultiStemRingBuffer] = None
        self._bypass_ring: Optional[StereoRingBuffer] = None

        self._in_resampler: Optional[soxr.ResampleStream] = None
        self._bypass_resampler: Optional[soxr.ResampleStream] = None
        self._stem_resamplers: list[Optional[soxr.ResampleStream]] = []

        self._new_audio_event = threading.Event()
        self._prebuffer_ready = False
        self._stems_resuming = False
        self._coaxial_bridge_active = False
        self._coaxial_bridge_until = 0.0
        self._first_hop_ready_at: Optional[float] = None
        self._prebuffer_cushion_sec = 0.24

        self._telemetry_lock = threading.Lock()
        self._telemetry = EngineTelemetry()
        self._infer_history: list[float] = []
        self._silence_accum_sec = 0.0
        self._out_cb_count = 0
        self._out_peak_recent = 0.0
        self._last_out_cb_time = 0.0
        self.active_output_id = ""
        self.active_output_name = ""
        self.gpu_label = detect_gpu_short_name()
        self._stream_op_lock = threading.Lock()

    def apply_preset(self, key: str) -> MixPreset:
        """Apply a preset atomically across mixer, focus monitor, and voice ducking monitor."""
        assert self.mixer is not None
        preset = self.mixer.apply_preset(key)
        self.focus_monitor.set_mode(preset.focus_mode)
        self.voice_monitor.set_enabled(preset.voice_duck_enabled)
        self._new_audio_event.set()
        return preset

    def get_telemetry(self) -> EngineTelemetry:
        with self._telemetry_lock:
            t = EngineTelemetry(**self._telemetry.__dict__)
        if self._in_ring_model is not None:
            t.in_overruns = self._in_ring_model.overruns
        if self._out_ring_stems is not None:
            t.out_underruns = self._out_ring_stems.underruns
            t.out_overruns = self._out_ring_stems.overruns
            t.out_buffer_ms = (self._out_ring_stems.available / max(t.output_sr, 1)) * 1000.0
        if self._loopback_stream is not None:
            cur = self._loopback_stream.current_process
            t.capture_target = cur.display_name if cur is not None else "等待播放器..."
            t.echo_warning = check_echo_risk(cur, self.active_output_id, self.active_output_name)
            lb_err = self._loopback_stream.last_error
            if lb_err and not t.last_error:
                t.last_error = lb_err
        return t

    def _use_process_loopback(self) -> bool:
        return (
            self.input_file is None
            and self.input_device_spec is None
            and self.capture_mode == "process"
            and is_process_loopback_supported()
        )

    def _resolve_devices(
        self,
        prefer_recent_output: Optional[str] = None,
    ) -> tuple[Optional[AudioDeviceInfo], AudioDeviceInfo]:
        if self.output_device_spec is not None:
            out_dev = resolve_device_by_spec(self.output_device_spec, is_input=False)
        else:
            out_dev = find_preferred_playback_device(prefer_recent_name=prefer_recent_output)
            if out_dev is None:
                raise RuntimeError("未找到可用的立体声输出设备（耳机/扬声器）")

        if self.input_file is not None or self._use_process_loopback():
            return None, out_dev

        if self.input_device_spec is not None:
            in_dev = resolve_device_by_spec(self.input_device_spec, is_input=True)
        else:
            in_dev = find_vbcable_capture_device()
            if in_dev is None:
                raise RuntimeError(
                    "未检测到 VB-Cable 虚拟声卡（CABLE Output）。\n"
                    "建议改用免驱动「单进程直抓」模式，或前往 VB-Audio 官网 (https://vb-audio.com/Cable/) 安装 VB-Cable。"
                )
        return in_dev, out_dev

    def prepare_model(self, status_cb=None) -> None:
        """Load and warm up GPU model only (safe to run inside a background QThread)."""
        def _log(msg: str) -> None:
            if status_cb:
                status_cb(msg)

        _log(f"正在加载模型 ({self.streaming_config.model_name}) 到 {self.gpu_label}...")
        self.separator = StreamingDemucsSeparator(self.streaming_config)
        warmup_ms = self.separator.warmup(runs=2)
        _log(f"{self.gpu_label} 预热完成（单帧参考耗时 {warmup_ms:.1f} ms）")

    def is_output_stalled(self, timeout_sec: float = 2.0) -> bool:
        """Return True if output WASAPI stream stopped firing callbacks (e.g. Bluetooth disconnect)."""
        with self._telemetry_lock:
            running = self._telemetry.running
        if not running:
            return False
        if self._out_stream is None:
            return True
        try:
            if not self._out_stream.active:
                return True
        except Exception:
            return True
        if self._last_out_cb_time > 0.0 and (time.perf_counter() - self._last_out_cb_time) > timeout_sec:
            return True
        return False

    def _stop_audio_io_only(self) -> None:
        """Stop WASAPI input/output streams, Process Loopback & worker threads while keeping GPU model loaded."""
        self._stop_event.set()
        self._new_audio_event.set()
        self.voice_monitor.pause_mic_for_portaudio_refresh()

        if self._loopback_stream is not None:
            try:
                self._loopback_stream.stop()
            except Exception:
                pass
            self._loopback_stream = None

        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None

        for th in (self._file_feeder_thread, self._worker_thread):
            if th is not None and th.is_alive():
                th.join(timeout=2.5)
        self._file_feeder_thread = None
        self._worker_thread = None

    def hot_swap_audio_streams(
        self,
        output_device_spec: str | int | None = None,
        update_spec: bool = False,
        capture_mode: str | None = None,
        capture_process_name: str | None = None,
        update_capture: bool = False,
        prefer_recent_output: str | None = None,
        status_cb=None,
    ) -> bool:
        """Refresh PortAudio & re-open WASAPI / Process Loopback streams on the Main Thread (<0.3s, NO GPU reload!)."""
        if self.separator is None:
            return False
        with self._stream_op_lock:
            prev_mixer_snap = self.mixer.snapshot() if self.mixer is not None else None
            if update_spec:
                self.output_device_spec = output_device_spec
            if update_capture:
                if capture_mode in ("process", "vbcable"):
                    self.capture_mode = capture_mode
                self.capture_process_name = capture_process_name

            self._stop_audio_io_only()
            refresh_audio_devices()

            try:
                self.start_streams(
                    status_cb=status_cb,
                    start_monitors=False,
                    prefer_recent_output=prefer_recent_output,
                )
            except Exception as exc:
                with self._telemetry_lock:
                    self._telemetry.running = False
                    self._telemetry.last_error = f"等待音频设备恢复: {exc}"
                return False

            # Restore previous mixer preset/gains cleanly at the new output sample rate
            if prev_mixer_snap is not None and self.mixer is not None:
                pkey = str(prev_mixer_snap.get("preset_key", "2"))
                try:
                    self.mixer.apply_preset(pkey)
                except Exception:
                    pass
                if prev_mixer_snap.get("preset") == "自定义":
                    self.mixer.set_stem_gains(
                        drums=prev_mixer_snap.get("drums"),
                        bass=prev_mixer_snap.get("bass"),
                        other=prev_mixer_snap.get("other"),
                        vocals=prev_mixer_snap.get("vocals"),
                    )
                self.mixer.set_bypass(bool(prev_mixer_snap.get("bypass", False)))

            self.voice_monitor.resume_mic_after_portaudio_refresh()
            with self._telemetry_lock:
                self._telemetry.last_error = ""
            return True

    def start_streams(
        self,
        status_cb=None,
        start_monitors: bool = True,
        prefer_recent_output: Optional[str] = None,
    ) -> None:
        """Open WASAPI audio streams and monitors (MUST run on a long-lived thread / main thread)."""
        def _log(msg: str) -> None:
            if status_cb:
                status_cb(msg)

        if self.separator is None:
            self.prepare_model(status_cb=status_cb)
        assert self.separator is not None

        in_dev, out_dev = self._resolve_devices(prefer_recent_output=prefer_recent_output)
        model_sr = self.separator.samplerate
        out_sr = out_dev.default_samplerate

        use_loopback = self._use_process_loopback()
        if self.input_file is not None:
            info = sf.info(self.input_file)
            in_sr = int(info.samplerate)
            in_name = f"本地文件: {self.input_file}"
            mode = "file"
            cap_mode = "file"
        elif use_loopback:
            in_sr = 48000
            target_lbl = self.capture_process_name or "自动识别播放器"
            in_name = f"WASAPI 单进程直抓 ({target_lbl})"
            mode = "live"
            cap_mode = "process"
        else:
            assert in_dev is not None
            in_sr = in_dev.default_samplerate
            in_name = f"[{in_dev.index}] {in_dev.name} ({in_dev.hostapi_name})"
            mode = "live"
            cap_mode = "vbcable"

        self.mixer = RealtimeStemMixer(samplerate=out_sr, smooth_ms=18.0)

        in_cap = self.separator.window_samples + 6 * self.separator.hop_samples
        self._in_ring_model = StereoRingBuffer(capacity=in_cap, channels=2)

        out_cap = int(round(5.0 * out_sr))
        self._out_ring_stems = MultiStemRingBuffer(
            capacity=out_cap, num_stems=self.separator.num_stems, channels=2
        )

        self._bypass_ring = StereoRingBuffer(capacity=int(round(0.5 * out_sr)), channels=2)

        self._in_resampler = (
            soxr.ResampleStream(in_sr, model_sr, 2, dtype="float32", quality="HQ")
            if in_sr != model_sr
            else None
        )
        self._bypass_resampler = (
            soxr.ResampleStream(in_sr, out_sr, 2, dtype="float32", quality="MQ")
            if in_sr != out_sr
            else None
        )
        self._stem_resamplers = [
            soxr.ResampleStream(model_sr, out_sr, 2, dtype="float32", quality="HQ")
            if model_sr != out_sr
            else None
            for _ in range(self.separator.num_stems)
        ]

        with self._telemetry_lock:
            self._telemetry = EngineTelemetry(
                running=True,
                mode=mode,
                capture_mode=cap_mode,
                capture_target=self.capture_process_name or ("自动识别" if cap_mode == "process" else "VB-Cable"),
                model_name=self.streaming_config.model_name,
                input_device=in_name,
                output_device=f"[{out_dev.index}] {out_dev.name} ({out_dev.hostapi_name})",
                input_sr=in_sr,
                model_sr=model_sr,
                output_sr=out_sr,
                algo_latency_ms=self.separator.algorithmic_latency_sec * 1000.0,
            )

        self._stop_event.clear()
        self._prebuffer_ready = False
        self._stems_resuming = False
        self._coaxial_bridge_active = False
        self._coaxial_bridge_until = 0.0
        self._first_hop_ready_at = None
        self._infer_history.clear()
        self._silence_accum_sec = 0.0
        self.separator.reset_state()

        # Launch Phase 2 Focus & Voice monitors + SMTC media monitor
        if start_monitors and self.enable_monitors:
            self.focus_monitor.start()
            self.voice_monitor.start()
            self.media_monitor.start()
            _log("已启动专注感知器、连麦监听与 SMTC 曲目联动")

        self.active_output_name = out_dev.name
        matched_out_id = ""
        out_low = out_dev.name.lower()
        for eid, ename in get_live_active_output_endpoints():
            en_low = ename.lower()
            if en_low == out_low or en_low in out_low or out_low in en_low:
                matched_out_id = eid
                break
        if not matched_out_id:
            live_id, live_name = get_live_default_output_endpoint()
            if live_name and (live_name.lower() in out_low or out_low in live_name.lower()):
                matched_out_id = live_id
        self.active_output_id = matched_out_id
        self._last_out_cb_time = time.perf_counter()

        self._worker_thread = threading.Thread(
            target=self._gpu_worker_loop, name="FocusStage-GPU", daemon=True
        )
        self._worker_thread.start()

        self._out_stream = sd.OutputStream(
            device=out_dev.index,
            samplerate=out_sr,
            channels=2,
            dtype="float32",
            blocksize=self.block_size,
            latency="low",
            callback=self._output_callback,
        )
        self._out_stream.start()

        if self.input_file is not None:
            self._file_feeder_thread = threading.Thread(
                target=self._file_feeder_loop,
                args=(self.input_file, in_sr),
                name="FocusStage-FileFeeder",
                daemon=True,
            )
            self._file_feeder_thread.start()
        elif use_loopback:
            self._loopback_stream = ProcessLoopbackStream(
                on_audio=self._ingest_stereo_block,
                preferred_process_name=self.capture_process_name,
                samplerate=in_sr,
            )
            self._loopback_stream.start()
        else:
            assert in_dev is not None
            in_block = int(round(self.block_size * (in_sr / out_sr)))
            self._in_stream = sd.InputStream(
                device=in_dev.index,
                samplerate=in_sr,
                channels=2,
                dtype="float32",
                blocksize=in_block,
                latency="low",
                callback=self._input_callback,
            )
            self._in_stream.start()

        _log("实时音频与 GPU 分轨引擎已启动！")

    def start(self, status_cb=None) -> None:
        """Load model, warm up GPU, and launch audio + inference + Phase 2 monitors."""
        self.prepare_model(status_cb=status_cb)
        self.start_streams(status_cb=status_cb)

    def stop(self) -> None:
        self._stop_event.set()
        self._new_audio_event.set()

        self.focus_monitor.stop()
        self.voice_monitor.stop()
        self.media_monitor.stop()

        if self._loopback_stream is not None:
            try:
                self._loopback_stream.stop()
            except Exception:
                pass
            self._loopback_stream = None

        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None

        for th in (self._file_feeder_thread, self._worker_thread):
            if th is not None and th.is_alive():
                th.join(timeout=2.5)
        self._file_feeder_thread = None
        self._worker_thread = None

        with self._telemetry_lock:
            self._telemetry.running = False

    def _ingest_stereo_block(self, block: np.ndarray, in_sr: int) -> None:
        if block.ndim == 1:
            block = np.stack([block, block], axis=-1)
        elif block.shape[1] == 1:
            block = np.repeat(block, 2, axis=1)
        elif block.shape[1] > 2:
            block = block[:, :2]
        block = np.ascontiguousarray(block, dtype=np.float32)

        rms = float(np.sqrt(np.mean(block * block) + 1e-12))
        rms_db = 20.0 * math.log10(max(rms, 1e-6))
        with self._telemetry_lock:
            self._telemetry.input_rms_db = rms_db

        assert self._bypass_ring is not None
        if self._bypass_resampler is not None:
            bp_chunk = self._bypass_resampler.resample_chunk(block, last=False)
        else:
            bp_chunk = block
        if bp_chunk.shape[0] > 0:
            self._bypass_ring.write(bp_chunk)
            max_bp = int(round(0.08 * self._telemetry.output_sr))
            if self._bypass_ring.available > max_bp:
                self._bypass_ring.read(self._bypass_ring.available - max_bp)

        assert self._in_ring_model is not None
        if self._in_resampler is not None:
            model_chunk = self._in_resampler.resample_chunk(block, last=False)
        else:
            model_chunk = block

        if model_chunk.shape[0] > 0:
            self._in_ring_model.write(model_chunk)
            self._new_audio_event.set()

    def _input_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            with self._telemetry_lock:
                self._telemetry.stream_status_flags += 1
        self._ingest_stereo_block(indata, self._telemetry.input_sr)

    def _file_feeder_loop(self, path: str, in_sr: int) -> None:
        chunk_frames = max(256, int(round(0.02 * in_sr)))
        chunk_sec = chunk_frames / in_sr

        while not self._stop_event.is_set():
            with sf.SoundFile(path, mode="r") as f:
                t_start = time.perf_counter()
                sent_blocks = 0
                while not self._stop_event.is_set():
                    data = f.read(chunk_frames, dtype="float32", always_2d=True)
                    if data.shape[0] == 0:
                        break
                    self._ingest_stereo_block(data, in_sr)
                    sent_blocks += 1
                    target_t = t_start + sent_blocks * chunk_sec
                    sleep_s = target_t - time.perf_counter()
                    if sleep_s > 0:
                        time.sleep(sleep_s)
            if not self.loop_file:
                break

    def _gpu_worker_loop(self) -> None:
        assert self.separator is not None
        assert self._in_ring_model is not None
        assert self._out_ring_stems is not None

        hop = self.separator.hop_samples
        win = self.separator.window_samples
        hop_sec = hop / self.separator.samplerate
        out_sr = max(self._telemetry.output_sr, 1)
        # Steady-state output safety cushion (~240ms) absorbs Bluetooth clock drift & transient game/GPU spikes
        target_cushion_ms = 260.0
        max_out_samples = int(round((hop_sec + 0.72) * out_sr))
        target_trim_samples = int(round((hop_sec + 0.26) * out_sr))
        last_diag_log = 0.0
        last_logged_underruns = 0
        prev_hop_underruns = 0
        asrc_prev_tail: Optional[np.ndarray] = None

        next_hop_end = hop
        in_bypass_sleep = False
        bypass_sleep_since = 0.0
        in_coaxial_sleep = False
        coaxial_sleep_since = 0.0
        dual_relaxed_since = 0.0
        was_silence_sleeping = False

        try:
            while not self._stop_event.is_set():
                self._new_audio_event.wait(timeout=0.05)
                self._new_audio_event.clear()

                is_bypass = self.mixer is not None and self.mixer.is_bypass()
                if is_bypass:
                    if not in_bypass_sleep:
                        in_bypass_sleep = True
                        bypass_sleep_since = time.perf_counter()
                        in_coaxial_sleep = False
                        coaxial_sleep_since = 0.0
                        dual_relaxed_since = 0.0
                        self._coaxial_bridge_active = False
                        self.separator.reset_state()
                        self.separator.release_cuda_cache()
                        with self._telemetry_lock:
                            self._telemetry.gpu_sleeping = True
                            self._telemetry.coaxial_sleeping = False
                            self._telemetry.vram_offloaded = self.separator.is_offloaded
                            self._telemetry.infer_ms_last = 0.0
                            self._telemetry.rtf = 0.0

                    # Arm resume gate after the 50ms fade completes (keeps entry & exit 100% click-free)
                    if not self._stems_resuming and (time.perf_counter() - bypass_sleep_since) >= 0.10:
                        self._stems_resuming = True
                    if not self._prebuffer_ready:
                        self._prebuffer_ready = True
                        self._stems_resuming = True

                    # Keep cursor synced with live input while spending 0% GPU compute
                    next_hop_end = max(hop, self._in_ring_model.total_written)

                    # Fast 3s VRAM offload in Bypass (for video/gaming/training)
                    if (
                        self.bypass_vram_offload_sec >= 0.0
                        and not self.separator.is_offloaded
                        and (time.perf_counter() - bypass_sleep_since) >= self.bypass_vram_offload_sec
                    ):
                        if self.separator.offload_to_cpu():
                            with self._telemetry_lock:
                                self._telemetry.vram_offloaded = True
                    continue

                if in_bypass_sleep:
                    # Resuming from 20ms Bypass: reload weights only if actually entering active separation
                    want_idle_now = self.mixer is not None and self.mixer.idle_kind() == "original"
                    if not want_idle_now and self.separator.is_offloaded:
                        self.separator.reload_to_gpu()
                    if self._out_ring_stems.available > 0:
                        self._out_ring_stems.read(self._out_ring_stems.available)
                    model_sr = self.separator.samplerate
                    self._stem_resamplers = [
                        soxr.ResampleStream(model_sr, out_sr, 2, dtype="float32", quality="HQ")
                        if model_sr != out_sr
                        else None
                        for _ in range(self.separator.num_stems)
                    ]
                    self.separator.reset_state()
                    asrc_prev_tail = None
                    next_hop_end = max(hop, self._in_ring_model.total_written)
                    self._silence_accum_sec = 0.0
                    was_silence_sleeping = False
                    in_bypass_sleep = False
                    bypass_sleep_since = 0.0
                    with self._telemetry_lock:
                        self._telemetry.vram_offloaded = self.separator.is_offloaded

                while not self._stop_event.is_set():
                    if self.mixer is not None and self.mixer.is_bypass():
                        break
                    total_written = self._in_ring_model.total_written
                    if total_written < next_hop_end:
                        break

                    if total_written - next_hop_end > 3 * hop:
                        next_hop_end = total_written
                        self.separator.reset_state()
                        asrc_prev_tail = None

                    window = self._in_ring_model.peek_ending_at(next_hop_end, win)
                    next_hop_end += hop

                    tail_rms = float(np.sqrt(np.mean(window[-hop:] ** 2) + 1e-12))
                    tail_db = 20.0 * math.log10(max(tail_rms, 1e-6))

                    if tail_db < self.silence_sleep_db:
                        self._silence_accum_sec += hop_sec
                    else:
                        self._silence_accum_sec = 0.0

                    # Determine coaxial zero-jump 0% GPU sleep (Original mode OR Dual/Voice relaxed & no call)
                    now_hop = time.perf_counter()
                    want_coaxial_sleep = False
                    if self.mixer is not None:
                        if self.mixer.idle_kind() == "original":
                            want_coaxial_sleep = True
                            dual_relaxed_since = 0.0
                        elif self.mixer.is_auto_sleep_preset():
                            f_snap = self.focus_monitor.snapshot()
                            v_snap = self.voice_monitor.snapshot()
                            is_relaxed = (
                                f_snap.effective_amount < 0.015
                                and f_snap.target_score < 0.015
                                and not v_snap.call_active
                                and not v_snap.ducking_active
                            )
                            if is_relaxed:
                                if dual_relaxed_since == 0.0:
                                    dual_relaxed_since = now_hop
                                if (now_hop - dual_relaxed_since) >= self.dual_sleep_grace_sec:
                                    want_coaxial_sleep = True
                            else:
                                dual_relaxed_since = 0.0
                        else:
                            dual_relaxed_since = 0.0

                    if self._silence_accum_sec >= self.silence_sleep_sec:
                        stems_model = np.zeros((hop, self.separator.num_stems, 2), dtype=np.float32)
                        self.separator.reset_state()
                        if not was_silence_sleeping:
                            self.separator.release_cuda_cache()
                            was_silence_sleeping = True
                        infer_ms = 0.0
                        sleeping = True
                        coaxial_active_now = False
                        self._coaxial_bridge_active = False
                    elif want_coaxial_sleep:
                        was_silence_sleeping = False
                        if not in_coaxial_sleep:
                            in_coaxial_sleep = True
                            coaxial_sleep_since = now_hop
                            self.separator.release_cuda_cache()
                        self._coaxial_bridge_active = True
                        stems_model = self.separator.passthrough_window(window)
                        infer_ms = 0.0
                        sleeping = True
                        coaxial_active_now = True
                        if (
                            self.original_vram_offload_sec >= 0.0
                            and not self.separator.is_offloaded
                            and (now_hop - coaxial_sleep_since) >= self.original_vram_offload_sec
                        ):
                            self.separator.offload_to_cpu()
                    else:
                        was_silence_sleeping = False
                        if in_coaxial_sleep:
                            # Seamless sample-exact coaxial wake-up (preserves _prev_tail, ZERO time jump!)
                            if self.separator.is_offloaded:
                                self.separator.reload_to_gpu()
                            in_coaxial_sleep = False
                            coaxial_sleep_since = 0.0
                            self._coaxial_bridge_active = False
                            self._coaxial_bridge_until = time.perf_counter() + 1.5
                        stems_model, infer_ms = self.separator.process_window(window)
                        sleeping = False
                        coaxial_active_now = False

                    if self._stem_resamplers[0] is not None:
                        resampled_list = []
                        for s_idx, rs in enumerate(self._stem_resamplers):
                            assert rs is not None
                            part = rs.resample_chunk(stems_model[:, s_idx, :], last=False)
                            resampled_list.append(part)
                        min_len = min(p.shape[0] for p in resampled_list)
                        if min_len > 0:
                            stems_out = np.stack([p[:min_len] for p in resampled_list], axis=1)
                        else:
                            stems_out = np.zeros((0, self.separator.num_stems, 2), dtype=np.float32)
                    else:
                        stems_out = stems_model

                    if stems_out.shape[0] > 0:
                        raw_tail = stems_out[-1:].copy()
                        cur_avail = self._out_ring_stems.available
                        pre_write_ms = (cur_avail / out_sr) * 1000.0
                        cur_und_now = self._out_ring_stems.underruns
                        hop_und_delta = cur_und_now - prev_hop_underruns
                        prev_hop_underruns = cur_und_now

                        if self._prebuffer_ready and not self._stems_resuming:
                            # 1) Severe underrun fast-recovery: restore cushion in one clean step instead of looping at 0ms
                            if pre_write_ms < 20.0 and hop_und_delta >= 5:
                                pad_n = int(round(0.18 * out_sr))
                                self._out_ring_stems.write(
                                    np.zeros((pad_n, self.separator.num_stems, 2), dtype=np.float32)
                                )
                                asrc_prev_tail = None
                            # 2) Quiet song-gap / silence top-up: silently refill lost cushion between songs
                            elif pre_write_ms < target_cushion_ms - 25.0 and tail_db < -42.0:
                                need_ms = min(120.0, target_cushion_ms - pre_write_ms)
                                pad_n = int(round((need_ms / 1000.0) * out_sr))
                                if pad_n > 0:
                                    self._out_ring_stems.write(
                                        np.zeros((pad_n, self.separator.num_stems, 2), dtype=np.float32)
                                    )
                            # 3) Imperceptible ±0.10%~0.35% cubic-Hermite ASRC defeats Bluetooth clock drift permanently
                            elif pre_write_ms < 220.0:
                                deficit = min(1.0, (target_cushion_ms - pre_write_ms) / target_cushion_ms)
                                ratio = 0.0010 + 0.0025 * deficit  # +0.10% .. +0.35% (<= 6 cents, inaudible!)
                                new_len = int(round(stems_out.shape[0] * (1.0 + ratio)))
                                stems_out = _resample_stems_cubic(stems_out, new_len, prev_tail=asrc_prev_tail)
                            elif 360.0 < pre_write_ms <= 720.0:
                                surplus = min(1.0, (pre_write_ms - target_cushion_ms) / 400.0)
                                ratio = 0.0010 + 0.0025 * surplus  # -0.10% .. -0.35% (no abrupt drop clicks!)
                                new_len = int(round(stems_out.shape[0] * (1.0 - ratio)))
                                stems_out = _resample_stems_cubic(stems_out, new_len, prev_tail=asrc_prev_tail)

                        asrc_prev_tail = raw_tail

                        if self._out_ring_stems.available > max_out_samples:
                            excess = self._out_ring_stems.available - target_trim_samples
                            if excess > 0:
                                self._out_ring_stems.read(excess)
                        self._out_ring_stems.write(stems_out)

                    with self._telemetry_lock:
                        self._telemetry.gpu_sleeping = sleeping
                        self._telemetry.coaxial_sleeping = coaxial_active_now
                        self._telemetry.vram_offloaded = self.separator.is_offloaded
                        self._telemetry.frames_processed += 1
                        if not sleeping:
                            self._infer_history.append(infer_ms)
                            if len(self._infer_history) > 40:
                                self._infer_history.pop(0)
                            self._telemetry.infer_ms_last = infer_ms
                            self._telemetry.infer_ms_avg = float(np.mean(self._infer_history))
                            self._telemetry.infer_ms_max = max(self._telemetry.infer_ms_max, infer_ms)
                            self._telemetry.rtf = infer_ms / (hop_sec * 1000.0)
                    now_diag = time.perf_counter()
                    cur_und = self._out_ring_stems.underruns
                    if (not sleeping and infer_ms > 550.0 or cur_und > last_logged_underruns) and (now_diag - last_diag_log >= 5.0):
                        print(
                            f"[{time.strftime('%H:%M:%S')}] [GPUWorker] infer_ms={infer_ms:.0f} "
                            f"out_buf_ms={(self._out_ring_stems.available / max(self._telemetry.output_sr, 1)) * 1000.0:.0f} "
                            f"underruns={cur_und}",
                            file=sys.stderr,
                            flush=True,
                        )
                        last_diag_log = now_diag
                        last_logged_underruns = cur_und
        except Exception as exc:
            with self._telemetry_lock:
                self._telemetry.last_error = f"GPU线程异常: {exc!r}"

    def _output_callback(self, outdata: np.ndarray, frames: int, time_info, status) -> None:
        self._out_cb_count += 1
        self._last_out_cb_time = time.perf_counter()
        if status:
            with self._telemetry_lock:
                self._telemetry.stream_status_flags += 1

        try:
            assert self._out_ring_stems is not None
            assert self._bypass_ring is not None
            assert self.mixer is not None

            bypass_chunk = self._bypass_ring.read(frames)
            is_bypass_req = self.mixer.is_bypass()

            if not self._prebuffer_ready:
                hop_out_samples = int(round(self.streaming_config.hop_sec * self._telemetry.output_sr))
                if self._out_ring_stems.available >= hop_out_samples:
                    now = time.perf_counter()
                    if self._first_hop_ready_at is None:
                        self._first_hop_ready_at = now
                    if now - self._first_hop_ready_at >= self._prebuffer_cushion_sec:
                        self._prebuffer_ready = True
                if not self._prebuffer_ready:
                    if is_bypass_req:
                        outdata[:] = bypass_chunk
                    else:
                        outdata.fill(0.0)
                    return

            if self._stems_resuming:
                hop_ready_samples = int(round(self.streaming_config.hop_sec * self._telemetry.output_sr * 0.85))
                if (not is_bypass_req) and self._out_ring_stems.available >= hop_ready_samples:
                    self._stems_resuming = False

            if self._stems_resuming:
                # Hold seamless original audio while exiting 20ms Bypass (zero silence gap!)
                num_stems = self.separator.num_stems if self.separator is not None else 5
                stems_chunk = np.zeros((frames, num_stems, 2), dtype=np.float32)
                force_bp = True
            elif is_bypass_req:
                # Drain any remaining buffered stems during the 50ms fade-into-bypass for click-free entry
                if self._out_ring_stems.available >= frames:
                    stems_chunk, _ = self._out_ring_stems.read(frames)
                else:
                    num_stems = self.separator.num_stems if self.separator is not None else 5
                    stems_chunk = np.zeros((frames, num_stems, 2), dtype=np.float32)
                force_bp = True
            else:
                stems_chunk, _ = self._out_ring_stems.read(frames)
                force_bp = False

            focus_amt = self.focus_monitor.get_effective_focus()
            duck_tgt = self.voice_monitor.get_vocal_duck_gain()
            bridge_active = self._coaxial_bridge_active or (time.perf_counter() < self._coaxial_bridge_until)
            if self._coaxial_bridge_active and duck_tgt < 0.95:
                self._new_audio_event.set()
            mixed = self.mixer.mix_block(
                stems_chunk,
                bypass_chunk,
                focus_amount=focus_amt,
                vocal_duck_target=duck_tgt,
                force_bypass=force_bp,
                bridge_vocal_duck=bridge_active,
            )
            outdata[:] = mixed
            self._out_peak_recent = float(np.max(np.abs(mixed)))
        except Exception as exc:
            outdata.fill(0.0)
            with self._telemetry_lock:
                self._telemetry.last_error = f"音频回调异常: {exc!r}"
