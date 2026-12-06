<div align="center">

<img src="assets/logo.png" width="112" height="112" alt="FocusStage Logo" />

<h1>FocusStage</h1>

<p>
  <strong>本地 GPU 实时人声分离桌面听歌伴侣</strong><br />
  <sub>不改歌单、不关音乐——专注时推远主唱，开会连麦 20ms 只消原唱、伴奏不断</sub>
</p>

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/语言-简体中文-B85D3B?style=for-the-badge" alt="简体中文" /></a>
  <a href="README.en.md"><img src="https://img.shields.io/badge/Language-English-5C4B3B?style=for-the-badge" alt="Switch to English" /></a>
</p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-4D7C5B?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-6B5B7B?style=flat-square" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/GPU-NVIDIA%20CUDA-A67C2E?style=flat-square" alt="NVIDIA CUDA" />
  <img src="https://img.shields.io/badge/Python-3.12-3B2F26?style=flat-square" alt="Python 3.12" />
  <a href="PRIVACY.md"><img src="https://img.shields.io/badge/Privacy-100%25%20Local%20%26%20Offline-B85D3B?style=flat-square" alt="100% Local Offline" /></a>
</p>

<p>
  <a href="#-核心特色">核心特色</a> ·
  <a href="#-为什么与众不同">对比传统工具</a> ·
  <a href="#-工作原理">工作原理</a> ·
  <a href="#-快速开始">快速开始</a> ·
  <a href="#-隐私与安全承诺">隐私安全</a> ·
  <a href="#-全局快捷键">快捷键</a>
</p>

<br />

<img src="assets/preview.png" width="92%" alt="FocusStage 复古纸质桌面悬浮条实机预览" />

</div>

<br />

---

## ✨ 核心特色

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>🎧 专注模式 · 只推远主唱</h3>
      <p>写代码、读论文时，歌词总在抢脑内的语音思考通道？开启专注模式后，像《尼尔》动态音乐一样将主唱温和推入温暖大厅并柔化刺耳齿音，<b>100% 保留原曲伴奏与律动</b>，继续听你最爱的流行歌而不分心。</p>
    </td>
    <td width="50%" valign="top">
      <h3>🎙️ 连麦 / 开会 · 20ms 只消原唱</h3>
      <p>平时透明无损原声；一旦你开口，或<b>腾讯会议 / QQ / 微信 / Discord / Zoom / Teams</b> 对面出声，<b>20 毫秒内只抽走原唱、高清伴奏继续流畅播放</b>，聊完自然淡回——告别传统闪避把整首歌压哑。</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🧠 润物细无声 · 连续心流感知</h3>
      <p>按工作内容自动分级（写作/编码 &gt; 文献阅读 &gt; 轻度办公 &gt; 放松），结合系统活跃密度、心流时长积分与碎片切屏抑制，<b>平滑无级推远人声</b>；平时不连麦时<b>物理麦彻底关闭</b>，旁边人说话零误触。</p>
    </td>
    <td width="50%" valign="top">
      <h3>📻 复古纸质美学 · 蓝牙无感续播</h3>
      <p>宣纸暖白 / 旧书牛皮双纸色、可调透光率、旋转黑胶指示灯与系统曲目联动；严格避开蓝牙 HFP 麦克风保真音质，<b>耳机走开断连再重连后 &lt; 0.3 秒免重载模型自动续播</b>。</p>
    </td>
  </tr>
</table>

---

## ⚡ 为什么与众不同？

| 能力维度 | 离线分轨工具<br><sub>（UVR5 / Demucs-Gui）</sub> | 传统自动闪避<br><sub>（Windows 通信 / OBS）</sub> | **FocusStage** |
| :--- | :---: | :---: | :---: |
| 对任意在线播放器**实时生效**（QQ 音乐 / 网易云 / Spotify 等） | ❌ 需本地文件离线渲染 | ✅ | ✅ **~1 秒实时流式分轨** |
| 开会 / 说话时**只抽走主唱、保留完整伴奏** | ❌ | ❌ 整首歌一起变哑 | ✅ **20ms 局部人声闪避** |
| 写代码 / 看论文**自动推远人声**、切走回原声 | ❌ | ❌ | ✅ **《尼尔》式大厅推远** |
| 原声模式透明无损、深夜护耳、静音 GPU 自动休眠 | — | — | ✅ **残差补偿误差 `~1e-7`** |
| **100% 本地免费离线**，无订阅与云端上传 | ✅ | ✅ | ✅ **零联网、零遥测** |

---

## 🔊 工作原理

```mermaid
flowchart LR
    A["任意音乐播放器<br/>QQ音乐 / 网易云 / Spotify / 浏览器"] --> B["Windows 原生单进程直抓<br/>WASAPI Process Loopback（免装驱动）"]
    B --> C["FocusStage 本地 GPU 实时分轨<br/>Mel-Band RoFormer / SCNet-Large"]
    D["隐私感知模块<br/>前台窗口 + 20ms 语音电平"] -.-> E["20ms 实时混音器<br/>大厅推远 · 只消原唱 · 深夜护耳"]
    C --> E
    E --> F["你的耳机 / 扬声器<br/>蓝牙断连自动重连"]
```

---

## 🚀 快速开始

### 运行要求
- **操作系统**：Windows 10 (2004+) / Windows 11（64 位）
- **显卡**：NVIDIA CUDA 显卡（推荐 6 GB+ 显存，如 RTX 3060 / 4060 / 4070 / 5060 等；CUDA 12.8 需驱动 `>= 570`）
- **虚拟声卡**：**默认无需安装！**（v0.2 原生支持 Windows 单进程直抓；同时完整保留 [VB-CABLE](https://vb-audio.com/Cable/) 传统兼容模式）

### 3 步上手

**第 1 步：克隆项目并自动安装环境（推荐 [`uv`](https://docs.astral.sh/uv/)）**
```powershell
git clone https://github.com/GXXSqly/focus-stage.git
cd focus-stage

# 1. 一键创建隔离的 Python 3.12 环境与 PyTorch CUDA 依赖
uv sync

# 2. 下载开源 SOTA 分轨模型权重到 models_cache/
.venv\Scripts\python.exe tools\download_models.py roformer scnet
```

**第 2 步：配置播放器防回音输出（免 VB-Cable）**
- 戴上耳机后，打开音乐播放器（QQ 音乐 / 网易云 / Spotify 等），在播放器设置或 **Windows 音量合成器** 中，将其输出指向电脑上**未在使用的副输出端**（例如已静音的笔记本自带 `扬声器 (Realtek)` 或显示器音频；若之前装过 VB-CABLE 指向 `CABLE Input` 亦可直接沿用）。
- FocusStage 会自动单进程直抓该播放器（哪怕副扬声器已硬件静音也能抓到 100% 满音量！），再把分轨后的声音无回音地送到你的耳机。

> [!TIP]
> 如果播放器与耳机共用同一未静音输出端，FocusStage 面板会自动弹出温和的防回音提示，随时指引你一键切换。

**第 3 步：启动 FocusStage**
- **桌面悬浮条（推荐）**：直接双击项目根目录的 `FocusStage.vbs`（无黑框启动），在展开面板或托盘 **「抓取音源」** 中可随时切换自动识别 / 指定任意播放器 / VB-Cable 模式。
- 或在终端运行：
  ```powershell
  .venv\Scripts\pythonw.exe -m focus_stage.gui
  ```

---

## 🔒 隐私与安全承诺

> [!TIP]
> **源码级可验证的 100% 本地离线**：除首次手动执行 `tools/download_models.py` 下载开源模型外，`src/focus_stage/` 中**没有任何网络请求库或遥测代码**。你甚至可以用 Windows 防火墙彻底断掉 FocusStage 的网络权限，所有功能 100% 正常运行。

- **零键盘监听**：连续心流感知仅定期观察 Windows `GetLastInputInfo().dwTime` 系统空闲时间戳刷新密度 + 前台程序名，**零键盘钩子、零 `GetAsyncKeyState` 轮询**，从系统 API 层面不可能得知按了什么键；托盘「隐私控制」中还可一键关闭浏览器标题读取。
- **通话态自动门控物理麦（默认）**：默认使用 Windows 原生单进程直抓，且内置物理麦**仅在检测到腾讯会议 / QQ / 微信 / Discord 等真正处于语音通话时才自动按需开启**——平时即便常挂「双开」模式，物理麦也 **100% 关闭**（任务栏零麦克风图标、室友/同事聊天与敲键盘零误触）；仅在内存计算响度，**绝不录音、绝不转文字**，并支持在托盘 3 档切换（仅通话自动开麦 / 完全禁用物理麦 / 始终监听）。详见 [**PRIVACY.md**](PRIVACY.md)。

---

## ⌨️ 全局快捷键

| 快捷键 | 模式 / 操作 | 效果说明 |
| :---: | :--- | :--- |
| `Ctrl + Alt + 1` | **原声均衡** | 100% 透明无损原声 |
| `Ctrl + Alt + 2` | **专注模式** | 主唱立刻温和推远（默认 50%，伴奏完整保留） |
| `Ctrl + Alt + 3` | **连麦消原唱** | 开口或语音 / 会议出声 20ms 只消原唱 |
| `Ctrl + Alt + 4` | **专注 + 连麦双开** | 干活窗口自动推远（默认上限 80%）+ 20ms 只消原唱 |
| `Ctrl + Alt + 5` | **深夜护耳** | 柔化刺耳高频齿音与突袭重鼓点 |
| `Ctrl + Alt + 6` | **纯伴奏 KTV** | 手动彻底抽空主唱，只留伴奏 |
| `Ctrl + Alt + 7` | **仅听纯人声** | 只留主唱清唱 |
| `Ctrl + Alt + B` | **直通模式 (Bypass)** | 零 AI 延迟直出（看视频 / MV 专用，同时释放物理麦） |
| `Ctrl + Alt + H` | **显示 / 隐藏悬浮条** | 随时从右下角系统托盘呼出 |

---

## 📊 支持的本地分轨模型

| 模型 | 音轨 | 适用场景 | 显存占用 | 延迟特性 |
| :--- | :---: | :--- | :---: | :--- |
| **`scnet`**（默认推荐） | 4 轨（鼓 / 贝斯 / 乐器 / 人声） | **SCNet-Large (FP16)**，轻装省卡、真 4 轨护耳 | ~0.4–0.6 GB（休眠释放至 ~0.15 GB） | 均衡防卡 ~1.1s / 极速 ~0.8s |
| **`roformer`** | 2 轨（人声 + 伴奏） | **Mel-Band-RoFormer (BF16)**，发烧极致清唱纯净度 | ~1.3 GB（休眠释放至 ~0.15 GB） | 均衡防卡 ~1.1s / 极速 ~0.8s |
| **`vocals_ft` / `htdemucs`** | 2 轨 / 4 轨 | **Meta HTDemucs**，经典稳定备选 | ~0.8 GB | 均衡 ~1.0s |

<details>
<summary><b>🛠️ 进阶：终端仪表盘与显卡实时性能基准测试（点击展开）</b></summary>

```powershell
# 实测本机 NVIDIA 显卡的滑动窗实时推理耗时与 RTF
.venv\Scripts\python.exe -m focus_stage.cli benchmark

# 查看本机 WASAPI 音频设备（自动识别 VB-Cable、蓝牙立体声与安全内置麦）
.venv\Scripts\python.exe -m focus_stage.cli devices

# 使用终端实时仪表盘运行（无 GUI）
.venv\Scripts\python.exe -m focus_stage.cli run --model roformer
```

</details>

---

## 🗺️ Roadmap

- [x] **v0.2 免虚拟声卡单进程直抓**：接入 Windows 10/11 原生 `WASAPI Process Loopback`，无需 VB-CABLE 即可捕获指定播放器，非连麦模式彻底消除任务栏麦克风图标。
- [x] **v0.3 四维润物心流 & 通话门控隐私麦**：按软件/内容认知负荷连续平滑推远，非通话期物理麦默认完全关闭、杜绝室友/键盘误触。
- [x] **v0.4 0% GPU 同轴零跳秒休眠 & 蓝牙时钟漂移防卡**：原声/直通/双开放松态自动 `0% GPU` 休眠并卸载模型权重释放显存；同轴 OLA 零跳秒无缝唤醒 + 20ms 中置人声瞬压桥接 + 自适应三次样条 ASRC 彻底消除长时间蓝牙时钟漂移欠载。
- [ ] **v0.5 跨显卡轻量化支持**：探索 DirectML / ONNX Runtime 后端，支持非 NVIDIA 显卡与核显轻薄本。
- [ ] **v0.5 超低延迟因果流式分轨**：探索 `< 200 ms` 因果流式架构，进一步降低切歌与视频同步延迟。

---

## 📄 开源协议与致谢

本项目基于 [**MIT License**](LICENSE) 开源。  
第三方模型架构、开源权重与依赖库（`BS-RoFormer`、`SCNet`、`Demucs`、`PySide6 (LGPL-3.0)`、`VB-CABLE` 等）的完整版权与致谢请见 [**THIRD_PARTY_LICENSES.md**](THIRD_PARTY_LICENSES.md)。
