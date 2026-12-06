"""Real-time (~20ms) click-free 4-stem + residual mixer with Phase 2 DSP:
- Stereo hall vocal push-back (NieR-style focus mode)
- 20ms fast-attack / smooth-release vocal-only ducking (Tencent Meeting / QQ / WeChat / Mic)
- Late-night ear-care warm treble smoothing & soft peak taming
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
from typing import Literal
import numpy as np

from focus_stage.dsp import MidnightEarCareProcessor, MidSideVocalBridge, VocalDistanceProcessor


@dataclass(frozen=True)
class MixPreset:
    key: str
    name: str
    description: str
    drums: float
    bass: float
    other: float
    vocals: float
    focus_mode: Literal["off", "auto", "force"] = "off"
    voice_duck_enabled: bool = False
    midnight_amount: float = 0.0


PRESETS: dict[str, MixPreset] = {
    "1": MixPreset(
        key="1",
        name="原声均衡",
        description="100% 透明无损原声",
        drums=1.0,
        bass=1.0,
        other=1.0,
        vocals=1.0,
        focus_mode="off",
        voice_duck_enabled=False,
        midnight_amount=0.0,
    ),
    "2": MixPreset(
        key="2",
        name="专注模式",
        description="主唱立即温和推远（默认 50%），保留旋律律动不打扰思考",
        drums=0.94,
        bass=0.96,
        other=1.0,
        vocals=1.0,
        focus_mode="force",
        voice_duck_enabled=False,
        midnight_amount=0.0,
    ),
    "3": MixPreset(
        key="3",
        name="连麦消原唱",
        description="平时 100% 清晰原声，开口或腾讯会议/QQ/微信出声 20ms 只压原唱",
        drums=1.0,
        bass=1.0,
        other=1.0,
        vocals=1.0,
        focus_mode="off",
        voice_duck_enabled=True,
        midnight_amount=0.0,
    ),
    "4": MixPreset(
        key="4",
        name="专注 + 连麦双开",
        description="干活窗口自动推远（上限 80%）+ 切屏自动回原声 + 开口/开会 20ms 消原唱",
        drums=0.94,
        bass=0.96,
        other=1.0,
        vocals=1.0,
        focus_mode="auto",
        voice_duck_enabled=True,
        midnight_amount=0.0,
    ),
    "5": MixPreset(
        key="5",
        name="深夜护耳",
        description="柔化刺耳高频与齿音，柔和稳住突发重鼓点，久戴不累耳",
        drums=0.65,
        bass=0.82,
        other=0.92,
        vocals=0.94,
        focus_mode="off",
        voice_duck_enabled=False,
        midnight_amount=0.85,
    ),
    "6": MixPreset(
        key="6",
        name="纯伴奏 KTV",
        description="手动彻底抽空主唱，只留高清伴奏",
        drums=1.0,
        bass=1.0,
        other=1.0,
        vocals=0.0,
        focus_mode="off",
        voice_duck_enabled=False,
        midnight_amount=0.0,
    ),
    "7": MixPreset(
        key="7",
        name="仅听纯人声",
        description="只留主唱清唱，检验人声纯净度",
        drums=0.0,
        bass=0.0,
        other=0.0,
        vocals=1.0,
        focus_mode="off",
        voice_duck_enabled=False,
        midnight_amount=0.0,
    ),
}


class RealtimeStemMixer:
    """Click-free real-time stem mixer called inside the audio output callback.

    Input stems channel order: (drums, bass, other, vocals[, residual]).
    """

    def __init__(self, samplerate: int = 44100, smooth_ms: float = 18.0) -> None:
        self.samplerate = int(samplerate)
        self._smooth_ms = float(smooth_ms)
        self._lock = threading.Lock()

        # Target gains: [drums, bass, other, vocals]
        self._target_gains = np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float32)
        self._current_gains = np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float32)

        self._target_bypass = 0.0
        self._current_bypass = 0.0

        self._target_midnight = 0.0
        self._current_midnight = 0.0

        # Asymmetric voice ducking envelope: ~16ms ultra-fast attack, ~420ms gentle release
        self._current_duck = 1.0
        self._current_focus = 0.0

        self._vocal_distance = VocalDistanceProcessor(samplerate=self.samplerate)
        self._midnight_dsp = MidnightEarCareProcessor(samplerate=self.samplerate)
        self._ms_bridge = MidSideVocalBridge(samplerate=self.samplerate)

        self._preset_key = "1"
        self._preset_name = PRESETS["1"].name
        self._master_gain = 1.0

    def apply_preset(self, key: str) -> MixPreset:
        preset = PRESETS[key]
        with self._lock:
            self._target_gains[:] = [preset.drums, preset.bass, preset.other, preset.vocals]
            self._target_midnight = preset.midnight_amount
            self._preset_key = key
            self._preset_name = preset.name
            self._target_bypass = 0.0
        return preset

    def set_stem_gains(
        self,
        drums: float | None = None,
        bass: float | None = None,
        other: float | None = None,
        vocals: float | None = None,
    ) -> None:
        with self._lock:
            if drums is not None:
                self._target_gains[0] = float(np.clip(drums, 0.0, 1.8))
            if bass is not None:
                self._target_gains[1] = float(np.clip(bass, 0.0, 1.8))
            if other is not None:
                self._target_gains[2] = float(np.clip(other, 0.0, 1.8))
            if vocals is not None:
                self._target_gains[3] = float(np.clip(vocals, 0.0, 1.8))
            self._preset_name = "自定义"

    def nudge_vocals(self, delta: float) -> float:
        with self._lock:
            val = float(np.clip(self._target_gains[3] + delta, 0.0, 1.5))
            self._target_gains[3] = val
            self._preset_name = "自定义"
            self._target_bypass = 0.0
            return val

    def nudge_accompaniment(self, delta: float) -> float:
        with self._lock:
            for idx in (0, 1, 2):
                self._target_gains[idx] = float(np.clip(self._target_gains[idx] + delta, 0.0, 1.5))
            self._preset_name = "自定义"
            self._target_bypass = 0.0
            return float(self._target_gains[2])

    def is_bypass(self) -> bool:
        with self._lock:
            return bool(self._target_bypass > 0.5)

    def idle_kind(self) -> Literal["active", "original", "bypass"]:
        """Return whether GPU separation is needed ('active'), or can sleep at 0% GPU ('original'/'bypass')."""
        with self._lock:
            if self._target_bypass > 0.5:
                return "bypass"
            if (
                self._preset_key == "1"
                and self._preset_name != "自定义"
                and self._target_midnight <= 0.01
                and bool(np.all(np.abs(self._target_gains - 1.0) < 0.01))
            ):
                return "original"
            return "active"

    def is_auto_sleep_preset(self) -> bool:
        """True if preset can enter coaxial 0% GPU sleep when relaxed & not on a call (Dual/Voice)."""
        with self._lock:
            return (
                self._target_bypass <= 0.5
                and self._preset_key in ("3", "4")
                and self._preset_name != "自定义"
                and self._target_midnight <= 0.01
            )

    def set_bypass(self, enabled: bool) -> None:
        with self._lock:
            self._target_bypass = 1.0 if enabled else 0.0

    def toggle_bypass(self) -> bool:
        with self._lock:
            new_val = 0.0 if self._target_bypass > 0.5 else 1.0
            self._target_bypass = new_val
            return new_val > 0.5

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "preset_key": self._preset_key,
                "preset": self._preset_name,
                "drums": float(self._target_gains[0]),
                "bass": float(self._target_gains[1]),
                "other": float(self._target_gains[2]),
                "vocals": float(self._target_gains[3]),
                "effective_vocals": float(self._target_gains[3] * self._current_duck),
                "focus_amount": float(self._current_focus),
                "duck_gain": float(self._current_duck),
                "midnight": float(self._target_midnight),
                "bypass": bool(self._target_bypass > 0.5),
            }

    def mix_block(
        self,
        stems: np.ndarray,
        bypass_audio: np.ndarray,
        focus_amount: float = 0.0,
        vocal_duck_target: float = 1.0,
        force_bypass: bool = False,
        bridge_vocal_duck: bool = False,
    ) -> np.ndarray:
        """Mix stems (N, 4 or 5, 2) with continuous focus hall DSP, 20ms vocal ducking & midnight DSP."""
        n = stems.shape[0]
        has_residual = stems.shape[1] >= 5

        with self._lock:
            target_gains = self._target_gains.copy()
            target_bypass = 1.0 if force_bypass else self._target_bypass
            target_midnight = self._target_midnight
            master = self._master_gain

        block_sec = n / self.samplerate
        tau = max(self._smooth_ms / 1000.0, 1e-4)
        step = 1.0 - math.exp(-block_sec / tau)

        prev_gains = self._current_gains.copy()
        next_gains = prev_gains + (target_gains - prev_gains) * step
        self._current_gains[:] = next_gains

        prev_bypass = self._current_bypass
        next_bypass = prev_bypass + (target_bypass - prev_bypass) * step
        self._current_bypass = next_bypass

        self._current_midnight += (target_midnight - self._current_midnight) * step

        # Smooth focus amount (already smoothed in FocusMonitor, tiny local ramp for zipper-free DSP)
        self._current_focus += (float(np.clip(focus_amount, 0.0, 1.0)) - self._current_focus) * min(1.0, step * 0.5)

        # Asymmetric 20ms fast-attack / 420ms smooth-release vocal ducking envelope
        duck_tgt = float(np.clip(vocal_duck_target, 0.0, 1.0))
        prev_duck = self._current_duck
        duck_tau = 0.016 if duck_tgt < prev_duck else 0.42
        duck_step = 1.0 - math.exp(-block_sec / duck_tau)
        next_duck = prev_duck + (duck_tgt - prev_duck) * duck_step
        self._current_duck = next_duck

        ramp = np.linspace(0.0, 1.0, n, endpoint=False, dtype=np.float32)  # (N,)
        gains_curve = prev_gains[None, :] + ramp[:, None] * (next_gains - prev_gains)[None, :]  # (N, 4)
        duck_curve = (prev_duck + ramp * (next_duck - prev_duck))[:, None]  # (N, 1)

        # Apply NieR-style hall reverb + warm low-pass push-back to vocal stem
        vocals_proc = self._vocal_distance.process(stems[:, 3, :], self._current_focus)
        # Apply 20ms vocal-only ducking on top (accompaniment stays 100% untouched!)
        vocals_out = vocals_proc * gains_curve[:, 3:4] * duck_curve

        wet = (
            stems[:, 0, :] * gains_curve[:, 0:1]
            + stems[:, 1, :] * gains_curve[:, 1:2]
            + stems[:, 2, :] * gains_curve[:, 2:3]
            + vocals_out
        )

        # Residual preservation (keeps Preset 1 100% transparent lossless, Preset 3/6 crisp accompaniment!)
        if has_residual:
            res_gain = np.minimum(np.minimum(gains_curve[:, 0], gains_curve[:, 1]), gains_curve[:, 2])[:, None]
            wet = wet + stems[:, 4, :] * res_gain

        # 20ms Mid-Side vocal bridge ONLY during coaxial GPU wake-up (~0.23s) when vocal stem is not yet separated
        if bridge_vocal_duck and (prev_duck < 0.99 or next_duck < 0.99):
            voc_sq = float(np.mean(stems[:, 3, :] * stems[:, 3, :]))
            if voc_sq < 1e-11:
                wet = self._ms_bridge.process(wet, duck_curve)

        # Apply late-night ear-care warm treble taming & soft peak compression if enabled
        if self._current_midnight > 0.01:
            wet = self._midnight_dsp.process(wet, self._current_midnight)

        if prev_bypass > 1e-4 or next_bypass > 1e-4:
            bp_curve = (prev_bypass + ramp * (next_bypass - prev_bypass))[:, None]
            mixed = wet * (1.0 - bp_curve) + bypass_audio * bp_curve
        else:
            mixed = wet

        if master != 1.0:
            mixed *= master

        # Firewall: if any NaN/Inf ever enters filter state, auto-reset DSP and fall back cleanly
        if not np.all(np.isfinite(mixed)):
            self._vocal_distance.reset()
            self._midnight_dsp.reset()
            self._ms_bridge.reset()
            mixed = np.nan_to_num(bypass_audio, nan=0.0, posinf=0.0, neginf=0.0)

        peak = float(np.max(np.abs(mixed)))
        if peak > 0.95:
            mixed = np.tanh(mixed * 0.95) / np.tanh(0.95)

        return mixed.astype(np.float32, copy=False)
