"""Verification tests for FocusStage Phase 2 DSP, 20ms vocal ducking, focus & voice monitors."""

from __future__ import annotations

import time
import numpy as np

from focus_stage.audio_devices import get_live_default_output_endpoint, refresh_audio_devices
from focus_stage.dsp import MidnightEarCareProcessor, VocalDistanceProcessor
from focus_stage.focus_monitor import FocusMonitor, classify_cognitive_context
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

    # Privacy check 2: Default 'call_only' mode MUST keep mic CLOSED even in Dual/Voice mode when NOT in a call!
    vm = VoiceActivityMonitor(mic_vad_mode="call_only")
    vm.set_enabled(True)
    vm.start()
    time.sleep(0.25)  # Allow initial background session poll to settle before simulating a call
    assert vm.is_mic_open() is False, "In default 'call_only' mode, mic MUST stay closed when not in a voice call!"

    # Simulate joining Tencent Meeting (active capture session) -> mic opens automatically; hang up -> closes!
    vm.set_call_active_for_test(True, "wemeetapp.exe")
    if mic is not None:
        assert vm.is_mic_open() is True, "Mic should open when a real voice call starts in 'call_only' mode!"
    time.sleep(0.5)
    fs = fm.snapshot()
    vs = vm.snapshot()
    assert fs.window_title == "", f"Window title should stay empty when read_browser_titles=False, got {fs.window_title!r}"

    vm.set_call_active_for_test(False, "")
    assert vm.is_mic_open() is False, "Mic must close immediately when the voice call ends!"

    # Privacy check 3: 'off' mode keeps mic closed even during a call; 'always' opens in voice mode and closes on exit
    vm.set_mic_vad_mode("off")
    vm.set_call_active_for_test(True, "wemeetapp.exe")
    assert vm.is_mic_open() is False, "Mic must remain closed in 'off' mode even during a call!"

    vm.set_mic_vad_mode("always")
    vm.set_call_active_for_test(False, "")
    if mic is not None:
        assert vm.is_mic_open() is True, "Mic should open in 'always' mode when voice mode is enabled!"
    vm.set_enabled(False)
    assert vm.is_mic_open() is False, "Mic must close immediately when leaving voice mode!"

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


def test_4d_continuous_flow_and_anti_false_ducking() -> None:
    # 1) Content cognitive tier separation
    w_write, _ = classify_cognitive_context("winword.exe", "")
    w_code, _ = classify_cognitive_context("code.exe", "")
    w_pdf, _ = classify_cognitive_context("acrobat.exe", "")
    w_excel, _ = classify_cognitive_context("excel.exe", "")
    w_chat, _ = classify_cognitive_context("qq.exe", "")
    assert w_write >= w_code > w_pdf > w_excel > w_chat == 0.0

    # Browser tiers
    b_doc, _ = classify_cognitive_context("msedge.exe", "Overleaf - My Paper", read_titles=True)
    b_arxiv, _ = classify_cognitive_context("msedge.exe", "2401.12345 arXiv paper", read_titles=True)
    b_bili, _ = classify_cognitive_context("msedge.exe", "哔哩哔哩 Bilibili", read_titles=True)
    assert b_doc > b_arxiv > b_bili == 0.0

    # 2) Continuous flow curve: gentle (~90s default) vs fast (~25s) + fragmentation damping
    fm_fast = FocusMonitor(pace="fast")
    fm_gentle = FocusMonitor(pace="gentle")
    fast_vals = []
    gentle_vals = []
    for _ in range(90):
        _, tf = fm_fast.step_model(1.0, content_weight=0.92, activity_intensity=0.85, idle_sec=1.0, switches_30s=1, away_sec=0.0, pace="fast")
        _, tg = fm_gentle.step_model(1.0, content_weight=0.92, activity_intensity=0.85, idle_sec=1.0, switches_30s=1, away_sec=0.0, pace="gentle")
        fast_vals.append(tf)
        gentle_vals.append(tg)

    assert fast_vals[4] < fast_vals[19] < fast_vals[44]
    assert fast_vals[24] > gentle_vals[24] + 0.12
    assert gentle_vals[89] > gentle_vals[24] + 0.12

    # Fragmentation penalty (rapid alt-tabbing 10 times in 30s)
    _, t_steady = fm_fast.step_model(0.1, content_weight=0.92, activity_intensity=0.85, idle_sec=1.0, switches_30s=1, away_sec=0.0, pace="fast")
    _, t_frag = fm_fast.step_model(0.1, content_weight=0.92, activity_intensity=0.85, idle_sec=1.0, switches_30s=10, away_sec=0.0, pace="fast")
    assert t_frag < t_steady * 0.70

    # 3) Anti-false-ducking: brief keyboard click impulse MUST NOT trigger mic ducking, sustained speech MUST!
    from scipy.signal import butter
    vm = VoiceActivityMonitor()
    vm.set_enabled(True)
    sr = 48000
    b, a = butter(2, [250.0 / (0.5 * sr), 3400.0 / (0.5 * sr)], btype="bandpass")
    vm._bp_b = b.astype(np.float32)
    vm._bp_a = a.astype(np.float32)
    vm._bp_z = np.zeros(max(len(a), len(b)) - 1, dtype=np.float32)
    frame_n = 720  # 15ms

    # Simulate sharp keyboard clack (1ms spike -> high crest factor) for 5 frames
    click = np.zeros((frame_n, 1), dtype=np.float32)
    click[100:112, 0] = 0.25
    for _ in range(5):
        vm._mic_callback(click, frame_n, None, None)
    assert vm.snapshot().mic_speaking is False, "Keyboard clack falsely triggered vocal ducking!"

    # Simulate real sustained human speech (500Hz vowel over 6 frames = 90ms)
    t_f = np.arange(frame_n, dtype=np.float32) / sr
    speech = (0.08 * np.sin(2 * np.pi * 520 * t_f))[:, None].astype(np.float32)
    for _ in range(6):
        vm._mic_callback(speech, frame_n, None, None)
    assert vm.snapshot().mic_speaking is True, "Real sustained speech failed to trigger vocal ducking!"

    # 4) VocalDistanceProcessor at 60% push-back keeps ballad vocal clearly audible (never vanishes!)
    vdp = VocalDistanceProcessor(samplerate=44100)
    t_v = np.arange(4410, dtype=np.float32) / 44100
    ballad = np.stack([0.15 * np.sin(2 * np.pi * 650 * t_v), 0.15 * np.sin(2 * np.pi * 650 * t_v)], axis=-1).astype(np.float32)
    out60 = vdp.process(ballad, focus_amount=0.60)
    ratio60 = float(np.sqrt(np.mean(out60 * out60)) / np.sqrt(np.mean(ballad * ballad)))
    assert ratio60 > 0.45, f"Vocals too quiet/swallowed at 60% focus: ratio={ratio60:.3f}"

    print(
        f"[PASS] 4d_flow_and_anti_false_ducking | gentle@25s/90s={gentle_vals[24]*80:.0f}%/{gentle_vals[89]*80:.0f}% | "
        f"click_rejected=True | speech_triggered=True | ballad@60%_ratio={ratio60:.2f}"
    )


def test_headphone_swap_detection() -> None:
    """Verify safe endpoint filtering, live Core Audio enumeration, and prefer_recent_name selection."""
    from focus_stage.audio_devices import (
        find_preferred_playback_device,
        get_live_active_output_endpoints,
        is_safe_playback_endpoint_name,
    )

    assert not is_safe_playback_endpoint_name("CABLE Input (VB-Audio Virtual Cable)")
    assert not is_safe_playback_endpoint_name("CABLE In 16ch (VB-Audio Virtual Cable)")
    assert not is_safe_playback_endpoint_name("Headset (Bluetooth Hands-Free AG Audio)")
    assert not is_safe_playback_endpoint_name("耳机 (免提)")
    assert is_safe_playback_endpoint_name("Bluetooth Stereo Headphones")
    assert is_safe_playback_endpoint_name("Speakers (Realtek(R) Audio)")

    active = get_live_active_output_endpoints()
    safe = [(eid, ename) for eid, ename in active if is_safe_playback_endpoint_name(ename)]
    assert len(safe) >= 1, f"Expected at least 1 active safe playback endpoint, got: {active}"

    # Verify prefer_recent_name selects a matching active safe device directly
    sample_name = safe[0][1]
    picked = find_preferred_playback_device(prefer_recent_name=sample_name)
    assert picked is not None, "find_preferred_playback_device returned None"
    assert sample_name.lower() in picked.name.lower() or picked.name.lower() in sample_name.lower(), (
        f"Expected picked device to match '{sample_name}', got '{picked.name}'"
    )
    print(f"[PASS] headphone_swap_detection | safe_endpoints={len(safe)} | picked='{picked.name}'")


def test_v04_coaxial_bridge_and_asrc() -> None:
    """Verify 20ms Mid-Side vocal wake bridge, idle_kind rules, and cubic-Hermite ASRC continuity."""
    import math
    from focus_stage.engine import _resample_stems_cubic

    # 1) Mixer idle_kind + auto-sleep eligibility
    mx = RealtimeStemMixer(samplerate=48000)
    mx.apply_preset("1")
    assert mx.idle_kind() == "original" and not mx.is_auto_sleep_preset()
    mx.set_stem_gains(vocals=0.5)
    assert mx.idle_kind() == "active"
    mx.apply_preset("4")
    assert mx.idle_kind() == "active" and mx.is_auto_sleep_preset()
    mx.set_bypass(True)
    assert mx.idle_kind() == "bypass" and not mx.is_auto_sleep_preset()

    # 2) 20ms Mid-Side vocal wake bridge (ducks center vocal >12 dB while keeping bass & stereo side)
    mx.apply_preset("4")
    n = 960
    tt = np.arange(n, dtype=np.float32) / 48000.0
    stems_v = np.zeros((n, 5, 2), dtype=np.float32)
    stems_v[:, 2, 0] = 0.20 * np.sin(2 * np.pi * 650.0 * tt)
    stems_v[:, 2, 1] = stems_v[:, 2, 0]
    for _ in range(4):
        out_v = mx.mix_block(stems_v, stems_v[:, 2, :], vocal_duck_target=0.05, bridge_vocal_duck=True)
    voc_db = 20.0 * math.log10(float(np.sqrt(np.mean(out_v**2))) / float(np.sqrt(np.mean(stems_v[:, 2, :]**2))))

    stems_s = np.zeros((n, 5, 2), dtype=np.float32)
    stems_s[:, 2, 0] = 0.20 * np.sin(2 * np.pi * 1200.0 * tt)
    stems_s[:, 2, 1] = -stems_s[:, 2, 0]
    out_s = mx.mix_block(stems_s, stems_s[:, 2, :], vocal_duck_target=0.05, bridge_vocal_duck=True)
    side_ratio = float(np.sqrt(np.mean(out_s**2))) / float(np.sqrt(np.mean(stems_s[:, 2, :]**2)))
    assert voc_db < -12.0, f"Mid-Side vocal bridge too weak: {voc_db:.1f} dB"
    assert abs(side_ratio - 1.0) < 0.02, f"Stereo side altered by vocal bridge: {side_ratio:.3f}"

    # 3) Cubic-Hermite ASRC boundary continuity (+0.25% micro-stretch across 5 hops)
    hop = 4800
    t_all = np.arange(hop * 5, dtype=np.float64) / 48000.0
    sine = np.sin(2 * np.pi * 440.0 * t_all).astype(np.float32)
    chunks = []
    prev = None
    for k in range(5):
        blk = np.zeros((hop, 5, 2), dtype=np.float32)
        blk[:, 2, 0] = sine[k * hop : (k + 1) * hop]
        blk[:, 2, 1] = blk[:, 2, 0]
        chunks.append(_resample_stems_cubic(blk, hop + 12, prev_tail=prev)[:, 2, 0])
        prev = blk[-1:]
    max_diff = float(np.max(np.abs(np.diff(np.concatenate(chunks)))))
    assert max_diff < 0.062, f"Cubic ASRC boundary click detected: max_diff={max_diff:.5f}"
    print(f"[PASS] v04_coaxial_bridge_and_asrc | bridge={voc_db:.1f} dB | side={side_ratio:.3f} | asrc_diff={max_diff:.5f}")


if __name__ == "__main__":
    test_phase2_dsp_speed_and_quality()
    test_20ms_vocal_only_ducking()
    test_4d_continuous_flow_and_anti_false_ducking()
    test_headphone_swap_detection()
    test_v04_coaxial_bridge_and_asrc()
    test_live_monitors()
    print("ALL PHASE 2 TESTS PASSED!")
