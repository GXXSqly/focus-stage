"""Zero-driver Windows 10/11 native WASAPI Process Loopback capture (v0.2).

Uses pure-Python ctypes + COM ActivateAudioInterfaceAsync("VAD\\Process_Loopback")
with PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE:
- Captures audio ONLY from the target music player process tree (e.g. QQMusic, NetEase, Spotify, Browser).
- Requires ZERO third-party virtual audio cable drivers (no VB-Cable needed!).
- Does NOT open any Windows recording/microphone endpoint, so Windows taskbar shows NO microphone icon!
- Includes live echo-risk detection when target player shares the same unmuted output endpoint.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
import sys
import threading
import time
import uuid
from typing import Callable, Optional

import numpy as np
import psutil


# Known desktop music & media players in priority order: executable (lowercase) -> display label
KNOWN_PLAYER_LABELS: dict[str, str] = {
    "qqmusic.exe": "QQ 音乐",
    "cloudmusic.exe": "网易云音乐",
    "spotify.exe": "Spotify",
    "applemusic.exe": "Apple Music",
    "kugou.exe": "酷狗音乐",
    "kwmusic.exe": "酷我音乐",
    "foobar2000.exe": "foobar2000",
    "musicbee.exe": "MusicBee",
    "yesplaymusic.exe": "YesPlayMusic",
    "lx-music-desktop.exe": "洛雪音乐",
    "potplayermini64.exe": "PotPlayer",
    "vlc.exe": "VLC",
    "msedge.exe": "Edge 浏览器",
    "chrome.exe": "Chrome 浏览器",
    "firefox.exe": "Firefox 浏览器",
    "brave.exe": "Brave 浏览器",
}

KNOWN_PLAYER_PRIORITY: tuple[str, ...] = tuple(KNOWN_PLAYER_LABELS.keys())

# Voice/meeting apps that should never be auto-selected as the music player
_EXCLUDED_AUTO_PROCESSES: frozenset[str] = frozenset(
    {
        "wemeetapp.exe",
        "wemeet.exe",
        "qq.exe",
        "weixin.exe",
        "wechat.exe",
        "discord.exe",
        "kook.exe",
        "zoom.exe",
        "teams.exe",
        "ms-teams.exe",
        "feishu.exe",
        "dingtalk.exe",
        "python.exe",
        "pythonw.exe",
    }
)


@dataclass(frozen=True)
class AudioProcessInfo:
    pid: int
    name: str            # Lowercase executable name, e.g. "qqmusic.exe"
    display_name: str    # Friendly Chinese/English name, e.g. "QQ 音乐"
    is_known_player: bool
    is_active_audio: bool
    endpoint_id: str = ""
    endpoint_name: str = ""


def is_process_loopback_supported() -> bool:
    """Return True on Windows 10 Build 20348+ / Windows 11 where VAD\\Process_Loopback is available."""
    if sys.platform != "win32":
        return False
    try:
        ver = sys.getwindowsversion()
        return ver.major >= 10 and ver.build >= 19041
    except Exception:
        return False


def _root_pid_for_executable(pid: int, exe_lower: str) -> int:
    """Walk up parent processes sharing the same executable name so INCLUDE_TARGET_PROCESS_TREE covers all siblings."""
    cur = pid
    try:
        proc = psutil.Process(pid)
        for _ in range(6):
            parent = proc.parent()
            if parent is None:
                break
            if (parent.name() or "").lower() != exe_lower:
                break
            cur = parent.pid
            proc = parent
    except Exception:
        pass
    return cur


def _query_all_render_sessions() -> list[tuple[int, str, bool, str, str]]:
    """Return [(pid, exe_lower, is_active, endpoint_id, endpoint_name)] across all active render endpoints."""
    if sys.platform != "win32":
        return []
    out: list[tuple[int, str, bool, str, str]] = []
    com_inited = False
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities, IAudioSessionControl2, IAudioSessionManager2

        try:
            comtypes.CoInitialize()
            com_inited = True
        except Exception:
            pass

        dev_enum = AudioUtilities.GetDeviceEnumerator()
        coll = dev_enum.EnumAudioEndpoints(0, 1)  # eRender=0, DEVICE_STATE_ACTIVE=1
        my_pid = os.getpid()

        for i in range(coll.GetCount()):
            ep = coll.Item(i)
            dev = AudioUtilities.CreateDevice(ep)
            ep_id = str(getattr(dev, "id", "") or "")
            ep_name = str(getattr(dev, "FriendlyName", "") or "")
            try:
                mgr = ep.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(
                    IAudioSessionManager2
                )
                se = mgr.GetSessionEnumerator()
                for j in range(se.GetCount()):
                    ctl = se.GetSession(j)
                    ctl2 = ctl.QueryInterface(IAudioSessionControl2)
                    pid = int(ctl2.GetProcessId())
                    if pid <= 0 or pid == my_pid:
                        continue
                    state = int(ctl.GetState())  # 1 == AudioSessionStateActive
                    try:
                        pname = psutil.Process(pid).name().lower()
                    except Exception:
                        continue
                    out.append((pid, pname, state == 1, ep_id, ep_name))
            except Exception:
                continue
    except Exception:
        pass
    finally:
        if com_inited:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass
    return out


def list_capturable_audio_processes() -> list[AudioProcessInfo]:
    """List running music players & processes with active Windows audio sessions."""
    my_pid = os.getpid()
    by_name: dict[str, AudioProcessInfo] = {}

    # 1) Inspect all live Windows render audio sessions first (accurate endpoint & active state!)
    for pid, pname, is_active, ep_id, ep_name in _query_all_render_sessions():
        if pname in _EXCLUDED_AUTO_PROCESSES:
            continue
        root_pid = _root_pid_for_executable(pid, pname)
        is_known = pname in KNOWN_PLAYER_LABELS
        disp = KNOWN_PLAYER_LABELS.get(pname, pname.removesuffix(".exe"))
        prev = by_name.get(pname)
        if prev is None or (is_active and not prev.is_active_audio):
            by_name[pname] = AudioProcessInfo(
                pid=root_pid,
                name=pname,
                display_name=disp,
                is_known_player=is_known,
                is_active_audio=is_active,
                endpoint_id=ep_id,
                endpoint_name=ep_name,
            )

    # 2) Also include any running known music player even if paused / hasn't started playing yet
    for p in psutil.process_iter(["pid", "name"]):
        try:
            pid = int(p.info["pid"])
            pname = (p.info.get("name") or "").lower()
            if pid == my_pid or pname not in KNOWN_PLAYER_LABELS:
                continue
            if pname not in by_name:
                root_pid = _root_pid_for_executable(pid, pname)
                by_name[pname] = AudioProcessInfo(
                    pid=root_pid,
                    name=pname,
                    display_name=KNOWN_PLAYER_LABELS[pname],
                    is_known_player=True,
                    is_active_audio=False,
                )
        except Exception:
            continue

    items = list(by_name.values())

    def _sort_key(item: AudioProcessInfo) -> tuple[int, int, int, str]:
        prio = KNOWN_PLAYER_PRIORITY.index(item.name) if item.name in KNOWN_PLAYER_PRIORITY else 999
        return (
            0 if (item.is_known_player and item.is_active_audio) else 1,
            0 if item.is_known_player else 1,
            prio,
            item.name,
        )

    items.sort(key=_sort_key)
    return items


def resolve_target_audio_process(preferred_name: Optional[str] = None) -> Optional[AudioProcessInfo]:
    """Resolve the best music player process to capture via Process Loopback."""
    candidates = list_capturable_audio_processes()
    if not candidates:
        return None
    if preferred_name:
        want = preferred_name.lower()
        for c in candidates:
            if c.name == want or want in c.name:
                return c
        return None
    # Auto mode: prefer active known music player -> paused known music player -> any active audio app
    for c in candidates:
        if c.is_known_player and c.is_active_audio:
            return c
    for c in candidates:
        if c.is_known_player:
            return c
    for c in candidates:
        if c.is_active_audio:
            return c
    return candidates[0]


def check_echo_risk(target_proc: Optional[AudioProcessInfo], output_endpoint_id: str, output_name: str) -> str:
    """Return a concise Chinese warning if the captured player outputs to the SAME unmuted headphones."""
    if target_proc is None or not target_proc.endpoint_name:
        return ""
    ep_low = target_proc.endpoint_name.lower()
    # Virtual cable sink is always silent to the user -> zero echo risk
    if "cable in" in ep_low or "vb-audio" in ep_low:
        return ""

    same_endpoint = bool(
        (output_endpoint_id and target_proc.endpoint_id and target_proc.endpoint_id == output_endpoint_id)
        or (output_name and (output_name.lower() in ep_low or ep_low in output_name.lower()))
    )
    if same_endpoint:
        return (
            f"防回音提示：{target_proc.display_name} 与 FocusStage 正共用同一输出设备，可能会听到双声叠加。"
            f"请在播放器设置或 Windows 音量合成器里把 {target_proc.display_name} 切到静音的副扬声器（或 CABLE Input）。"
        )
    return ""


# ---- Low-level Windows WASAPI COM structures ----
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


_IID_IUnknown = _GUID.from_str("{00000000-0000-0000-C000-000000000046}")
_IID_IAgileObject = _GUID.from_str("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
_IID_IActivateAudioInterfaceCompletionHandler = _GUID.from_str("{41D949AB-9862-444A-80F6-C261334DA5EB}")
_IID_IAudioClient = _GUID.from_str("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
_IID_IAudioCaptureClient = _GUID.from_str("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")


class _AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(ctypes.Structure):
    _fields_ = [
        ("TargetProcessId", wintypes.DWORD),
        ("ProcessLoopbackMode", wintypes.DWORD),
    ]


class _AUDIOCLIENT_ACTIVATION_PARAMS(ctypes.Structure):
    _fields_ = [
        ("ActivationType", wintypes.DWORD),
        ("ProcessLoopbackParams", _AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS),
    ]


class _BLOB(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("pBlobData", ctypes.c_void_p),
    ]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("wReserved2", wintypes.WORD),
        ("wReserved3", wintypes.WORD),
        ("blob", _BLOB),
    ]


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


_QI_FUNC = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
_ADDREF_FUNC = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_RELEASE_FUNC = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_COMPLETED_FUNC = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)


class _CompletionVTable(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", _QI_FUNC),
        ("AddRef", _ADDREF_FUNC),
        ("Release", _RELEASE_FUNC),
        ("ActivateCompleted", _COMPLETED_FUNC),
    ]


class _CompletionObj(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(_CompletionVTable))]


def _vcall(ptr: int, idx: int, restype, argtypes, *args):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])
    return fn(ptr, *args)


def _guid_eq(a: _GUID, b: _GUID) -> bool:
    return bytes(a) == bytes(b)


class ProcessLoopbackStream:
    """Continuous stereo 48kHz float32 WASAPI Process Loopback capture stream (auto-rebinds if player restarts)."""

    def __init__(
        self,
        on_audio: Callable[[np.ndarray, int], None],
        preferred_process_name: Optional[str] = None,
        samplerate: int = 48000,
    ) -> None:
        self._on_audio = on_audio
        self._preferred_name = preferred_process_name
        self.samplerate = int(samplerate)

        self._lock = threading.Lock()
        self._current_proc: Optional[AudioProcessInfo] = None
        self._last_error: str = ""
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def current_process(self) -> Optional[AudioProcessInfo]:
        with self._lock:
            return self._current_proc

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="FocusStage-ProcessLoopback", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def _activate_audio_client(self, pid: int) -> tuple[int, int, int]:
        """Activate IAudioClient + IAudioCaptureClient (+ optional event handle) on MTA COM thread."""
        mmdevapi = ctypes.windll.mmdevapi
        kernel32 = ctypes.windll.kernel32
        done_evt = threading.Event()
        result_hr = [-1]
        audio_client_ptr = [0]
        refcount = [1]

        def _qi(this, riid, ppv):
            g = riid.contents
            if (
                _guid_eq(g, _IID_IUnknown)
                or _guid_eq(g, _IID_IAgileObject)
                or _guid_eq(g, _IID_IActivateAudioInterfaceCompletionHandler)
            ):
                ppv[0] = this
                refcount[0] += 1
                return 0
            ppv[0] = 0
            return -2147467262  # E_NOINTERFACE

        def _addref(this):
            refcount[0] += 1
            return refcount[0]

        def _release(this):
            refcount[0] -= 1
            return refcount[0]

        def _completed(this, op_ptr):
            hr_act = ctypes.c_long(0)
            punk = ctypes.c_void_p(0)
            hr = _vcall(
                op_ptr,
                3,  # GetActivateResult
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_long), ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(hr_act),
                ctypes.byref(punk),
            )
            result_hr[0] = hr_act.value if hr == 0 else hr
            audio_client_ptr[0] = punk.value or 0
            done_evt.set()
            return 0

        vtbl = _CompletionVTable(
            _QI_FUNC(_qi), _ADDREF_FUNC(_addref), _RELEASE_FUNC(_release), _COMPLETED_FUNC(_completed)
        )
        handler = _CompletionObj(ctypes.pointer(vtbl))

        act_params = _AUDIOCLIENT_ACTIVATION_PARAMS()
        act_params.ActivationType = 1  # AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
        act_params.ProcessLoopbackParams.TargetProcessId = int(pid)
        act_params.ProcessLoopbackParams.ProcessLoopbackMode = 0  # INCLUDE_TARGET_PROCESS_TREE

        pv = _PROPVARIANT()
        pv.vt = 65  # VT_BLOB
        pv.blob.cbSize = ctypes.sizeof(act_params)
        pv.blob.pBlobData = ctypes.addressof(act_params)

        op = ctypes.c_void_p(0)
        mmdevapi.ActivateAudioInterfaceAsync.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(_PROPVARIANT),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        mmdevapi.ActivateAudioInterfaceAsync.restype = ctypes.c_long

        hr = mmdevapi.ActivateAudioInterfaceAsync(
            "VAD\\Process_Loopback",
            ctypes.byref(_IID_IAudioClient),
            ctypes.byref(pv),
            ctypes.byref(handler),
            ctypes.byref(op),
        )
        if hr != 0:
            raise RuntimeError(f"ActivateAudioInterfaceAsync failed: 0x{hr & 0xFFFFFFFF:08X}")

        if not done_evt.wait(timeout=4.0):
            if op.value:
                _vcall(op.value, 2, wintypes.ULONG, [])
            raise TimeoutError("Process Loopback activation timed out")

        if op.value:
            _vcall(op.value, 2, wintypes.ULONG, [])

        if result_hr[0] != 0 or not audio_client_ptr[0]:
            raise RuntimeError(f"GetActivateResult failed: 0x{result_hr[0] & 0xFFFFFFFF:08X}")

        ac = audio_client_ptr[0]
        wfx = _WAVEFORMATEX()
        wfx.wFormatTag = 3  # WAVE_FORMAT_IEEE_FLOAT
        wfx.nChannels = 2
        wfx.nSamplesPerSec = self.samplerate
        wfx.wBitsPerSample = 32
        wfx.nBlockAlign = 8
        wfx.nAvgBytesPerSec = self.samplerate * 8
        wfx.cbSize = 0

        # Prefer event-driven WASAPI capture with generous 200ms buffer (zero polling jitter / dropouts)
        # AUDCLNT_STREAMFLAGS_LOOPBACK(0x20000) | EVENTCALLBACK(0x40000) | AUTOCONVERTPCM(0x80000000) | SRC_DEFAULT_QUALITY(0x08000000)
        flags_event = 0x00020000 | 0x00040000 | 0x80000000 | 0x08000000
        flags_poll = 0x00020000 | 0x80000000 | 0x08000000
        buf_200ms = 2_000_000  # 200ms in 100ns units

        h_event = 0
        hr = _vcall(
            ac,
            3,  # Initialize
            ctypes.c_long,
            [
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.c_longlong,
                ctypes.c_longlong,
                ctypes.POINTER(_WAVEFORMATEX),
                ctypes.c_void_p,
            ],
            0,
            flags_event,
            buf_200ms,
            0,
            ctypes.byref(wfx),
            None,
        )
        if hr == 0:
            kernel32.CreateEventW.restype = wintypes.HANDLE
            h_event = int(kernel32.CreateEventW(None, False, False, None) or 0)
            if h_event:
                hr_ev = _vcall(ac, 13, ctypes.c_long, [wintypes.HANDLE], h_event)  # SetEventHandle
                if hr_ev != 0:
                    kernel32.CloseHandle(h_event)
                    h_event = 0
        else:
            # Fallback to timer-driven capture if EVENTCALLBACK is unsupported
            hr = _vcall(
                ac,
                3,
                ctypes.c_long,
                [
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.c_longlong,
                    ctypes.c_longlong,
                    ctypes.POINTER(_WAVEFORMATEX),
                    ctypes.c_void_p,
                ],
                0,
                flags_poll,
                buf_200ms,
                0,
                ctypes.byref(wfx),
                None,
            )
            if hr != 0:
                _vcall(ac, 2, wintypes.ULONG, [])
                raise RuntimeError(f"IAudioClient::Initialize failed: 0x{hr & 0xFFFFFFFF:08X}")

        cap_ptr = ctypes.c_void_p(0)
        hr = _vcall(
            ac,
            14,  # GetService
            ctypes.c_long,
            [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(_IID_IAudioCaptureClient),
            ctypes.byref(cap_ptr),
        )
        if hr != 0 or not cap_ptr.value:
            if h_event:
                kernel32.CloseHandle(h_event)
            _vcall(ac, 2, wintypes.ULONG, [])
            raise RuntimeError(f"GetService(IAudioCaptureClient) failed: 0x{hr & 0xFFFFFFFF:08X}")

        hr = _vcall(ac, 10, ctypes.c_long, [])  # Start
        if hr != 0:
            if h_event:
                kernel32.CloseHandle(h_event)
            _vcall(cap_ptr.value, 2, wintypes.ULONG, [])
            _vcall(ac, 2, wintypes.ULONG, [])
            raise RuntimeError(f"IAudioClient::Start failed: 0x{hr & 0xFFFFFFFF:08X}")

        return ac, int(cap_ptr.value), h_event

    def _run_loop(self) -> None:
        ole32 = ctypes.windll.ole32
        kernel32 = ctypes.windll.kernel32
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
        try:
            while not self._stop_event.is_set():
                proc = resolve_target_audio_process(self._preferred_name)
                if proc is None:
                    with self._lock:
                        self._current_proc = None
                    self._on_audio(np.zeros((480, 2), dtype=np.float32), self.samplerate)
                    self._stop_event.wait(timeout=0.02)
                    continue

                ac = 0
                cap = 0
                h_event = 0
                try:
                    ac, cap, h_event = self._activate_audio_client(proc.pid)
                    with self._lock:
                        self._current_proc = proc
                        self._last_error = ""

                    last_alive_check = time.perf_counter()
                    last_packet_time = time.perf_counter()
                    last_silence_feed = time.perf_counter()
                    silent_block = np.zeros((480, 2), dtype=np.float32)  # exact 10ms at 48kHz

                    while not self._stop_event.is_set():
                        # Wait cleanly for WASAPI packet-ready event (or brief 5ms sleep if polling)
                        if h_event:
                            kernel32.WaitForSingleObject(h_event, 30)
                        else:
                            time.sleep(0.005)

                        if self._stop_event.is_set():
                            break

                        pkt = wintypes.UINT(0)
                        hr = _vcall(cap, 5, ctypes.c_long, [ctypes.POINTER(wintypes.UINT)], ctypes.byref(pkt))
                        if hr != 0:
                            print(
                                f"[{time.strftime('%H:%M:%S')}] [ProcessLoopback] GetNextPacketSize hr=0x{hr & 0xFFFFFFFF:08X} pid={proc.pid}",
                                file=sys.stderr,
                                flush=True,
                            )
                            break

                        got_any = False
                        while pkt.value > 0 and not self._stop_event.is_set():
                            data_ptr = ctypes.c_void_p(0)
                            frames = wintypes.UINT(0)
                            buf_flags = wintypes.DWORD(0)
                            hr = _vcall(
                                cap,
                                3,  # GetBuffer
                                ctypes.c_long,
                                [
                                    ctypes.POINTER(ctypes.c_void_p),
                                    ctypes.POINTER(wintypes.UINT),
                                    ctypes.POINTER(wintypes.DWORD),
                                    ctypes.c_void_p,
                                    ctypes.c_void_p,
                                ],
                                ctypes.byref(data_ptr),
                                ctypes.byref(frames),
                                ctypes.byref(buf_flags),
                                None,
                                None,
                            )
                            if hr != 0:
                                break
                            if frames.value > 0:
                                got_any = True
                                if buf_flags.value & 0x2:  # AUDCLNT_BUFFERFLAGS_SILENT
                                    chunk = np.zeros((frames.value, 2), dtype=np.float32)
                                else:
                                    chunk = np.ctypeslib.as_array(
                                        ctypes.cast(data_ptr, ctypes.POINTER(ctypes.c_float)),
                                        shape=(frames.value, 2),
                                    ).copy()
                                _vcall(cap, 4, ctypes.c_long, [wintypes.UINT], frames.value)
                                self._on_audio(chunk, self.samplerate)
                            else:
                                _vcall(cap, 4, ctypes.c_long, [wintypes.UINT], 0)
                            hr = _vcall(cap, 5, ctypes.c_long, [ctypes.POINTER(wintypes.UINT)], ctypes.byref(pkt))
                            if hr != 0:
                                break

                        now = time.perf_counter()
                        if got_any:
                            last_packet_time = now
                            last_silence_feed = now
                        elif (now - last_packet_time) >= 0.20:
                            # ONLY feed real-time-paced silence after >= 200ms of true pause (NEVER between live packets!)
                            if (now - last_silence_feed) >= 0.010:
                                n_sil = min(1920, max(480, int(round((now - last_silence_feed) * self.samplerate))))
                                self._on_audio(
                                    silent_block if n_sil == 480 else np.zeros((n_sil, 2), dtype=np.float32),
                                    self.samplerate,
                                )
                                last_silence_feed = now

                        # Lightweight health check (NEVER block the hot audio loop with heavy COM scans!)
                        if now - last_alive_check >= 2.0:
                            last_alive_check = now
                            if not psutil.pid_exists(proc.pid):
                                break
                            # Only scan for another player when current player has been idle/paused > 2.5s
                            if self._preferred_name is None and (now - last_packet_time) >= 2.5:
                                best = resolve_target_audio_process(None)
                                if best is not None and best.pid != proc.pid and best.is_active_audio:
                                    break
                except Exception as exc:
                    with self._lock:
                        self._last_error = f"单进程捕获重试中: {exc}"
                    self._stop_event.wait(timeout=0.8)
                finally:
                    if ac:
                        try:
                            _vcall(ac, 11, ctypes.c_long, [])  # Stop
                        except Exception:
                            pass
                    if cap:
                        try:
                            _vcall(cap, 2, wintypes.ULONG, [])
                        except Exception:
                            pass
                    if ac:
                        try:
                            _vcall(ac, 2, wintypes.ULONG, [])
                        except Exception:
                            pass
                    if h_event:
                        try:
                            kernel32.CloseHandle(h_event)
                        except Exception:
                            pass
        finally:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass
