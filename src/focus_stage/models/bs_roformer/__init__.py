"""Vendored Mel-Band-RoFormer architecture (MIT License).

Original BS-RoFormer implementation: Copyright (c) 2023 Phil Wang (lucidrains)
Mel-Band-RoFormer adaptation: ZFTurbo / Music-Source-Separation-Training (MIT License)
Modified in FocusStage to force FP32 complex STFT/iSTFT for clean BF16/FP16 streaming inference.
See THIRD_PARTY_LICENSES.md for full license text.
"""

from .mel_band_roformer import MelBandRoformer

__all__ = ["MelBandRoformer"]
