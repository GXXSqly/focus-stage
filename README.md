# FocusStage

**100% 本地离线的 Windows 实时 GPU 人声分离听歌伴侣**  
*A 100% local, privacy-first real-time GPU stem-separation listening companion for Windows.*

[![License: MIT](https://img.shields.io/badge/License-MIT-B85D3B.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-4D7C5B.svg)](#quick-start--快速开始)
[![Platform: Windows + CUDA](https://img.shields.io/badge/Platform-Windows%20%2B%20NVIDIA%20CUDA-6B5B7B.svg)](#system-requirements--运行要求)

---

## 为什么做 FocusStage？ / Why FocusStage?

传统的 AI 分轨工具（如 UVR5 / Demucs）只能**离线处理本地音频文件**；而传统的自动闪避工具（如 Windows 通信 / OBS）在说话时只能**把整首歌一起压小或静音**。

**FocusStage** 利用你本机的 NVIDIA 显卡，在 ~1 秒内对**任意 Windows 音乐播放器正在播放的歌曲**（QQ 音乐、网易云音乐、Spotify、Apple Music、网页音乐等）进行实时神经网络人声/伴奏分离，带来「**只动主唱、不损伴奏**」的全新桌面听歌体验：

- **专注推远（Focus Mode）**：像《尼尔》动态音乐一样，把主唱温和推入温暖大厅并柔化刺耳齿音，完整保留原曲伴奏律动，写代码 / 读论文不抢脑内语音通道。
- **连麦 / 开会 20ms 只消原唱（Voice-Only Ducking）**：平时 100% 透明原声；当你开口或腾讯会议 / QQ / 微信 / Discord / Zoom / Teams 对面出声时，**20 毫秒内只抽走原唱、高清伴奏继续流畅播放**，聊完自然淡回。
- **双开自动感知（Auto-Focus + Voice Dual）**：切到 IDE / 文档 / 论文窗口自动渐进推远人声，切回休闲窗口自动回原声，同时叠加 20ms 连麦消原唱。
- **深夜护耳（Midnight Ear-Care）**：柔化刺耳高频与突发重鼓点，久戴耳机不累耳。
- **纯伴奏 KTV / 仅听纯人声 / 直通模式（Bypass）**：看视频或 MV 时一键零延迟直出。
- **蓝牙断连自动恢复 & 防止音质降级**：严格避开蓝牙 HFP 麦克风（防止耳机跌入 16kHz 单声道通话音质）；蓝牙走开断连、回来自动重连后 **< 0.3 秒免重载模型自动续播**。
- **复古宣纸 / 旧书牛皮纸悬浮胶囊**：可调透光率、旋转黑胶指示灯、系统媒体控制（SMTC）曲目显示与切歌、全局热键、静音节能 GPU 休眠。

> **English Summary**: FocusStage separates vocals and accompaniment in real time (~1s latency) on your local NVIDIA GPU from any Windows audio player via VB-CABLE. Instead of muting the whole song during meetings or switching to instrumental playlists while working, FocusStage smoothly pushes lead vocals back into a warm distant hall while you work, or ducks **only the singer's voice in 20ms** when you or someone on Zoom/Discord/Teams/Tencent Meeting speaks — leaving crisp accompaniment untouched. 100% local, zero cloud APIs, zero telemetry.

---

## 隐私与安全承诺 / Privacy First

详见 [PRIVACY.md](PRIVACY.md)：
- **运行期零联网**：除首次自行运行 `tools/download_models.py` 下载开源模型外，`src/focus_stage/` 无任何网络请求或遥测代码，可完全断网使用。
- **物理麦克风按需开启（Lazy Open）**：仅在切换至「连麦 / 双开」模式时才打开内置物理麦克风，切回其它模式（含直通）立即关闭释放硬件；仅在内存计算人声频段响度，**绝不录音、绝不转文字**；也可在托盘「隐私控制」中完全禁用物理麦克风（注：由于 Windows 将虚拟声卡 `CABLE Output` 音乐采集流也归类为录音设备，任务栏仍会亮起系统采集图标，详见 `PRIVACY.md`）。
- **零键盘监听**：专注感知仅使用 Windows `GetLastInputInfo()` 空闲时间戳与前台进程名，**零键盘钩子、零 `GetAsyncKeyState` 轮询**，从 API 层面不可能得知按键内容；浏览器标签页标题匹配亦可一键关闭。

---

## 系统要求 / System Requirements

- **OS**：Windows 10 / 11 (64-bit)
- **GPU**：NVIDIA CUDA 显卡（推荐 6 GB+ 显存，如 RTX 3060 / 4060 / 4070 / 5060 等；CUDA 12.8 需较新 NVIDIA 驱动 >= 570）
- **虚拟声卡**：[VB-CABLE Virtual Audio Device](https://vb-audio.com/Cable/)（由 VB-Audio Software 提供的免费 Donationware，需前往官网自行下载安装）

---

## 快速开始 / Quick Start

### 1. 安装虚拟声卡（VB-CABLE）
1. 前往 [VB-Audio 官网](https://vb-audio.com/Cable/) 下载并解压 `VBCABLE_Driver_Pack`，右键以**管理员身份**运行 `VBCABLE_Setup_x64.exe` 安装（安装后建议重启一次电脑）。
2. **重要检查**：打开「Windows 设置 → 系统 → 声音」，确保系统的**默认输入（麦克风）**仍为你原本的麦克风（如 Realtek 麦克风阵列），不要留在 `CABLE Output`。
3. 打开你的音乐播放器（QQ 音乐 / 网易云音乐 / Spotify / foobar2000 等，或在 Windows 音量合成器里单独指定该应用的输出），将其**音频输出设备**设为 `CABLE Input (VB-Audio Virtual Cable)`。

### 2. 安装环境与下载开源模型（推荐 `uv`）
```powershell
# 1. 克隆仓库
git clone https://github.com/GXXSqly/focus-stage.git
cd focus-stage

# 2. 使用 uv 创建独立 Python 3.12 环境并安装依赖（约 2-3 GB，含 PyTorch CUDA）
uv sync

# 3. 下载开源分轨模型权重到 models_cache/（roformer 默认推荐；scnet 为 4 轨全能模型）
.venv\Scripts\python.exe tools\download_models.py roformer scnet
```

### 3. 启动 FocusStage
- **桌面悬浮条模式（推荐）**：双击根目录 `FocusStage.vbs`（无黑框）或运行：
  ```powershell
  .venv\Scripts\pythonw.exe -m focus_stage.gui
  ```
- **终端仪表盘 / 性能基准测试**：
  ```powershell
  .venv\Scripts\python.exe -m focus_stage.cli benchmark
  .venv\Scripts\python.exe -m focus_stage.cli run --model roformer
  ```

---

## 全局快捷键 / Global Hotkeys

| 快捷键 | 模式 / 功能 | 说明 |
| :--- | :--- | :--- |
| `Ctrl + Alt + 1` | **原声均衡** | 100% 透明无损原声（残差补偿误差 `~1e-7`） |
| `Ctrl + Alt + 2` | **专注模式** | 主唱立即温和推远（默认 50%，可自由调节） |
| `Ctrl + Alt + 3` | **连麦消原唱** | 开口或语音/会议软件出声 20ms 只压原唱，伴奏不断 |
| `Ctrl + Alt + 4` | **专注 + 连麦双开** | 干活窗口自动推远（默认上限 80%）+ 20ms 消原唱 |
| `Ctrl + Alt + 5` | **深夜护耳** | 柔化高频齿音与突发重鼓点 |
| `Ctrl + Alt + 6` | **纯伴奏 KTV** | 手动抽空主唱，只留伴奏 |
| `Ctrl + Alt + 7` | **仅听纯人声** | 只留清唱人声 |
| `Ctrl + Alt + B` | **直通模式 (Bypass)** | 零 AI 延迟直出（看视频 / MV 专用） |
| `Ctrl + Alt + H` | **显示 / 隐藏悬浮条** | 随时从右下角系统托盘呼出 |

---

## 内置模型对比 / Supported Local Models

| 模型 | 音轨 | 特点 | 参考耗时（RTX 5060 Laptop） | 显存占用 |
| :--- | :---: | :--- | :---: | :---: |
| **`roformer`**（默认） | 2 轨（人声 + 伴奏） | Mel-Band-RoFormer (BF16)，极高人声纯净度 | ~140 ms / 帧 | ~1.1 GB |
| **`scnet`** | 4 轨（鼓/贝斯/乐器/人声） | SCNet-Large (FP16)，速度快、低显存 | ~85–114 ms / 帧 | ~0.4 GB |
| **`vocals_ft` / `htdemucs`** | 2 轨 / 4 轨 | Meta HTDemucs，经典备选 | ~90 ms / 帧 | ~0.8 GB |

---

## Roadmap / 后续规划

- [ ] **v0.2 免虚拟声卡捕获**：引入 Windows 10/11 原生 `WASAPI Process Loopback`，无需手动安装 VB-Cable 即可直接抓取指定音乐播放器进程。
- [ ] **v0.2 极速流式小模型**：探索基于 ONNX / Causal 架构的 `< 200 ms` 超低延迟实时人声分离。
- [ ] **v0.3 跨显卡加速**：探索 DirectML / ROCm 推理支持，覆盖非 NVIDIA 显卡设备。

---

## License & Acknowledgments / 开源协议与致谢

本项目采用 [MIT License](LICENSE) 开源。  
第三方模型架构、开源权重与依赖库（包括 `BS-RoFormer`、`SCNet`、`Demucs`、`PySide6 (LGPL-3.0)`、`VB-CABLE` 等）的完整版权声明详见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)。
