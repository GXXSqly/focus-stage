"""Persistent user preferences for FocusStage desktop companion."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Optional

CONFIG_PATH = Path(__file__).resolve().parents[2] / "focus_stage_config.json"


@dataclass
class UserSettings:
    model_name: str = "roformer"
    latency: str = "balanced"
    preset_key: str = "2"
    focus_depth_manual: float = 0.50   # 专注模式默认立刻推远 50%
    focus_depth_dual_max: float = 0.80 # 双开模式自动感知最大推远 80%
    focus_pace: str = "gentle"         # "gentle" (~90s 润物细无声 · 默认) or "fast" (~25s 偏快沉入)
    glass_opacity: float = 0.82        # 温润宣纸透光率 (0.40 - 0.96)
    paper_tone: str = "cream"          # "cream" (宣纸暖白) or "kraft" (旧书牛皮)
    always_on_top: bool = True
    expanded: bool = False
    window_x: Optional[int] = None
    window_y: Optional[int] = None
    output_device_keyword: Optional[str] = None
    mic_keyword: Optional[str] = None
    # v0.2 zero-driver single-process capture ("process" = WASAPI Process Loopback, "vbcable" = legacy VB-Cable)
    capture_mode: str = "process"
    capture_process_name: Optional[str] = None
    # Privacy controls
    mic_vad_mode: str = "call_only"      # "call_only" (仅通话时自动开麦·默认) | "off" (禁用) | "always" (始终监听)
    read_browser_titles: bool = True     # Optional browser tab title matching in Dual auto-focus mode

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "UserSettings":
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            # Backward compatibility with older mic_vad_enabled boolean
            if "mic_vad_mode" not in data and "mic_vad_enabled" in data:
                data["mic_vad_mode"] = "call_only" if data["mic_vad_enabled"] else "off"
            valid_keys = {f for f in cls.__dataclass_fields__}
            filtered = {k: v for k, v in data.items() if k in valid_keys}
            return cls(**filtered)
        except Exception:
            return cls()

    def save(self, path: Path = CONFIG_PATH) -> None:
        try:
            path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
