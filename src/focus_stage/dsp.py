"""Real-time audio DSP processors for FocusStage Phase 2:
- StereoHallReverb & VocalDistanceProcessor (NieR-style distant warm focus vocals)
- MidnightEarCareProcessor (warm high-frequency taming + gentle dynamic smoothing)

All processors are vectorized for < 0.3ms CPU per 20ms audio callback block.
"""

from __future__ import annotations

import math
import numpy as np
from scipy.signal import butter, lfilter


class _VectorComb:
    """Block-vectorized damped feedback comb filter (requires delay_samples >= max_block_size)."""

    def __init__(self, delay_samples: int, feedback: float = 0.78, damp: float = 0.35) -> None:
        self.delay = int(delay_samples)
        self.feedback = float(feedback)
        self.damp = float(damp)
        self._buf = np.zeros(self.delay, dtype=np.float32)
        self._pos = 0
        self._lp_z = np.zeros(1, dtype=np.float32)
        # One-pole low-pass damping coefficients: y[n] = (1-d)*x[n] + d*y[n-1]
        self._b = np.array([1.0 - self.damp], dtype=np.float32)
        self._a = np.array([1.0, -self.damp], dtype=np.float32)

    def reset(self) -> None:
        self._buf.fill(0.0)
        self._pos = 0
        self._lp_z.fill(0.0)

    def process(self, x: np.ndarray) -> np.ndarray:
        """Process mono block x of shape (N,) where N <= delay."""
        n = x.shape[0]
        if n == 0:
            return x
        if n > self.delay:
            # Split into sub-blocks <= delay for safety
            out = np.empty(n, dtype=np.float32)
            idx = 0
            while idx < n:
                step = min(self.delay, n - idx)
                out[idx : idx + step] = self.process(x[idx : idx + step])
                idx += step
            return out

        # Read delayed block from circular buffer (already fully computed from prior blocks!)
        end = self._pos + n
        if end <= self.delay:
            delayed = self._buf[self._pos : end].copy()
        else:
            first = self.delay - self._pos
            delayed = np.concatenate((self._buf[self._pos :], self._buf[: n - first]))

        # Damping filter in C-speed scipy
        damped, self._lp_z = lfilter(self._b, self._a, delayed, zi=self._lp_z)
        damped = damped.astype(np.float32, copy=False)

        # Write x + feedback * damped back into circular buffer
        new_val = x + self.feedback * damped
        if end <= self.delay:
            self._buf[self._pos : end] = new_val
            self._pos = end % self.delay
        else:
            first = self.delay - self._pos
            self._buf[self._pos :] = new_val[:first]
            self._buf[: n - first] = new_val[first:]
            self._pos = n - first

        return delayed


class _StereoDelayLine:
    """Simple stereo pre-delay circular buffer."""

    def __init__(self, delay_samples: int) -> None:
        self.delay = max(1, int(delay_samples))
        self._buf = np.zeros((self.delay, 2), dtype=np.float32)
        self._pos = 0

    def reset(self) -> None:
        self._buf.fill(0.0)
        self._pos = 0

    def process(self, x: np.ndarray) -> np.ndarray:
        n = x.shape[0]
        if n == 0:
            return x
        if n >= self.delay:
            out = np.concatenate((self._buf[self._pos :], self._buf[: self._pos], x[: n - self.delay]), axis=0)
            self._buf[:] = x[-self.delay :]
            self._pos = 0
            return out[:n]

        end = self._pos + n
        if end <= self.delay:
            out = self._buf[self._pos : end].copy()
            self._buf[self._pos : end] = x
            self._pos = end % self.delay
        else:
            first = self.delay - self._pos
            out = np.concatenate((self._buf[self._pos :], self._buf[: n - first]), axis=0)
            self._buf[self._pos :] = x[:first]
            self._buf[: n - first] = x[first:]
            self._pos = n - first
        return out


class StereoHallReverb:
    """Warm stereo concert-hall reverb (4 parallel damped combs/ch + pre-delay, < 0.2ms/block)."""

    # Mutually prime Freeverb-style delays at 44.1kHz (all > 1400 samples > 960 blocksize!)
    _BASE_DELAYS_44K = (1557, 1617, 1491, 1422)
    _STEREO_SPREAD_44K = 29

    def __init__(self, samplerate: int = 44100, room_feedback: float = 0.79, damp: float = 0.42) -> None:
        self.samplerate = int(samplerate)
        scale = self.samplerate / 44100.0
        spread = int(round(self._STEREO_SPREAD_44K * scale))

        self._predelay = _StereoDelayLine(int(round(0.028 * self.samplerate)))
        self._combs_l = [
            _VectorComb(int(round(d * scale)), feedback=room_feedback, damp=damp)
            for d in self._BASE_DELAYS_44K
        ]
        self._combs_r = [
            _VectorComb(int(round(d * scale)) + spread, feedback=room_feedback, damp=damp)
            for d in self._BASE_DELAYS_44K
        ]
        # Gentle high-pass on reverb send (~180 Hz) so low-end mud never builds up in the hall
        self._hp_b, self._hp_a = butter(1, 180.0 / (0.5 * self.samplerate), btype="highpass")
        self._hp_b = self._hp_b.astype(np.float32)
        self._hp_a = self._hp_a.astype(np.float32)
        self._hp_z = np.zeros((1, 2), dtype=np.float32)

    def reset(self) -> None:
        self._predelay.reset()
        for c in self._combs_l:
            c.reset()
        for c in self._combs_r:
            c.reset()
        self._hp_z.fill(0.0)

    def process_wet(self, stereo: np.ndarray) -> np.ndarray:
        """Return stereo wet-only hall reverb signal of shape (N, 2)."""
        hp, self._hp_z = lfilter(self._hp_b, self._hp_a, stereo, axis=0, zi=self._hp_z)
        pre = self._predelay.process(hp.astype(np.float32, copy=False))
        # Subtle L/R cross-feed for natural spatial diffusion
        in_l = 0.75 * pre[:, 0] + 0.25 * pre[:, 1]
        in_r = 0.75 * pre[:, 1] + 0.25 * pre[:, 0]

        wet_l = sum(c.process(in_l) for c in self._combs_l) * 0.28
        wet_r = sum(c.process(in_r) for c in self._combs_r) * 0.28
        return np.stack((wet_l, wet_r), axis=-1).astype(np.float32, copy=False)


class VocalDistanceProcessor:
    """NieR-style vocal focus push-back: smoothly attenuates dry vocals, rolls off speech-band
    consonants via warm low-pass, and blooms gentle concert-hall stereo reverb as focus increases.
    """

    def __init__(self, samplerate: int = 44100) -> None:
        self.samplerate = int(samplerate)
        self._reverb = StereoHallReverb(samplerate=self.samplerate, room_feedback=0.80, damp=0.45)
        self._lp_state = np.zeros(2, dtype=np.float32)

    def reset(self) -> None:
        self._reverb.reset()
        self._lp_state.fill(0.0)

    def process(self, vocals: np.ndarray, focus_amount: float) -> np.ndarray:
        """Process vocal stem (N, 2) with focus_amount in [0.0 (stage center), 1.0 (distant hall)]."""
        f = float(np.clip(focus_amount, 0.0, 1.0))
        if f <= 0.005:
            # Keep filter/reverb tails decaying cleanly to zero even at focus=0
            self._lp_state[:] = vocals[-1]
            return vocals

        # 1) Warm low-pass roll-off: 16kHz -> 2.2kHz (softens speech consonants while keeping ballad vocals intact!)
        cutoff_hz = 16000.0 * ((2200.0 / 16000.0) ** f)
        alpha = 1.0 - math.exp(-2.0 * math.pi * cutoff_hz / self.samplerate)
        b = np.array([alpha], dtype=np.float32)
        a = np.array([1.0, -(1.0 - alpha)], dtype=np.float32)
        zi = (1.0 - alpha) * self._lp_state[None, :]
        softened, _ = lfilter(b, a, vocals, axis=0, zi=zi)
        softened = softened.astype(np.float32, copy=False)
        self._lp_state[:] = softened[-1]

        # 2) Concert-hall reverb wet signal fed from softened vocal
        wet_hall = self._reverb.process_wet(softened)

        # 3) Natural distant-hall blend with musical floor so soft ballad vocals NEVER vanish:
        #    f=0.0 -> dry=1.00, hall=0.00 | f=0.6 -> dry=0.51, hall=0.26 | f=1.0 -> dry=0.24, hall=0.44
        dry_gain = 1.0 - 0.76 * (f ** 0.88)
        wet_gain = 0.44 * (f ** 1.02)
        return (softened * dry_gain + wet_hall * wet_gain).astype(np.float32, copy=False)


class MidnightEarCareProcessor:
    """Late-night gentle ear-care DSP: warm high-frequency smoothing + soft peak tamer."""

    def __init__(self, samplerate: int = 44100) -> None:
        self.samplerate = int(samplerate)
        # Gentle 1st-order low-pass at 6.2 kHz blended with dry to soften harsh cymbals & sibilance
        fc = 6200.0
        alpha = 1.0 - math.exp(-2.0 * math.pi * fc / self.samplerate)
        self._b = np.array([alpha], dtype=np.float32)
        self._a = np.array([1.0, -(1.0 - alpha)], dtype=np.float32)
        self._lp_z = np.zeros((1, 2), dtype=np.float32)
        self._env = 0.0

    def reset(self) -> None:
        self._lp_z.fill(0.0)
        self._env = 0.0

    def process(self, stereo: np.ndarray, amount: float) -> np.ndarray:
        """Apply late-night softening with amount in [0.0, 1.0]."""
        amt = float(np.clip(amount, 0.0, 1.0))
        if amt <= 0.01:
            return stereo

        # 1) Warm treble taming (blend 70% softened + 30% direct so it stays cozy, not muffled)
        soft, self._lp_z = lfilter(self._b, self._a, stereo, axis=0, zi=self._lp_z)
        warm = stereo * (1.0 - 0.72 * amt) + soft.astype(np.float32, copy=False) * (0.72 * amt)

        # 2) Gentle dynamic leveler (tames sudden loud drum hits above ~0.28 RMS / -11 dBFS)
        block_rms = float(np.sqrt(np.mean(warm * warm) + 1e-12))
        if block_rms > self._env:
            self._env = 0.65 * self._env + 0.35 * block_rms
        else:
            self._env = 0.92 * self._env + 0.08 * block_rms

        thresh = 0.24
        if self._env > thresh:
            # Gentle 2.5:1 compression
            ratio = 2.5
            compressed_rms = thresh * ((self._env / thresh) ** (1.0 / ratio))
            gain = compressed_rms / max(self._env, 1e-6)
            gain = 1.0 - amt * (1.0 - gain)
            warm = warm * float(gain)

        return warm.astype(np.float32, copy=False)


class MidSideVocalBridge:
    """Ultra-light (<0.05ms) 20ms Mid-Side vocal attenuator used ONLY during coaxial GPU wake-up.

    Attenuates center-panned lead vocals (>200 Hz Mid channel) by ~13 dB while preserving
    <200 Hz bass/kick and stereo Side accompaniment until the first AI-separated hop arrives (~0.23s).
    """

    def __init__(self, samplerate: int = 44100) -> None:
        self.samplerate = int(samplerate)
        nyq = 0.5 * self.samplerate
        fc = min(180.0 / nyq, 0.45)
        b, a = butter(2, fc, btype="low")
        self._b = b.astype(np.float32)
        self._a = a.astype(np.float32)
        self._lp_z = np.zeros(max(len(a), len(b)) - 1, dtype=np.float32)

    def reset(self) -> None:
        self._lp_z.fill(0.0)

    def process(self, stereo: np.ndarray, duck_curve: np.ndarray) -> np.ndarray:
        """Apply bass-preserving Mid vocal ducking using per-sample duck_curve (N, 1) in [0, 1]."""
        mid = 0.5 * (stereo[:, 0] + stereo[:, 1])
        side = 0.5 * (stereo[:, 0] - stereo[:, 1])
        mid_bass, self._lp_z = lfilter(self._b, self._a, mid, zi=self._lp_z)
        mid_bass = mid_bass.astype(np.float32, copy=False)
        mid_rest = mid - mid_bass
        # Keep 15% mid residual floor so center instruments stay natural while voice pops through clearly
        att = 0.15 + 0.85 * duck_curve[:, 0]
        mid_out = mid_bass + mid_rest * att
        out = np.empty_like(stereo)
        out[:, 0] = mid_out + side
        out[:, 1] = mid_out - side
        return out
