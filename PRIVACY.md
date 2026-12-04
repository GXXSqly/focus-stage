# FocusStage Privacy & Security Architecture / 隐私与安全透明说明

FocusStage is designed from day one to be **100% local, offline, and verifiable**. You should never have to trust a desktop audio companion blindly — every privacy claim below can be verified directly in our source code.

FocusStage 从设计之初就坚持 **100% 本地离线运行、零云端上传、源码可核验**。你无需盲目信任本软件，以下每一条承诺都可以直接在源码中验证。

---

## 1. Zero Network Activity at Runtime / 运行期零联网

- `src/focus_stage/` contains **zero** telemetry, **zero** analytics, **zero** auto-updaters, and **zero** HTTP/socket calls (`requests`, `urllib`, `httpx`, `socket` are never used).
- The **only** network script in this repository is `tools/download_models.py`, which you run once to download open-source model weights from Hugging Face / GitHub Releases.
- **Verification**: You may completely block FocusStage in Windows Firewall (or disconnect from the internet); every audio feature continues working identically.

```powershell
# Self-audit: verify zero network client imports in src/focus_stage/
Select-String -Path "src\focus_stage\*.py" -Pattern "requests|urllib|httpx|aiohttp|socket|http\.client"
```

---

## 2. Exact Windows APIs Used & Why / 系统 API 调用透明清单

| Feature / 功能 | Windows API / Library | What Is Read / 读取内容 | What Is NEVER Done / 绝不做的事 |
| :--- | :--- | :--- | :--- |
| **Voice-Chat Mic Ducking**<br>连麦开口 20ms 消原唱 | `sounddevice` (`WASAPI` built-in mic) | Computes a single scalar RMS loudness (dB) over 250–3400 Hz in memory, then discards PCM samples immediately.<br>仅在内存计算人声频段响度数值（dB），原始波形立即丢弃。 | **Lazy Open（物理麦按需开启）**：非「连麦 / 双开」模式（含直通模式）彻底关闭物理麦克风硬件。<br>绝不录音、绝不写磁盘、绝不做语音识别。<br>可在托盘「隐私控制」中完全禁用物理麦克风。 |

> **FAQ: Why does the Windows taskbar still show a microphone icon in Original / Focus mode?**  
> **常见问题：为什么在「原声 / 专注」模式下，Windows 任务栏仍会显示麦克风图标？**  
> Windows categorizes *all* WASAPI Recording/Capture endpoints under the "Microphone" privacy indicator — including **`CABLE Output (VB-Audio Virtual Cable)`**, which FocusStage reads continuously to receive your music player's audio stream. Your **physical microphone** (e.g., Realtek Microphone Array) IS completely closed and released whenever you are not in Voice/Dual mode. Planned v0.2 `WASAPI Process Loopback` support will remove the VB-Cable capture dependency and eliminate this taskbar indicator in non-voice modes altogether.
| **Meeting / Voice App Detection**<br>腾讯会议 / QQ / 微信 / Discord 检测 | `pycaw` (`IAudioMeterInformation.GetPeakValue`) | Reads only a `0.0–1.0` peak volume float from known voice app sessions.<br>仅读取语音软件会话的 `0.0–1.0` 电平跳动值。 | **绝不抓取或监听任何通话语音内容**。 |
| **Auto-Focus Window Sensing**<br>双开模式自动感知专注 | `GetForegroundWindow`, `GetLastInputInfo`, `psutil` | Checks foreground executable name + OS idle timestamp (`GetLastInputInfo`). Optionally checks browser tab title keywords.<br>仅检测前台程序名 + 系统空闲时间戳（可选匹配浏览器工作标签词）。 | **零键盘钩子、零 `GetAsyncKeyState` 按键探测**。<br>`GetLastInputInfo` 仅返回系统最后活动时间，从 API 层面不可能得知按了什么键。<br>可在托盘「隐私控制」中关闭浏览器标题读取。 |
| **Now-Playing Track & Transport**<br>当前曲目显示与切歌 | Windows `SMTC` (`winrt.windows.media.control`) | Reads current playing song title / artist from Windows Media Controls. | 仅用于界面显示，不记录听歌历史、不上传。 |
| **Global Hotkeys**<br>全局快捷键 | `RegisterHotKey` (`Ctrl+Alt+1..7/B/H`) | Only receives OS notifications for those exact shortcut combinations. | 不监听其它任何按键输入。 |

---

## 3. Local Files Touched / 本地读写文件清单

FocusStage only writes to its own project directory (plus an optional Windows shortcut if you explicitly click it):
1. `focus_stage_config.json`: Your UI & audio preferences (preset, opacity, paper tone, device choice).
2. `focus_stage.log`: Python runtime warning/error log (capped at 200 KB, never logs audio, window titles, or keystrokes).
3. `models_cache/`: Cached open-source neural network weights downloaded by `tools/download_models.py`.
4. Optional `Desktop\FocusStage.lnk` / `Startup\FocusStage.lnk`: Created **only** when you explicitly toggle desktop shortcut or autostart in the tray menu.

---

## 4. Copyright & Music Player Compliance / 音乐软件与版权合规

- FocusStage **does not** hook, inject, patch, or decrypt any music player (QQ Music, NetEase Cloud Music, Spotify, Apple Music, etc.).
- FocusStage **does not** bypass DRM and **does not** record, save, or export separated stems from streaming playback.
- All audio processing happens strictly in volatile RAM along standard Windows audio routing (`WASAPI`).
