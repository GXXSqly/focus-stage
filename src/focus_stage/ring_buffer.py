"""Thread-safe ring buffers for stereo audio and multi-stem separated audio."""

from __future__ import annotations

import threading
import numpy as np


class StereoRingBuffer:
    """Fixed-capacity FIFO + latest-window ring buffer for float32 stereo audio (N, 2)."""

    def __init__(self, capacity: int, channels: int = 2) -> None:
        self.capacity = int(capacity)
        self.channels = int(channels)
        self._buf = np.zeros((self.capacity, self.channels), dtype=np.float32)
        self._write_pos = 0
        self._read_pos = 0
        self._available = 0
        self._total_written = 0
        self._overruns = 0
        self._underruns = 0
        self._lock = threading.Lock()

    @property
    def available(self) -> int:
        with self._lock:
            return self._available

    @property
    def total_written(self) -> int:
        with self._lock:
            return self._total_written

    @property
    def overruns(self) -> int:
        with self._lock:
            return self._overruns

    @property
    def underruns(self) -> int:
        with self._lock:
            return self._underruns

    def clear(self) -> None:
        with self._lock:
            self._buf.fill(0.0)
            self._write_pos = 0
            self._read_pos = 0
            self._available = 0

    def zero_history(self) -> int:
        """Zero all stored samples while preserving monotonic total_written counter.

        Returns the current total_written timeline index at the moment of purge.
        """
        with self._lock:
            self._buf.fill(0.0)
            self._available = 0
            self._read_pos = self._write_pos
            return self._total_written

    def write(self, frames: np.ndarray) -> None:
        """Append stereo float32 frames (N, 2). Drops oldest unread frames on overflow."""
        n = frames.shape[0]
        if n == 0:
            return
        if n >= self.capacity:
            frames = frames[-self.capacity :]
            n = self.capacity

        with self._lock:
            first = min(n, self.capacity - self._write_pos)
            self._buf[self._write_pos : self._write_pos + first] = frames[:first]
            rem = n - first
            if rem > 0:
                self._buf[0:rem] = frames[first:]
            self._write_pos = (self._write_pos + n) % self.capacity
            self._total_written += n

            new_avail = self._available + n
            if new_avail > self.capacity:
                dropped = new_avail - self.capacity
                self._read_pos = (self._read_pos + dropped) % self.capacity
                self._available = self.capacity
                self._overruns += 1
            else:
                self._available = new_avail

    def read(self, n_frames: int) -> np.ndarray:
        """Pop n_frames stereo samples; pads trailing zeros on underrun."""
        out = np.zeros((n_frames, self.channels), dtype=np.float32)
        with self._lock:
            if self._available < n_frames:
                self._underruns += 1
                to_read = self._available
            else:
                to_read = n_frames

            if to_read > 0:
                first = min(to_read, self.capacity - self._read_pos)
                out[:first] = self._buf[self._read_pos : self._read_pos + first]
                rem = to_read - first
                if rem > 0:
                    out[first:to_read] = self._buf[0:rem]
                self._read_pos = (self._read_pos + to_read) % self.capacity
                self._available -= to_read
        return out

    def peek_latest(self, n_frames: int) -> np.ndarray:
        """Return the most recent n_frames written (does NOT advance read pointer)."""
        if n_frames > self.capacity:
            raise ValueError(f"peek_latest({n_frames}) exceeds capacity ({self.capacity})")
        out = np.zeros((n_frames, self.channels), dtype=np.float32)
        with self._lock:
            start = (self._write_pos - n_frames) % self.capacity
            first = min(n_frames, self.capacity - start)
            out[:first] = self._buf[start : start + first]
            rem = n_frames - first
            if rem > 0:
                out[first:] = self._buf[0:rem]
        return out

    def peek_ending_at(self, end_total_pos: int, n_frames: int) -> np.ndarray:
        """Return exact timeline slice [end_total_pos - n_frames, end_total_pos).

        Guarantees sample-accurate alignment across OLA hops regardless of audio callback block size.
        """
        if n_frames > self.capacity:
            raise ValueError(f"peek_ending_at({n_frames}) exceeds capacity ({self.capacity})")
        out = np.zeros((n_frames, self.channels), dtype=np.float32)
        with self._lock:
            lag = self._total_written - end_total_pos
            if lag < 0:
                lag = 0
            if lag + n_frames > self.capacity:
                # Requested slice was partially overwritten; clamp to oldest intact window
                lag = max(0, self.capacity - n_frames)
            end_idx = (self._write_pos - lag) % self.capacity
            start_idx = (end_idx - n_frames) % self.capacity
            first = min(n_frames, self.capacity - start_idx)
            out[:first] = self._buf[start_idx : start_idx + first]
            rem = n_frames - first
            if rem > 0:
                out[first:] = self._buf[0:rem]
        return out


class MultiStemRingBuffer:
    """Thread-safe FIFO ring buffer for separated stems shaped (N, S, 2)."""

    def __init__(self, capacity: int, num_stems: int = 4, channels: int = 2) -> None:
        self.capacity = int(capacity)
        self.num_stems = int(num_stems)
        self.channels = int(channels)
        self._buf = np.zeros((self.capacity, self.num_stems, self.channels), dtype=np.float32)
        self._write_pos = 0
        self._read_pos = 0
        self._available = 0
        self._overruns = 0
        self._underruns = 0
        self._lock = threading.Lock()

    @property
    def available(self) -> int:
        with self._lock:
            return self._available

    @property
    def overruns(self) -> int:
        with self._lock:
            return self._overruns

    @property
    def underruns(self) -> int:
        with self._lock:
            return self._underruns

    def clear(self) -> None:
        with self._lock:
            self._buf.fill(0.0)
            self._write_pos = 0
            self._read_pos = 0
            self._available = 0

    def write(self, frames: np.ndarray) -> None:
        """Append multi-stem frames shaped (N, S, 2)."""
        n = frames.shape[0]
        if n == 0:
            return
        if n >= self.capacity:
            frames = frames[-self.capacity :]
            n = self.capacity

        with self._lock:
            first = min(n, self.capacity - self._write_pos)
            self._buf[self._write_pos : self._write_pos + first] = frames[:first]
            rem = n - first
            if rem > 0:
                self._buf[0:rem] = frames[first:]
            self._write_pos = (self._write_pos + n) % self.capacity

            new_avail = self._available + n
            if new_avail > self.capacity:
                dropped = new_avail - self.capacity
                self._read_pos = (self._read_pos + dropped) % self.capacity
                self._available = self.capacity
                self._overruns += 1
            else:
                self._available = new_avail

    def read(self, n_frames: int) -> tuple[np.ndarray, bool]:
        """Pop n_frames of shape (n_frames, S, 2). Returns (chunk, had_underrun)."""
        out = np.zeros((n_frames, self.num_stems, self.channels), dtype=np.float32)
        underrun = False
        with self._lock:
            if self._available < n_frames:
                self._underruns += 1
                underrun = True
                to_read = self._available
            else:
                to_read = n_frames

            if to_read > 0:
                first = min(to_read, self.capacity - self._read_pos)
                out[:first] = self._buf[self._read_pos : self._read_pos + first]
                rem = to_read - first
                if rem > 0:
                    out[first:to_read] = self._buf[0:rem]
                self._read_pos = (self._read_pos + to_read) % self.capacity
                self._available -= to_read
        return out, underrun
