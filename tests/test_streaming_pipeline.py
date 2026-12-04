"""Automated verification tests for FocusStage ring buffers, mixer, residual reconstruction, and OLA."""

from __future__ import annotations

import numpy as np

from focus_stage.mixer import RealtimeStemMixer
from focus_stage.ring_buffer import MultiStemRingBuffer, StereoRingBuffer
from focus_stage.separator import StreamingConfig, StreamingDemucsSeparator


def test_ring_buffers_and_exact_cursor() -> None:
    rb = StereoRingBuffer(capacity=100, channels=2)
    # Write irregular block sizes (simulating 960/1045 WASAPI chunks)
    full_sig = np.arange(240, dtype=np.float32).reshape(120, 2)
    pos = 0
    for blk in (17, 23, 19, 31, 30):
        rb.write(full_sig[pos : pos + blk])
        pos += blk

    assert rb.total_written == 120
    # Ask for exact historical slice [80, 110) even though total_written is 120 (10 samples ahead!)
    exact = rb.peek_ending_at(110, 30)
    assert np.allclose(exact, full_sig[80:110]), "peek_ending_at drifted from exact timeline!"

    mrb = MultiStemRingBuffer(capacity=50, num_stems=5, channels=2)
    chunk = np.ones((30, 5, 2), dtype=np.float32) * 0.5
    mrb.write(chunk)
    read_chunk, underrun = mrb.read(30)
    assert not underrun
    assert np.allclose(read_chunk, chunk)
    _, underrun2 = mrb.read(10)
    assert underrun2
    print("[PASS] ring_buffers_and_exact_cursor")


def test_mixer_smooth_and_lossless_residual() -> None:
    sr = 48000
    mixer = RealtimeStemMixer(samplerate=sr, smooth_ms=18.0)
    n = 960
    t = np.arange(n * 4, dtype=np.float32) / sr
    stems = np.zeros((n * 4, 5, 2), dtype=np.float32)
    stems[:, 2, :] = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)[:, None]
    stems[:, 3, :] = 0.50
    stems[:, 4, :] = 0.05 * np.cos(2.0 * np.pi * 1200.0 * t)[:, None]  # residual
    bypass = np.zeros((n * 4, 2), dtype=np.float32)

    # Preset 1: lossless sum including residual
    out0 = mixer.mix_block(stems[0:n], bypass[0:n])
    expected0 = np.sum(stems[0:n], axis=1)
    assert np.max(np.abs(out0 - expected0)) < 1e-5, "Preset 1 did not reconstruct exact original!"

    # Slam vocals to 0 (Preset 6: Pure Accompaniment KTV) -> click-free smooth ramp
    mixer.apply_preset("6")
    out_blocks = [out0]
    for k in range(1, 4):
        out_blocks.append(mixer.mix_block(stems[k * n : (k + 1) * n], bypass[k * n : (k + 1) * n]))

    full = np.concatenate(out_blocks, axis=0)
    max_sample_diff = float(np.max(np.abs(np.diff(full[:, 0]))))
    assert max_sample_diff < 0.035, f"Detected click/step discontinuity: {max_sample_diff:.4f}"
    # After 60ms, vocal residual < 4%, sine (0.25) + residual (0.05) <= 0.30 + 0.02 = 0.32
    assert np.max(np.abs(full[-120:])) < 0.33
    print(f"[PASS] mixer_smooth_and_lossless_residual (max_step={max_sample_diff:.5f})")


def test_streaming_ola_lossless_continuity() -> None:
    cfg = StreamingConfig(
        model_name="htdemucs_pro",
        hop_sec=0.50,
        lookahead_sec=0.55,
        fade_sec=0.20,
        precision="fp16",
    )
    sep = StreamingDemucsSeparator(cfg)
    sep.warmup(runs=1)
    sr = sep.samplerate
    dur = 3.5
    t = np.arange(int(round(dur * sr)), dtype=np.float32) / sr
    sig = (
        0.25 * np.sin(2 * np.pi * 110 * t)
        + 0.20 * np.sin(2 * np.pi * 330 * t)
        + 0.20 * np.sin(2 * np.pi * 660 * t)
    ).astype(np.float32)
    stereo = np.stack([sig, sig * 0.9], axis=-1)

    win = sep.window_samples
    hop = sep.hop_samples
    padded = np.concatenate([np.zeros((win, 2), dtype=np.float32), stereo], axis=0)

    chunks = []
    times = []
    for end in range(win, padded.shape[0] + 1, hop):
        emitted, ms = sep.process_window(padded[end - win : end])
        assert emitted.shape == (hop, 5, 2)
        assert np.all(np.isfinite(emitted))
        chunks.append(emitted)
        times.append(ms)

    full = np.concatenate(chunks, axis=0)  # (T, 5, 2)
    # Sum of all 5 channels (4 stems + residual) must equal original audio with near-zero error!
    reconstructed = np.sum(full, axis=1)
    offset = win - sep.lookahead_samples - sep.fade_samples - hop
    # Compare steady-state interior (skip very first hop fade-in)
    ref_slice = padded[offset + hop : offset + full.shape[0]]
    rec_slice = reconstructed[hop : hop + ref_slice.shape[0]]
    max_err = float(np.max(np.abs(rec_slice - ref_slice)))
    assert max_err < 1e-4, f"Lossless reconstruction error too high: {max_err:.6f}"

    print(
        f"[PASS] streaming_ola_lossless_continuity (htdemucs_pro, frames={len(chunks)}, "
        f"avg_infer={np.mean(times):.1f}ms, lossless_err={max_err:.7f})"
    )


if __name__ == "__main__":
    test_ring_buffers_and_exact_cursor()
    test_mixer_smooth_and_lossless_residual()
    test_streaming_ola_lossless_continuity()
    print("ALL TESTS PASSED!")
