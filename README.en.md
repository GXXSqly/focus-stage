<div align="center">

<img src="assets/logo.png" width="112" height="112" alt="FocusStage Logo" />

<h1>FocusStage</h1>

<p>
  <strong>Real-Time Local GPU Vocal Separation Companion for Windows</strong><br />
  <sub>Keep your music playing — gently recede vocals while working, or duck only vocals in 20ms during calls &amp; meetings</sub>
</p>

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/语言-简体中文-5C4B3B?style=for-the-badge" alt="切换到简体中文" /></a>
  <a href="README.en.md"><img src="https://img.shields.io/badge/Language-English-B85D3B?style=for-the-badge" alt="English" /></a>
</p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-4D7C5B?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-6B5B7B?style=flat-square" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/GPU-NVIDIA%20CUDA-A67C2E?style=flat-square" alt="NVIDIA CUDA" />
  <img src="https://img.shields.io/badge/Python-3.12-3B2F26?style=flat-square" alt="Python 3.12" />
  <a href="PRIVACY.md"><img src="https://img.shields.io/badge/Privacy-100%25%20Local%20%26%20Offline-B85D3B?style=flat-square" alt="100% Local Offline" /></a>
</p>

<p>
  <a href="#-highlights">Highlights</a> ·
  <a href="#-why-focusstage">Comparison</a> ·
  <a href="#-how-it-works">How It Works</a> ·
  <a href="#-quick-start">Quick Start</a> ·
  <a href="#-privacy-first">Privacy</a> ·
  <a href="#-global-hotkeys">Hotkeys</a>
</p>

<br />

<img src="assets/preview.png" width="92%" alt="FocusStage Warm Vintage Paper Desktop Capsule Preview" />

</div>

<br />

---

## ✨ Highlights

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>🎧 Focus Mode · Push Vocals Into a Warm Hall</h3>
      <p>Love listening to pop songs while coding or reading, but lyrics hijack your inner monologue? Focus Mode smoothly recedes lead vocals into a cozy distant hall while keeping <b>100% of the accompaniment groove and energy intact</b>.</p>
    </td>
    <td width="50%" valign="top">
      <h3>🎙️ 20ms Vocal-Only Ducking for Meetings &amp; Voice Chat</h3>
      <p>Crystal-clear original audio when quiet. The instant you speak or someone talks on <b>Zoom / Teams / Discord / Tencent Meeting / QQ / WeChat</b>, FocusStage ducks <b>only the singer's voice in 20ms</b> while crisp instrumental accompaniment keeps flowing smoothly.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🧠 Auto-Focus + Voice Dual Mode</h3>
      <p>Automatically recedes vocals when you focus on your IDE, docs, or papers and glides back to full clear vocals when you switch away — seamlessly layered with 20ms vocal-only ducking.</p>
    </td>
    <td width="50%" valign="top">
      <h3>📻 Warm Vintage Paper UI &amp; Bluetooth Auto-Reconnect</h3>
      <p>Sunlit rice-paper &amp; kraft stationery themes, adjustable translucency, spinning vinyl indicator, and Windows SMTC now-playing controls. Strictly avoids Bluetooth HFP mic degradation and <b>auto-recovers in &lt; 0.3s</b> when Bluetooth headphones disconnect and reconnect.</p>
    </td>
  </tr>
</table>

---

## ⚡ Why FocusStage?

| Capability | Offline Separators<br><sub>(UVR5 / Demucs-Gui)</sub> | Classic Auto-Ducking<br><sub>(Windows Comms / OBS)</sub> | **FocusStage** |
| :--- | :---: | :---: | :---: |
| **Live streaming** from any player (Spotify, QQ Music, Apple Music, Browser) | ❌ Offline local files only | ✅ | ✅ **~1s real-time GPU streaming** |
| Duck **only lead vocals** while keeping full accompaniment | ❌ | ❌ Mutes entire track | ✅ **20ms surgical vocal ducking** |
| Dynamic **NieR-style vocal push-back** while working | ❌ | ❌ | ✅ **Smooth distant-hall DSP** |
| Bit-transparent Original mode, Midnight Ear-Care &amp; GPU silence sleep | — | — | ✅ **Lossless residual `~1e-7`** |
| **100% local &amp; free** — zero cloud APIs or subscriptions | ✅ | ✅ | ✅ **Offline &amp; zero telemetry** |

---

## 🔊 How It Works

```mermaid
flowchart LR
    A["Any Music Player<br/>Spotify / QQ Music / Browser"] --> B["VB-CABLE Virtual Audio<br/>CABLE Input → Output"]
    B --> C["Local CUDA GPU Separation<br/>Mel-Band RoFormer / SCNet-Large"]
    D["Privacy-First Monitors<br/>Active App + 20ms Voice Meters"] -.-> E["20ms Real-Time Mixer<br/>Focus Hall · Vocal Duck · Ear-Care"]
    C --> E
    E --> F["Headphones / Speakers<br/>Bluetooth Auto-Reconnect"]
```

---

## 🚀 Quick Start

### System Requirements
- **OS**: Windows 10 / 11 (64-bit)
- **GPU**: NVIDIA CUDA GPU (6 GB+ VRAM recommended, e.g. RTX 3060 / 4060 / 4070 / 5060; NVIDIA Driver `>= 570` for CUDA 12.8)
- **Virtual Audio Cable**: [VB-CABLE Virtual Audio Device](https://vb-audio.com/Cable/) (Donationware by VB-Audio Software — download from the official site)

### 3-Step Setup

**Step 1: Route Your Music Player via VB-CABLE**
1. Download and install VB-CABLE from the [official VB-Audio page](https://vb-audio.com/Cable/) (run `VBCABLE_Setup_x64.exe` as Administrator and reboot).
2. Set your music player's output device (or per-app output in Windows Volume Mixer) to `CABLE Input (VB-Audio Virtual Cable)`.

> [!IMPORTANT]
> After installing VB-CABLE, verify in **Windows Settings → System → Sound → Input** that your default microphone remains your real microphone (e.g., Realtek Microphone Array), NOT `CABLE Output`.

**Step 2: Install Environment & Download Open-Source Checkpoints (using [`uv`](https://docs.astral.sh/uv/))**
```powershell
git clone https://github.com/GXXSqly/focus-stage.git
cd focus-stage

# 1. Create an isolated Python 3.12 + PyTorch CUDA environment
uv sync

# 2. Download open-source SOTA stem models into models_cache/
.venv\Scripts\python.exe tools\download_models.py roformer scnet
```

**Step 3: Launch FocusStage**
- **Desktop Floating Capsule (Recommended)**: Double-click `FocusStage.vbs` (console-free) or run:
  ```powershell
  .venv\Scripts\pythonw.exe -m focus_stage.gui
  ```
- Right-click the system tray vinyl icon to create a Desktop shortcut or toggle Launch on Startup.

---

## 🔒 Privacy First

> [!TIP]
> **100% Verifiably Local & Offline**: Outside the one-time model downloader (`tools/download_models.py`), `src/focus_stage/` contains **zero** network client libraries and **zero** telemetry. You can block FocusStage in Windows Firewall completely and every feature keeps working identically.

- **Zero Keylogging**: Auto-focus uses Windows `GetLastInputInfo()` (returns only an opaque OS idle timestamp) + foreground process name — **zero keyboard hooks, zero `GetAsyncKeyState` polling**. Browser tab title keyword matching can also be disabled with one click in the tray menu.
- **Lazy Physical Microphone Access**: Your built-in microphone is **only opened in Voice / Dual modes** and immediately closed when switching to Original / Focus / Midnight / Bypass. Only a scalar energy level (dB) is computed in RAM — **never recorded, never transcribed**. You can also disable mic VAD entirely and rely purely on meeting app peak meters.
- **Note on the Windows Taskbar Mic Indicator**: Windows marks *all* WASAPI capture endpoints — including `CABLE Output` — under the system Microphone indicator while capturing music. Your physical microphone is closed in non-voice modes. See [**PRIVACY.md**](PRIVACY.md) for the full Windows API audit table and 1-line verification command.

---

## ⌨️ Global Hotkeys

| Shortcut | Mode / Action | Description |
| :---: | :--- | :--- |
| `Ctrl + Alt + 1` | **Original** | 100% transparent lossless passthrough |
| `Ctrl + Alt + 2` | **Focus** | Push lead vocals gently into a distant hall (default 50%) |
| `Ctrl + Alt + 3` | **Voice Duck** | 20ms vocal-only ducking when you or meeting apps speak |
| `Ctrl + Alt + 4` | **Focus + Voice Dual** | Auto-focus push-back (max 80%) + 20ms vocal-only ducking |
| `Ctrl + Alt + 5` | **Midnight Ear-Care** | Warm treble softening & gentle peak taming |
| `Ctrl + Alt + 6` | **Instrumental KTV** | Strip lead vocals completely, keep crisp accompaniment |
| `Ctrl + Alt + 7` | **Acapella Only** | Isolate pure vocals |
| `Ctrl + Alt + B` | **Bypass** | Zero AI latency passthrough for videos / MVs (closes physical mic) |
| `Ctrl + Alt + H` | **Show / Hide** | Toggle floating capsule visibility from system tray |

---

## 📊 Local Separation Models

| Profile | Stems | Highlights | Peak VRAM | Latency |
| :--- | :---: | :--- | :---: | :--- |
| **`roformer`** *(default)* | 2 stems (Vocals + Accomp) | **Mel-Band-RoFormer (BF16)** — ultra-clean vocals | ~1.1 GB | Balanced ~1.0s / Fast ~0.8s |
| **`scnet`** | 4 stems (Drums / Bass / Other / Vocals) | **SCNet-Large (FP16)** — fast & lightweight | ~0.4 GB | Balanced ~1.0s / Fast ~0.8s |
| **`vocals_ft` / `htdemucs`** | 2 / 4 stems | **Meta HTDemucs** — classic fallback | ~0.8 GB | Balanced ~1.0s |

<details>
<summary><b>🛠️ Advanced: CLI Dashboard &amp; GPU Benchmark Commands</b></summary>

```powershell
# Benchmark streaming overlap-add latency & RTF on your local NVIDIA GPU
.venv\Scripts\python.exe -m focus_stage.cli benchmark

# Inspect WASAPI audio endpoints (VB-Cable, Bluetooth A2DP, safe built-in mic)
.venv\Scripts\python.exe -m focus_stage.cli devices

# Run headless terminal dashboard
.venv\Scripts\python.exe -m focus_stage.cli run --model roformer
```

</details>

---

## 🗺️ Roadmap

- [ ] **v0.2 Zero-Driver Capture**: Native Windows 10/11 `WASAPI Process Loopback` to capture target music players directly without VB-CABLE (also eliminating the Windows mic indicator in non-voice modes).
- [ ] **v0.2 Ultra-Low-Latency Streaming**: Explore `< 200 ms` causal streaming vocal models.
- [ ] **v0.3 Broader GPU Support**: DirectML / ONNX runtime exploration for non-NVIDIA GPUs.

---

## 📄 License & Acknowledgments

Licensed under the [**MIT License**](LICENSE).  
See [**THIRD_PARTY_LICENSES.md**](THIRD_PARTY_LICENSES.md) for full attributions covering `BS-RoFormer`, `SCNet`, `Demucs`, `PySide6 (LGPL-3.0)`, `VB-CABLE`, and community checkpoints.
