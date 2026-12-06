"""Audio device discovery, PortAudio hot-refresh, and live Windows default endpoint tracking."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import sys
from typing import Optional
import warnings

import sounddevice as sd


@dataclass(frozen=True)
class AudioDeviceInfo:
    index: int
    name: str
    hostapi_name: str
    max_input_channels: int
    max_output_channels: int
    default_samplerate: int
    is_wasapi: bool
    is_vbcable_input: bool
    is_vbcable_output: bool
    is_hands_free: bool
    is_bluetooth_hint: bool


def _is_hands_free(name: str) -> bool:
    low = name.lower()
    return "hands-free" in low or "ag audio" in low or "免提" in low or "hfp" in low


def _is_bluetooth_hint(name: str) -> bool:
    low = name.lower()
    keywords = (
        "bluetooth",
        "蓝牙",
        "耳机",
        "头戴",
        "headphone",
        "headset",
        "earphone",
        "earbuds",
        "airpods",
        "freebuds",
        "freeclip",
        "buds",
        "bose",
        "wh-1000",
        "wf-1000",
        "sony",
        "beats",
        "sennheiser",
        "jbl",
        "soundcore",
        "marshall",
        "edifier",
        "漫步者",
        "usb audio",
        "dac",
    )
    return any(k in low for k in keywords) and not _is_hands_free(name)


def is_safe_playback_endpoint_name(name: str) -> bool:
    """Return True if a Windows playback endpoint is a safe stereo listening device (not VB-Cable / HFP)."""
    if not name:
        return False
    low = name.lower()
    if "cable" in low or "vb-audio" in low:
        return False
    if _is_hands_free(name):
        return False
    return True


def refresh_audio_devices() -> None:
    """Re-initialize PortAudio so newly reconnected Bluetooth / USB audio devices are visible.

    MUST be called only when no PortAudio streams are actively open on this process.
    """
    try:
        sd._terminate()
    except Exception:
        pass
    sd._initialize()


def _get_imm_friendly_name(imm) -> str:
    """Fast single-property FriendlyName read (~0.5ms vs ~30ms for AudioUtilities.CreateDevice)."""
    try:
        import comtypes
        from pycaw.api.mmdeviceapi.depend import PROPERTYKEY

        pkey = PROPERTYKEY()
        pkey.fmtid = comtypes.GUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}")
        pkey.pid = 14  # PKEY_Device_FriendlyName
        store = imm.OpenPropertyStore(0)  # STGM_READ
        val = store.GetValue(ctypes.byref(pkey))
        name = str(val.GetValue() or "")
        if name:
            return name
    except Exception:
        pass
    try:
        from pycaw.pycaw import AudioUtilities

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            dev = AudioUtilities.CreateDevice(imm)
        return str(getattr(dev, "FriendlyName", "") or "")
    except Exception:
        return ""


def get_live_default_output_endpoint() -> tuple[str, str]:
    """Query live Windows default playback endpoint (id, friendly_name) via Core Audio (~2ms).

    Does NOT disturb running PortAudio streams and immediately reflects Bluetooth reconnects.
    """
    if sys.platform != "win32":
        return "", ""
    com_inited = False
    try:
        import comtypes
        from pycaw.constants import EDataFlow, ERole
        from pycaw.pycaw import AudioUtilities

        try:
            comtypes.CoInitialize()
            com_inited = True
        except Exception:
            pass

        enum = AudioUtilities.GetDeviceEnumerator()
        imm = enum.GetDefaultAudioEndpoint(EDataFlow.eRender.value, ERole.eMultimedia.value)
        if imm is None:
            return "", ""
        dev_id = str(imm.GetId() or "")
        friendly = _get_imm_friendly_name(imm)
        return dev_id, friendly
    except Exception:
        return "", ""
    finally:
        if com_inited:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass


def get_live_active_output_endpoints() -> list[tuple[str, str]]:
    """Return all currently ACTIVE Windows Core Audio render endpoints as [(id, friendly_name), ...] (~2.5ms).

    Does NOT disturb running PortAudio streams and immediately reflects Bluetooth / USB plug-in & unplug
    even when the Windows default playback device is pinned to speakers.
    """
    if sys.platform != "win32":
        return []
    com_inited = False
    try:
        import comtypes
        from pycaw.constants import DEVICE_STATE, EDataFlow
        from pycaw.pycaw import AudioUtilities

        try:
            comtypes.CoInitialize()
            com_inited = True
        except Exception:
            pass

        enum = AudioUtilities.GetDeviceEnumerator()
        col = enum.EnumAudioEndpoints(EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
        count = int(col.GetCount())
        results: list[tuple[str, str]] = []
        for i in range(count):
            try:
                imm = col.Item(i)
                dev_id = str(imm.GetId() or "")
                friendly = _get_imm_friendly_name(imm)
                if dev_id and friendly:
                    results.append((dev_id, friendly))
            except Exception:
                continue
        return results
    except Exception:
        return []
    finally:
        if com_inited:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass


def list_audio_devices(wasapi_only: bool = False) -> list[AudioDeviceInfo]:
    """Return structured audio device entries from PortAudio."""
    hostapis = sd.query_hostapis()
    devices = sd.query_devices()
    results: list[AudioDeviceInfo] = []

    for idx, dev in enumerate(devices):
        ha_name = str(hostapis[dev["hostapi"]]["name"])
        is_wasapi = "WASAPI" in ha_name.upper()
        if wasapi_only and not is_wasapi:
            continue

        name = str(dev["name"])
        low = name.lower()
        max_in = int(dev["max_input_channels"])
        max_out = int(dev["max_output_channels"])

        results.append(
            AudioDeviceInfo(
                index=idx,
                name=name,
                hostapi_name=ha_name,
                max_input_channels=max_in,
                max_output_channels=max_out,
                default_samplerate=int(round(float(dev["default_samplerate"]))),
                is_wasapi=is_wasapi,
                is_vbcable_input=("cable output" in low and max_in >= 2),
                is_vbcable_output=(("cable in" in low or "vb-audio" in low) and max_out >= 2),
                is_hands_free=_is_hands_free(name),
                is_bluetooth_hint=_is_bluetooth_hint(name),
            )
        )
    return results


def find_vbcable_capture_device() -> Optional[AudioDeviceInfo]:
    """Find VB-Cable Output (recording endpoint that captures audio sent to CABLE Input)."""
    all_devs = list_audio_devices(wasapi_only=False)
    candidates = [d for d in all_devs if d.is_vbcable_input]
    if not candidates:
        return None
    candidates.sort(key=lambda d: (0 if d.is_wasapi else 1 if "DirectSound" in d.hostapi_name else 2))
    return candidates[0]


def find_preferred_playback_device(
    prefer_keyword: Optional[str] = None,
    prefer_recent_name: Optional[str] = None,
) -> Optional[AudioDeviceInfo]:
    """Find the best stereo playback device, avoiding CABLE Input and Bluetooth Hands-Free."""
    all_devs = list_audio_devices(wasapi_only=False)
    outputs = [
        d
        for d in all_devs
        if d.max_output_channels >= 2
        and not d.is_vbcable_output
        and not d.is_hands_free
        and "mapper" not in d.name.lower()
        and "主声音驱动程序" not in d.name
    ]
    if not outputs:
        return None

    if prefer_keyword:
        kw = prefer_keyword.lower()
        matched = [d for d in outputs if kw in d.name.lower()]
        if matched:
            matched.sort(key=lambda d: (0 if d.is_wasapi else 1))
            return matched[0]

    # 0) If a specific newly connected headphone/device was just detected, switch to it directly
    if prefer_recent_name:
        low_rec = prefer_recent_name.lower()
        matched_rec = [
            d
            for d in outputs
            if d.name.lower() == low_rec or low_rec in d.name.lower() or d.name.lower() in low_rec
        ]
        if matched_rec:
            matched_rec.sort(key=lambda d: (0 if d.is_wasapi else 1))
            return matched_rec[0]

    # 1) Prefer live Windows default WASAPI playback endpoint (reflects Bluetooth reconnects!)
    _, live_default_name = get_live_default_output_endpoint()
    if live_default_name:
        low_def = live_default_name.lower()
        for d in outputs:
            if d.is_wasapi and (d.name.lower() == low_def or low_def in d.name.lower() or d.name.lower() in low_def):
                return d

    # 2) Fallback to PortAudio default playback device if safe
    try:
        default_out_idx = sd.default.device[1]
        if default_out_idx is not None and default_out_idx >= 0:
            default_dev = sd.query_devices(default_out_idx)
            default_name = str(default_dev["name"])
            for d in outputs:
                if d.is_wasapi and d.name == default_name:
                    return d
    except Exception:
        pass

    # 3) Prefer WASAPI stereo headphones, then WASAPI speakers
    outputs.sort(
        key=lambda d: (
            0 if d.is_wasapi else 1,
            0 if d.is_bluetooth_hint else 1,
            0 if "realtek" in d.name.lower() or "扬声器" in d.name or "speakers" in d.name.lower() else 2,
        )
    )
    return outputs[0]


def resolve_device_by_spec(spec: str | int, is_input: bool) -> AudioDeviceInfo:
    """Resolve a device by numeric index or substring match (preferring WASAPI)."""
    all_devs = list_audio_devices(wasapi_only=False)
    if isinstance(spec, int) or (isinstance(spec, str) and spec.isdigit()):
        idx = int(spec)
        for d in all_devs:
            if d.index == idx:
                return d
        raise ValueError(f"未找到编号为 {idx} 的音频设备")

    kw = str(spec).lower()
    matched = [
        d
        for d in all_devs
        if kw in d.name.lower()
        and ((d.max_input_channels >= 2) if is_input else (d.max_output_channels >= 2))
        and (is_input or not d.is_hands_free)
    ]
    if not matched:
        kind = "输入" if is_input else "输出"
        raise ValueError(f"未找到匹配 '{spec}' 的立体声{kind}设备")
    matched.sort(key=lambda d: (0 if d.is_wasapi else 1))
    return matched[0]
