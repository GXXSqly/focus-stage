"""CUDA GPU streaming music source separation (MelBandRoformer / SCNet / HTDemucs + sample-exact OLA)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
import time
from typing import Literal, Optional

import numpy as np
import torch
import yaml
from demucs.apply import BagOfModels
from demucs.pretrained import get_model


# 4 model stems + 1 aligned residual channel (orig - sum(stems)) for lossless reconstruction
STEM_NAMES: tuple[str, ...] = ("drums", "bass", "other", "vocals", "residual")

DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[2] / "models_cache"


@dataclass(frozen=True)
class StreamingConfig:
    """Timing geometry for causal-looking sliding-window Overlap-Add separation.

    End-to-end algorithmic latency = lookahead_sec + fade_sec + hop_sec + infer_time.
    Note that context_sec is PAST audio and adds ZERO extra latency!
    """

    # Supported profiles:
    # - "roformer": MelBandRoformer-KJ (Multisong Vocal SDR 10.98 dB — purest studio-grade vocals, ~150ms @ 3.0s)
    # - "scnet": SCNet-Large 4-stem (MUSDB Vocal 10.94 / Drums 11.15 dB, ultra-fast ~92ms @ 4.0s)
    # - "vocals_ft": HTDemucs fine-tuned vocals specialist (~115ms @ 7.8s)
    # - "htdemucs": HTDemucs v4 4-stem (~100ms @ 7.8s)
    # - "htdemucs_pro": HTDemucs 4-stem + HTDemucs_ft vocals specialist (~190ms @ 7.8s)
    model_name: str = "roformer"
    hop_sec: float = 0.30
    lookahead_sec: float = 0.25
    fade_sec: float = 0.12
    context_sec: Optional[float] = None  # None -> profile optimal default (3.0s roformer, 4.0s scnet, 7.8s demucs)
    precision: Literal["bf16", "fp16", "fp32"] = "fp16"
    device: str = "cuda"
    cache_dir: Optional[str] = None

    def validate(self, samplerate: int) -> None:
        if self.fade_sec <= 0 or self.fade_sec > self.hop_sec:
            raise ValueError(f"fade_sec ({self.fade_sec}) 必须在 (0, hop_sec={self.hop_sec}] 之间")
        if self.lookahead_sec < 0:
            raise ValueError("lookahead_sec 不能为负数")
        min_window = self.hop_sec + self.lookahead_sec + self.fade_sec + 0.4
        if self.context_sec is not None and self.context_sec < min_window:
            raise ValueError(f"context_sec ({self.context_sec}s) 过短，至少需要 {min_window:.2f}s")


def _extract_single_model(loaded: torch.nn.Module) -> torch.nn.Module:
    if isinstance(loaded, BagOfModels) and len(loaded.models) == 1:
        return loaded.models[0]
    return loaded


def _extract_vocal_specialist(loaded: torch.nn.Module) -> torch.nn.Module:
    if isinstance(loaded, BagOfModels):
        best_idx = max(range(len(loaded.models)), key=lambda i: loaded.weights[i][3])
        return loaded.models[best_idx]
    return loaded


def _clean_state_dict(raw: dict) -> dict:
    """Unwrap common Lightning / DDP / MSST checkpoint envelopes."""
    if "state" in raw and isinstance(raw["state"], dict):
        raw = raw["state"]
    elif "state_dict" in raw and isinstance(raw["state_dict"], dict):
        raw = raw["state_dict"]
    elif "model" in raw and isinstance(raw["model"], dict):
        raw = raw["model"]
    cleaned = {}
    for k, v in raw.items():
        if k.startswith("module."):
            k = k[len("module.") :]
        cleaned[k] = v
    return cleaned


def _load_yaml_safe(path: Path) -> dict:
    # Handle !!python/tuple tags present in MSST YAML configs
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)


class StreamingDemucsSeparator:
    """Unified stateful Overlap-Add streaming stem separator accelerated on CUDA.

    Supports MelBandRoformer-KJ, SCNet-Large, and HTDemucs variants.
    Always emits 5 channels per sample: (drums, bass, other, vocals, residual).
    """

    def __init__(self, config: StreamingConfig | None = None) -> None:
        self.config = config or StreamingConfig()
        self.device = torch.device(
            self.config.device if (self.config.device == "cpu" or torch.cuda.is_available()) else "cpu"
        )
        self._cache_dir = Path(self.config.cache_dir) if self.config.cache_dir else DEFAULT_CACHE_DIR

        self._profile = self.config.model_name
        self._vocal_model: Optional[torch.nn.Module] = None
        self._normalize_input = True
        self._backend = "demucs"

        if self._profile == "roformer":
            self._backend = "roformer"
            self._load_roformer()
        elif self._profile == "scnet":
            self._backend = "scnet"
            self._load_scnet()
        elif self._profile == "vocals_ft":
            ft_bag = get_model("htdemucs_ft")
            self.model = _extract_vocal_specialist(ft_bag)
            self.samplerate = int(self.model.samplerate)
            default_ctx = float(getattr(self.model, "segment", 7.8))
        elif self._profile == "htdemucs_pro":
            base_bag = get_model("htdemucs")
            ft_bag = get_model("htdemucs_ft")
            self.model = _extract_single_model(base_bag)
            self._vocal_model = _extract_vocal_specialist(ft_bag)
            self.samplerate = int(self.model.samplerate)
            default_ctx = float(getattr(self.model, "segment", 7.8))
        else:
            loaded = get_model(self._profile)
            self.model = _extract_single_model(loaded)
            self.samplerate = int(self.model.samplerate)
            default_ctx = float(getattr(self.model, "segment", 7.8))

        if self._backend == "roformer":
            default_ctx = 3.0
        elif self._backend == "scnet":
            default_ctx = 4.0

        self.model.to(self.device).eval()
        for p in self.model.parameters():
            p.requires_grad_(False)

        if self._vocal_model is not None:
            self._vocal_model.to(self.device).eval()
            for p in self._vocal_model.parameters():
                p.requires_grad_(False)

        self.sources: tuple[str, ...] = STEM_NAMES
        self.num_stems: int = 5  # drums, bass, other, vocals, residual

        self.config.validate(self.samplerate)

        ctx_sec = self.config.context_sec if self.config.context_sec is not None else default_ctx
        self.window_samples = int(round(ctx_sec * self.samplerate))
        if self._backend == "demucs" and self.config.context_sec is not None:
            if hasattr(self.model, "use_train_segment"):
                self.model.use_train_segment = False
            if self._vocal_model is not None and hasattr(self._vocal_model, "use_train_segment"):
                self._vocal_model.use_train_segment = False

        self.hop_samples = int(round(self.config.hop_sec * self.samplerate))
        self.lookahead_samples = int(round(self.config.lookahead_sec * self.samplerate))
        self.fade_samples = int(round(self.config.fade_sec * self.samplerate))

        if self.window_samples < self.hop_samples + self.lookahead_samples + self.fade_samples:
            raise ValueError(
                f"window_samples ({self.window_samples}) 小于 hop+lookahead+fade "
                f"({self.hop_samples + self.lookahead_samples + self.fade_samples})"
            )

        # Raised-cosine (Hann half-period) crossfade curves: fade_in + fade_out == 1.0 identically
        t = np.linspace(0.0, np.pi, self.fade_samples, endpoint=False, dtype=np.float32)
        self._fade_in = 0.5 * (1.0 - np.cos(t))  # (F,)
        self._fade_out = 1.0 - self._fade_in      # (F,)

        # Previous overlap tail shaped (F, 5, 2)
        self._prev_tail = np.zeros((self.fade_samples, self.num_stems, 2), dtype=np.float32)
        self._has_prev = False

        # Autocast dtype setup
        if self.device.type == "cuda":
            if self.config.precision == "bf16":
                self._amp_dtype: Optional[torch.dtype] = torch.bfloat16
            elif self.config.precision == "fp16":
                self._amp_dtype = torch.float16
            else:
                self._amp_dtype = None
        else:
            self._amp_dtype = None

        # Pre-allocate pinned host buffer for fast H2D transfer
        self._host_in = torch.zeros((1, 2, self.window_samples), dtype=torch.float32)
        if self.device.type == "cuda":
            self._host_in = self._host_in.pin_memory()

        self._device_lock = threading.Lock()
        self._offloaded_to_cpu = False

    def _load_roformer(self) -> None:
        from focus_stage.models.bs_roformer import MelBandRoformer

        cfg_path = self._cache_dir / "mel_band_roformer_kj.yaml"
        candidates = [
            self._cache_dir / "MelBandRoformer_fp16.safetensors",
            self._cache_dir / "MelBandRoformer.ckpt",
            self._cache_dir / "MelBandRoformer_kj.ckpt",
        ]
        ckpt_path = next((p for p in candidates if p.exists()), candidates[0])
        if not cfg_path.exists() or not ckpt_path.exists():
            raise FileNotFoundError(
                f"未找到 MelBandRoformer 权重或配置：{ckpt_path} / {cfg_path}"
            )
        cfg = _load_yaml_safe(cfg_path)
        self.samplerate = int(cfg["audio"]["sample_rate"])
        self._normalize_input = bool(cfg.get("inference", {}).get("normalize", False))
        self.model = MelBandRoformer(**cfg["model"])
        if ckpt_path.suffix == ".safetensors":
            from safetensors.torch import load_file

            raw = load_file(str(ckpt_path), device="cpu")
        else:
            raw = torch.load(ckpt_path, map_location="cpu", weights_only=False)
        self.model.load_state_dict(_clean_state_dict(raw), strict=True)

    def _load_scnet(self) -> None:
        from focus_stage.models.scnet import SCNet

        cfg_path = self._cache_dir / "scnet_large.yaml"
        ckpt_path = self._cache_dir / "scnet_large.ckpt"
        if not cfg_path.exists() or not ckpt_path.exists():
            raise FileNotFoundError(
                f"未找到 SCNet-Large 权重或配置：{ckpt_path} / {cfg_path}"
            )
        cfg = _load_yaml_safe(cfg_path)
        self.samplerate = int(cfg["audio"]["sample_rate"])
        self._normalize_input = bool(cfg.get("inference", {}).get("normalize", True))
        self.model = SCNet(**cfg["model"])
        raw = torch.load(ckpt_path, map_location="cpu", weights_only=False)
        self.model.load_state_dict(_clean_state_dict(raw), strict=True)

    @property
    def algorithmic_latency_sec(self) -> float:
        return (self.lookahead_samples + self.fade_samples + self.hop_samples) / self.samplerate

    def reset_state(self) -> None:
        self._prev_tail.fill(0.0)
        self._has_prev = False

    @property
    def is_offloaded(self) -> bool:
        return self._offloaded_to_cpu

    def release_cuda_cache(self) -> None:
        """Release cached temporary CUDA allocations without moving model weights."""
        if self.device.type == "cuda":
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass

    def offload_to_cpu(self) -> bool:
        """Move model weights from CUDA VRAM to system RAM and free GPU memory (~1GB+ freed).

        Preserves OLA _prev_tail state so coaxial passthrough -> AI wake-up stays sample-exact.
        """
        with self._device_lock:
            if self.device.type != "cuda" or self._offloaded_to_cpu:
                return False
            self.model.to("cpu")
            if self._vocal_model is not None:
                self._vocal_model.to("cpu")
            self._offloaded_to_cpu = True
            try:
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                if hasattr(torch.cuda, "ipc_collect"):
                    torch.cuda.ipc_collect()
            except Exception:
                pass
            return True

    def reload_to_gpu(self) -> float:
        """Move offloaded model weights back from RAM to CUDA VRAM (~0.15-0.45s).

        Preserves OLA _prev_tail state so the very first AI hop crossfades seamlessly from coaxial sleep.
        """
        with self._device_lock:
            if self.device.type != "cuda" or not self._offloaded_to_cpu:
                return 0.0
            t0 = time.perf_counter()
            self.model.to(self.device)
            if self._vocal_model is not None:
                self._vocal_model.to(self.device)
            try:
                torch.cuda.synchronize()
            except Exception:
                pass
            self._offloaded_to_cpu = False
            return (time.perf_counter() - t0) * 1000.0

    def warmup(self, runs: int = 2) -> float:
        """Warm up cuDNN/CUDA kernels so first live audio block does not stall."""
        dummy = np.random.randn(self.window_samples, 2).astype(np.float32) * 0.01
        last_ms = 0.0
        for _ in range(runs):
            _, last_ms = self.process_window(dummy)
        self.reset_state()
        return last_ms

    def _run_model(self, model: torch.nn.Module, mix_in: torch.Tensor) -> torch.Tensor:
        if self._amp_dtype is not None:
            with torch.amp.autocast(device_type="cuda", dtype=self._amp_dtype):
                return model(mix_in)
        return model(mix_in)

    @torch.inference_mode()
    def _infer_raw(self, window_stereo: np.ndarray) -> np.ndarray:
        """Run forward pass on stereo float32 window (W, 2) -> stems+residual (H+F, 5, 2)."""
        if self._offloaded_to_cpu:
            self.reload_to_gpu()
        slice_len = self.hop_samples + self.fade_samples
        end_idx = self.window_samples - self.lookahead_samples
        start_idx = end_idx - slice_len

        np.copyto(self._host_in[0].numpy(), window_stereo.T)
        mix = self._host_in.to(self.device, non_blocking=True)

        ref = mix.mean(dim=1)  # (1, W)
        mean = ref.mean(dim=-1, keepdim=True)  # (1, 1)
        std = ref.std(dim=-1, keepdim=True)    # (1, 1)

        if float(std.item()) < 1e-6:
            return np.zeros((slice_len, self.num_stems, 2), dtype=np.float32)

        if self._normalize_input:
            mix_in = (mix - mean[:, None, :]) / (1e-5 + std[:, None, :])
        else:
            mix_in = mix

        # ---- Backend 1: MelBandRoformer-KJ (purest SOTA vocals + lossless accompaniment) ----
        if self._backend == "roformer":
            voc_out = self._run_model(self.model, mix_in)  # (1, 2, W)
            voc_t = voc_out[0, :, start_idx:end_idx].float()
            if self._normalize_input:
                voc_t = voc_t * std[0, 0] + mean[0, 0]
            vocals_np = voc_t.permute(1, 0).contiguous().cpu().numpy()  # (H+F, 2)
            orig_slice = window_stereo[start_idx:end_idx]
            accomp_np = orig_slice - vocals_np
            packed = np.zeros((slice_len, self.num_stems, 2), dtype=np.float32)
            packed[:, 2, :] = accomp_np
            packed[:, 3, :] = vocals_np
            return packed

        # ---- Backend 2: SCNet-Large (ultra-fast 4-stem + lossless residual) ----
        if self._backend == "scnet":
            out_4 = self._run_model(self.model, mix_in)  # (1, 4, 2, W) in order drums, bass, other, vocals
            needed = out_4[0, :, :, start_idx:end_idx].float()
            if self._normalize_input:
                needed = needed * std[0, 0] + mean[0, 0]
            stems_4 = needed.permute(2, 0, 1).contiguous().cpu().numpy()  # (H+F, 4, 2)
            orig_slice = window_stereo[start_idx:end_idx]
            residual = orig_slice - np.sum(stems_4, axis=1)
            packed = np.empty((slice_len, self.num_stems, 2), dtype=np.float32)
            packed[:, :4, :] = stems_4
            packed[:, 4, :] = residual
            return packed

        # ---- Backend 3: HTDemucs variants ----
        out_main = self._run_model(self.model, mix_in)
        if self._profile == "vocals_ft":
            vocals_t = out_main[0, 3, :, start_idx:end_idx].float() * std[0, 0] + mean[0, 0]
            vocals_np = vocals_t.permute(1, 0).contiguous().cpu().numpy()
            orig_slice = window_stereo[start_idx:end_idx]
            accomp_np = orig_slice - vocals_np
            packed = np.zeros((slice_len, self.num_stems, 2), dtype=np.float32)
            packed[:, 2, :] = accomp_np
            packed[:, 3, :] = vocals_np
            return packed

        if self._vocal_model is not None:
            out_voc = self._run_model(self._vocal_model, mix_in)
            needed_main = out_main[0, :, :, start_idx:end_idx].float()
            needed_voc = out_voc[0, 3:4, :, start_idx:end_idx].float()
            needed = torch.cat([needed_main[:3], needed_voc], dim=0)
        else:
            needed = out_main[0, :, :, start_idx:end_idx].float()

        needed = needed * std[0, 0] + mean[0, 0]
        stems_4 = needed.permute(2, 0, 1).contiguous().cpu().numpy()
        orig_slice = window_stereo[start_idx:end_idx]
        residual = orig_slice - np.sum(stems_4, axis=1)

        packed = np.empty((slice_len, self.num_stems, 2), dtype=np.float32)
        packed[:, :4, :] = stems_4
        packed[:, 4, :] = residual
        return packed

    def process_window(self, window_stereo: np.ndarray) -> tuple[np.ndarray, float]:
        """Process one sliding window (W, 2) and emit exactly hop_samples (H, 5, 2) via OLA.

        Returns (emitted_stems, infer_ms).
        """
        if window_stereo.shape != (self.window_samples, 2):
            raise ValueError(
                f"输入窗口形状应为 {(self.window_samples, 2)}，实际为 {window_stereo.shape}"
            )

        t0 = time.perf_counter()
        chunk = self._infer_raw(window_stereo)  # (H+F, 5, 2)
        if self.device.type == "cuda":
            torch.cuda.synchronize()
        infer_ms = (time.perf_counter() - t0) * 1000.0

        # Guard against any FP16 overflow / NaN poisoning downstream DSP filters
        if not np.all(np.isfinite(chunk)):
            chunk = np.nan_to_num(chunk, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32, copy=False)

        F = self.fade_samples
        H = self.hop_samples

        if not self._has_prev:
            emitted = chunk[:H].copy()
            self._prev_tail[:] = chunk[H : H + F]
            self._has_prev = True
            return emitted, infer_ms

        emitted = np.empty((H, self.num_stems, 2), dtype=np.float32)
        emitted[:F] = (
            self._prev_tail * self._fade_out[:, None, None]
            + chunk[:F] * self._fade_in[:, None, None]
        )
        if H > F:
            emitted[F:H] = chunk[F:H]

        self._prev_tail[:] = chunk[H : H + F]
        return emitted, infer_ms

    def passthrough_window(self, window_stereo: np.ndarray) -> np.ndarray:
        """Zero-GPU coaxial passthrough on the EXACT same OLA sample cursor as process_window().

        Allows Original mode & Dual-relaxed sleep to run at 0% GPU while transitioning to/from
        AI separation with 0.00ms timeline jump, zero repeated lyrics, and zero clicks.
        """
        if window_stereo.shape != (self.window_samples, 2):
            raise ValueError(
                f"输入窗口形状应为 {(self.window_samples, 2)}，实际为 {window_stereo.shape}"
            )
        F = self.fade_samples
        H = self.hop_samples
        slice_len = H + F
        end_idx = self.window_samples - self.lookahead_samples
        start_idx = end_idx - slice_len

        chunk = np.zeros((slice_len, self.num_stems, 2), dtype=np.float32)
        chunk[:, 2, :] = window_stereo[start_idx:end_idx]

        if not self._has_prev:
            emitted = chunk[:H].copy()
            self._prev_tail[:] = chunk[H : H + F]
            self._has_prev = True
            return emitted

        emitted = np.empty((H, self.num_stems, 2), dtype=np.float32)
        emitted[:F] = (
            self._prev_tail * self._fade_out[:, None, None]
            + chunk[:F] * self._fade_in[:, None, None]
        )
        if H > F:
            emitted[F:H] = chunk[F:H]

        self._prev_tail[:] = chunk[H : H + F]
        return emitted
