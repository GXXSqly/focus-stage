"""Verification tests for FocusStage Phase 2 DSP, 20ms vocal ducking, focus & voice monitors."""

from __future__ import annotations

import time
import numpy as np

from focus_stage.audio_devices import get_live_default_output_endpoint, refresh_audio_devices
from focus_stage.dsp import MidnightEarCareProcessor, VocalDistanceProcessor
from focus_stage.focus_monitor import FocusMonitor
from focus_stage.mixer import RealtimeStemMixer
from focus_stage.voice_monitor import VoiceActivityMonitor, find_safe_builtin_mic


def test_phase2_dsp_speed_and_quality() -> None:
    sr = 44100
    n = 960  # ~21.8ms block
    t = np.arange(n * 20, dtype=np.float32) / sr
    vocal = np.stack([0.35 * np.sin(2 * np.pi * 440 * t), 0.35 * np.sin(2 * np.pi * 445 * t)], axis=-1)

    vdp = VocalDistanceProcessor(samplerate=sr)
    mid = MidnightEarCareProcessor(samplerate=sr)

    t0 = time.perf_counter()
    outs = []
    for k in range(20):
        blk = vocal[k * n : (k + 1) * n]
        y = vdp.process(blk, focus_amount=0.85)
        y = mid.process(y, amount=0.85)
        assert np.all(np.isfinite(y))
        outs.append(y)
    ms_per_block = ((time.perf_counter() - t0) * 1000.0) / 20.0
    assert ms_per_block < 3.0, f"DSP too slow for real-time callback: {ms_per_block:.2f}ms/block"

    # Verify hall reverb actually produces a decaying stereo tail after vocal stops
    tail = vdp.process(np.zeros((n, 2), dtype=np.float32), focus_amount=0.85)
    tail_rms = float(np.sqrt(np.mean(tail * tail)))
    assert tail_rms > 1e-4, "Hall reverb produced no audible tail!"
    print(f"[PASS] phase2_dsp_speed_and_quality ({ms_per_block:.3f} ms/block, tail_rms={tail_rms:.4f})")


def test_20ms_vocal_only_ducking() -> None:
    sr = 44100
    n = 882  # exact 20ms block
    mixer = RealtimeStemMixer(samplerate=sr)
    mixer.apply_preset("3")  # Voice ducking mode

    t = np.arange(n * 6, dtype=np.float32) / sr
    accomp = 0.25 * np.sin(2 * np.pi * 220 * t)[:, None]
    vocals = 0.40 * np.sin(2 * np.pi * 660 * t)[:, None]
    stems = np.zeros((n * 6, 5, 2), dtype=np.float32)
    stems[:, 2, :] = accomp
    stems[:, 3, :] = vocals
    bypass = np.zeros((n * 6, 2), dtype=np.float32)

    # Block 0: normal
    _ = mixer.mix_block(stems[0:n], bypass[0:n], vocal_duck_target=1.0)
    # Block 1 & 2: someone speaks! -> vocal_duck_target = 0.05
    y1 = mixer.mix_block(stems[n : 2 * n], bypass[n : 2 * n], vocal_duck_target=0.05)
    y2 = mixer.mix_block(stems[2 * n : 3 * n], bypass[2 * n : 3 * n], vocal_duck_target=0.05)

    # After 20ms (end of block 1), duck_gain should drop from 1.0 to ~0.32 (nearly -10 dB in 20ms!)
    # After 40ms (end of block 2), duck_gain should be < 0.14!
    snap = mixer.snapshot()
    assert snap["duck_gain"] < 0.16, f"Ducking too slow: {snap['duck_gain']:.3f}"

    # Verify accompaniment component is 100% untouched (test with zero vocals)
    stems_no_voc = stems.copy()
    stems_no_voc[:, 3, :] = 0.0
    m2 = RealtimeStemMixer(samplerate=sr)
    m2.apply_preset("3")
    y_acc = m2.mix_block(stems_no_voc[0:n], bypass[0:n], vocal_duck_target=0.05)
    assert np.max(np.abs(y_acc - stems_no_voc[0:n, 2, :])) < 1e-5, "Accompaniment was altered during vocal ducking!"
    print(f"[PASS] 20ms_vocal_only_ducking (40ms duck_gain={snap['duck_gain']:.3f}, accomp_untouched=True)")


def test_live_monitors() -> None:
    mic = find_safe_builtin_mic()
    print(f"  Safe built-in mic detected: {mic.name if mic else 'None'}")
    if mic is not None:
        assert "cable" not in mic.name.lower(), "Accidentally picked VB-Cable as mic!"
        assert "freebuds" not in mic.name.lower(), "Accidentally picked Bluetooth mic!"

    # Privacy check 1: FocusMonitor with read_browser_titles=False reads zero window titles
    fm = FocusMonitor(read_browser_titles=False)
    fm.set_mode("auto")
    fm.start()

    # Privacy check 2: Lazy mic open! Must remain CLOSED when voice ducking is disabled
    vm = VoiceActivityMonitor()
    vm.set_enabled(False)
    vm.start()
    assert vm.is_mic_open() is False, "Mic must NOT be opened when voice mode is disabled!"

    # Enable voice mode -> opens mic lazily; disable -> closes immediately
    vm.set_enabled(True)
    if mic is not None:
        assert vm.is_mic_open() is True, "Mic should open lazily when voice mode is enabled!"
    time.sleep(0.8)
    fs = fm.snapshot()
    vs = vm.snapshot()
    assert fs.window_title == "", f"Window title should stay empty when read_browser_titles=False, got {fs.window_title!r}"

    vm.set_enabled(False)
    assert vm.is_mic_open() is False, "Mic must close immediately when leaving voice mode!"

    # Privacy check 3: mic_vad_enabled=False keeps mic closed even in voice mode
    vm.set_mic_vad_enabled(False)
    vm.set_enabled(True)
    assert vm.is_mic_open() is False, "Mic must remain closed when mic_vad_enabled=False!"

    fm.stop()
    vm.stop()

    # Bluetooth auto-recovery helpers check
    dev_id, dev_name = get_live_default_output_endpoint()
    refresh_audio_devices()

    assert vs.last_error == "", f"VoiceMonitor error: {vs.last_error}"
    print(
        f"[PASS] live_monitors + privacy_lazy_mic + bt_refresh | fg_app={fs.app_name!r} | "
        f"mic={vs.mic_device_name!r} | live_default={dev_name!r}"
    )


if __name__ == "__main__":
    test_phase2_dsp_speed_and_quality()
    test_20ms_vocal_only_ducking()
    test_live_monitors()
    print("ALL PHASE 2 TESTS PASSED!")
