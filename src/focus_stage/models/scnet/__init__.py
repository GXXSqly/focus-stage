"""Vendored SCNet (Sparse Compression Network) architecture (MIT License).

Original implementation: Copyright (c) 2024 Weinan Tong (starrytong/SCNet)
Modified in FocusStage to force FP32 complex STFT/iSTFT for clean FP16 streaming inference.
See THIRD_PARTY_LICENSES.md for full license text.
"""

from .scnet import SCNet

__all__ = ["SCNet"]
