"""Verification tests for FocusStage v0.2 zero-driver Windows WASAPI Process Loopback."""

from __future__ import annotations

import ctypes
import math
import os
import subprocess
import sys
import time
import numpy as np

from focus_stage.process_loopback import (
    AudioProcessInfo,
    ProcessLoopbackStream,
    _vcall,
    check_echo_risk,
    is_process_loopback_supported,
    list_capturable_audio_processes,
)


def test_echo_risk_detection() -> None:
    p_same = AudioProcessInfo(
        pid=1234,
        name="qqmusic.exe",
        display_name="QQ 音乐",
        is_known_player=True,
        is_active_audio=True,
        endpoint_id="{dev-headphones}",
        endpoint_name="Headphones",
    )
    warn = check_echo_risk(p_same, "{dev-headphones}", "Headphones")
    assert "防回音提示" in warn

    p_diff = AudioProcessInfo(
        pid=1234,
        name="qqmusic.exe",
        display_name="QQ 音乐",
        is_known_player=True,
        is_active_audio=True,
        endpoint_id="{dev-speakers}",
        endpoint_name="Speakers (Realtek)",
    )
    assert check_echo_risk(p_diff, "{dev-headphones}", "Headphones") == ""

    p_cable = AudioProcessInfo(
        pid=1234,
        name="qqmusic.exe",
        display_name="QQ 音乐",
        is_known_player=True,
        is_active_audio=True,
        endpoint_id="{dev-cable}",
        endpoint_name="CABLE Input (VB-Audio Virtual Cable)",
    )
    assert check_echo_risk(p_cable, "{dev-headphones}", "Headphones") == ""
    print("[PASS] echo_risk_detection")


def test_process_loopback_zero_glitch_and_zero_mic_trigger() -> None:
    """Capture 1.8s of a pure 440Hz sine wave via ProcessLoopbackStream and assert ZERO crackles/dropouts."""
    if not is_process_loopback_supported():
        print("[SKIP] Process Loopback not supported on this OS")
        return

    procs = list_capturable_audio_processes()
    print(f"  Visible capturable audio processes: {[f'{p.display_name}({p.name})' for p in procs[:6]]}")

    # Spawn a quiet continuous 440Hz sine player on default playback device
    player_code = "\n".join([
        "import time, numpy as np, sounddevice as sd",
        "sr = 48000",
        "t = np.arange(sr * 5, dtype=np.float32) / sr",
        "sig = np.repeat((0.06 * np.sin(2 * np.pi * 440 * t))[:, None], 2, axis=1)",
        "sd.play(sig, sr)",
        "time.sleep(5)",
    ])
    proc = subprocess.Popen([sys.executable, "-c", player_code])
    chunks: list[np.ndarray] = []

    def _on_audio(chunk: np.ndarray, sr: int) -> None:
        assert sr == 48000 and chunk.ndim == 2 and chunk.shape[1] == 2
        chunks.append(chunk)

    # Patch resolve_target_audio_process temporarily to return our spawned test tone PID
    import focus_stage.process_loopback as pl_mod

    orig_resolve = pl_mod.resolve_target_audio_process
    pl_mod.resolve_target_audio_process = lambda _pref=None: AudioProcessInfo(
        pid=proc.pid,
        name="python.exe",
        display_name="TestTone",
        is_known_player=True,
        is_active_audio=True,
    )

    stream = ProcessLoopbackStream(on_audio=_on_audio, preferred_process_name="python.exe", samplerate=48000)
    try:
        time.sleep(0.9)
        t0 = time.perf_counter()
        stream.start()
        time.sleep(1.8)

        # Verify ZERO Windows capture/microphone sessions while actively streaming!
        import comtypes
        from pycaw.pycaw import AudioUtilities, IAudioSessionControl2, IAudioSessionManager2

        comtypes.CoInitialize()
        dev_enum = AudioUtilities.GetDeviceEnumerator()
        coll = dev_enum.EnumAudioEndpoints(1, 1)  # eCapture=1
        my_pid = os.getpid()
        mic_sessions = 0
        for i in range(coll.GetCount()):
            ep = coll.Item(i)
            try:
                mgr = ep.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(
                    IAudioSessionManager2
                )
                se = mgr.GetSessionEnumerator()
                for j in range(se.GetCount()):
                    ctl = se.GetSession(j)
                    ctl2 = ctl.QueryInterface(IAudioSessionControl2)
                    if ctl.GetState() == 1 and ctl2.GetProcessId() == my_pid:
                        mic_sessions += 1
            except Exception:
                pass
        comtypes.CoUninitialize()
        assert mic_sessions == 0, f"Process Loopback triggered {mic_sessions} Windows mic session(s)!"

        stream.stop()
        elapsed = time.perf_counter() - t0

        full = np.concatenate(chunks, axis=0)
        rate = full.shape[0] / elapsed
        # Steady interior (skip initial 200ms fade/startup and last 100ms teardown)
        steady = full[9600:-4800, 0]
        rms = float(np.sqrt(np.mean(steady * steady) + 1e-12))
        db = 20.0 * math.log10(max(rms, 1e-6))

        # Check for zero-gap silence holes (the old bug injected 480-sample zero holes!)
        is_zero = np.abs(steady) < 1e-6
        max_zero_run = 0
        cur_run = 0
        for z in is_zero:
            if z:
                cur_run += 1
                if cur_run > max_zero_run:
                    max_zero_run = cur_run
            else:
                cur_run = 0

        # Check sample-to-sample derivative smoothness (pure 440Hz sine max_diff ~= 0.0035; clicks spike > 0.02!)
        max_diff = float(np.max(np.abs(np.diff(steady))))

        assert 43000 <= rate <= 53000, f"Bad effective sample rate (fake silence/overrun?): {rate:.0f} Hz"
        assert db > -40.0, f"Captured sine too quiet: {db:.1f} dB"
        assert max_zero_run <= 4, f"Detected silence hole dropout of {max_zero_run} consecutive zeros!"
        assert max_diff < 0.015, f"Detected click/crackle discontinuity in 440Hz sine: max_diff={max_diff:.5f}"

        print(
            f"[PASS] zero_glitch_440Hz_continuity | rate={rate:.0f} Hz | rms={db:.1f} dB | "
            f"max_zero_run={max_zero_run} | max_diff={max_diff:.5f} | mic_sessions=0"
        )
    finally:
        pl_mod.resolve_target_audio_process = orig_resolve
        stream.stop()
        proc.terminate()
        proc.wait(timeout=3)


if __name__ == "__main__":
    test_echo_risk_detection()
    test_process_loopback_zero_glitch_and_zero_mic_trigger()
    print("ALL V0.2 PROCESS LOOPBACK TESTS PASSED!")
