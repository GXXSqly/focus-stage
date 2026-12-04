# Third-Party Licenses & Attributions / 第三方开源许可与致谢

FocusStage is licensed under the **MIT License** (see `LICENSE`), and builds upon outstanding open-source research, libraries, and community checkpoints. All original copyrights and licenses are preserved below.

---

## 1. Vendored Model Architectures (MIT License)

### BS-RoFormer / Mel-Band-RoFormer (`src/focus_stage/models/bs_roformer/`)
- **Original Authors**: Phil Wang (`lucidrains/BS-RoFormer`), adapted for Mel-Band-RoFormer by Roman Solovyev (`ZFTurbo/Music-Source-Separation-Training`).
- **License**: MIT License
- **FocusStage Modifications**: Forced FP32 complex STFT/iSTFT inside `mel_band_roformer.py` to support clean BF16/FP16 streaming inference on modern NVIDIA GPUs without ComplexHalf artifacts.

### SCNet — Sparse Compression Network (`src/focus_stage/models/scnet/`)
- **Original Authors**: Weinan Tong et al. (`starrytong/SCNet`).
- **License**: MIT License
- **FocusStage Modifications**: Forced FP32 complex STFT/iSTFT inside `scnet.py` for clean FP16 streaming inference.

---

## 2. Pretrained Community Checkpoints (Downloaded at Runtime — Not Included in Repo)

Model weights are **not** bundled in this Git repository and are downloaded directly from their public release URLs via `tools/download_models.py`:

| Model Profile | Checkpoint Source | Authors / Maintainers | Notes |
| :--- | :--- | :--- | :--- |
| `roformer` | `Kijai/MelBandRoFormer_comfy` (`MelBandRoformer_fp16.safetensors`) | Kimberley Jensen (`KimberleyJSN`) / Kijai / ZFTurbo | Vocal separation checkpoint |
| `scnet` | `ZFTurbo/Music-Source-Separation-Training` (`SCNet-large_starrytong_fixed.ckpt`) | Weinan Tong (`starrytong`) / ZFTurbo | 4-stem separation checkpoint |
| `htdemucs` / `vocals_ft` | Meta Research `facebookresearch/demucs` | Alexandre Défossez / Meta Research | MIT License |

---

## 3. Core Runtime Dependencies

| Package | License | Compliance Notes |
| :--- | :--- | :--- |
| **PySide6-Essentials** (Qt for Python) | **LGPL-3.0** | Dynamically imported via Python environment (`uv`/`pip`). If redistributing frozen binaries, keep Qt shared libraries replaceable (`--onedir`) per LGPL-3.0 requirements. |
| **PyTorch / TorchAudio** | BSD-3-Clause | GPU neural inference runtime |
| **Demucs** | MIT | Optional HTDemucs backend |
| **soxr** (`python-soxr` / `libsoxr`) | **LGPL-2.1** | High-quality streaming sample-rate conversion |
| **soundfile** (`libsndfile`) | **LGPL-2.1** | Local audio file playback for offline testing |
| **sounddevice** (`PortAudio`) | MIT | Low-latency Windows WASAPI audio streaming |
| **NumPy / SciPy / psutil / pycaw / rich / einops / librosa** | BSD / MIT / ISC | DSP, Windows Core Audio meters, utilities |

---

## 4. External Prerequisite (Not Bundled)

- **VB-CABLE Virtual Audio Device** by **VB-Audio Software** (`https://vb-audio.com/Cable/`)
  - License: Proprietary Donationware (VB-Audio Software).
  - **Not redistributed in this repository.** Users download and install VB-CABLE directly from the official VB-Audio website and are encouraged to support VB-Audio Software.

---

## 5. Trademark Notice

QQ Music, NetEase Cloud Music, Spotify, Apple Music, Tencent Meeting, WeChat, Discord, NVIDIA, and Windows are trademarks of their respective owners. FocusStage is an independent open-source project and is not affiliated with or endorsed by any of these companies.
