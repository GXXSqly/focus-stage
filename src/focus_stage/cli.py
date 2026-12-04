"""Interactive CLI for FocusStage Phase 2 (Focus Auto-Hall + 20ms Voice Ducking + Midnight Ear Care)."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
import queue
import sys
import threading
import time
from typing import Optional

import numpy as np
import soundfile as sf
import torch
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from focus_stage.audio_devices import (
    find_preferred_playback_device,
    find_vbcable_capture_device,
    list_audio_devices,
)
from focus_stage.engine import FocusStageEngine
from focus_stage.mixer import PRESETS
from focus_stage.separator import StreamingConfig, StreamingDemucsSeparator
from focus_stage.voice_monitor import find_safe_builtin_mic, is_windows_default_mic_vbcable

console = Console()


def _disable_windows_quick_edit() -> None:
    """Prevent clicking inside cmd.exe / Windows Console from freezing the main keyboard loop."""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        STD_INPUT_HANDLE = -10
        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080
        handle = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        mode = wintypes.DWORD()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            new_mode = (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
            kernel32.SetConsoleMode(handle, new_mode)
    except Exception:
        pass


class _WindowsGlobalHotkeyListener:
    """Registers Ctrl+Alt+1..7 and Ctrl+Alt+B globally so switching works inside QQ Music / Tencent Meeting."""

    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(self, action_queue: queue.Queue[str]) -> None:
        self._queue = action_queue
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self.active = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        ready = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(ready,), name="FocusStage-GlobalHotkeys", daemon=True
        )
        self._thread.start()
        ready.wait(timeout=1.5)
        return self.active

    def stop(self) -> None:
        if sys.platform == "win32" and self._thread_id is not None:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _run(self, ready: threading.Event) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        mods = self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT
        bindings = {
            1: (ord("1"), "1"),
            2: (ord("2"), "2"),
            3: (ord("3"), "3"),
            4: (ord("4"), "4"),
            5: (ord("5"), "5"),
            6: (ord("6"), "6"),
            7: (ord("7"), "7"),
            8: (ord("B"), "b"),
        }
        registered_ids = []
        for hk_id, (vk, _) in bindings.items():
            if user32.RegisterHotKey(None, hk_id, mods, vk):
                registered_ids.append(hk_id)

        self.active = len(registered_ids) > 0
        ready.set()

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    if hk_id in bindings:
                        self._queue.put(bindings[hk_id][1])
        finally:
            for hk_id in registered_ids:
                user32.UnregisterHotKey(None, hk_id)


def cmd_devices(args: argparse.Namespace) -> int:
    devs = list_audio_devices(wasapi_only=args.wasapi_only)
    table = Table(title="本机音频设备列表（FocusStage 推荐优先 WASAPI）")
    table.add_column("ID", justify="right", style="cyan")
    table.add_column("驱动接口", style="magenta")
    table.add_column("设备名称", style="white")
    table.add_column("输入/输出", justify="center")
    table.add_column("采样率", justify="right")
    table.add_column("标签", style="green")

    for d in devs:
        tags = []
        if d.is_vbcable_input:
            tags.append("★ VB-Cable 采集端")
        if d.is_vbcable_output:
            tags.append("QQ音乐输出端")
        if d.is_bluetooth_hint and d.max_output_channels >= 2:
            tags.append("蓝牙立体声")
        if d.is_hands_free:
            tags.append("[red]免提低音质(自动避开)[/red]")
        if "realtek" in d.name.lower() and d.max_input_channels >= 1:
            tags.append("★ 连麦安全内置麦")
        table.add_row(
            str(d.index),
            d.hostapi_name,
            d.name,
            f"{d.max_input_channels} / {d.max_output_channels}",
            f"{d.default_samplerate} Hz",
            " ".join(tags),
        )

    console.print(table)

    vb = find_vbcable_capture_device()
    pb = find_preferred_playback_device()
    mic = find_safe_builtin_mic()
    console.print()
    if vb:
        console.print(f"[green]✔ 音乐采集（VB-Cable）：[/green][{vb.index}] {vb.name} ({vb.default_samplerate} Hz)")
    else:
        console.print("[yellow]⚠ 尚未检测到 VB-Cable 虚拟声卡（CABLE Output）[/yellow]")

    if pb:
        console.print(f"[green]✔ 耳机/扬声器输出：[/green][{pb.index}] {pb.name} ({pb.default_samplerate} Hz)")
    if mic:
        console.print(f"[green]✔ 连麦检测麦克风（已避开蓝牙免提）：[/green][{mic.index}] {mic.name} ({mic.default_samplerate} Hz)")
    if is_windows_default_mic_vbcable():
        console.print(
            "[bold red]⚠ 警告：当前 Windows 默认麦克风是 CABLE Output！"
            "请去「Windows 设置 → 系统 → 声音 → 输入」改回「麦克风阵列 (Realtek)」，避免腾讯会议把歌传给对方！[/bold red]"
        )
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    console.print(Panel.fit("[bold cyan]FocusStage CUDA GPU 流式分轨基准测试[/bold cyan]"))
    if torch.cuda.is_available():
        cap = torch.cuda.get_device_capability(0)
        console.print(
            f"GPU: [bold green]{torch.cuda.get_device_name(0)}[/bold green] "
            f"| CUDA {torch.version.cuda} | sm_{cap[0]}{cap[1]} | PyTorch {torch.__version__}"
        )

    configs = [
        ("roformer / fp16 / win=3.0s / hop=0.28s", StreamingConfig(model_name="roformer", context_sec=3.0, hop_sec=0.28, lookahead_sec=0.25, fade_sec=0.10, precision="fp16")),
        ("scnet / fp16 / 4轨 / win=4.0s / hop=0.28s", StreamingConfig(model_name="scnet", context_sec=4.0, hop_sec=0.28, lookahead_sec=0.25, fade_sec=0.10, precision="fp16")),
        ("scnet / fp16 / 4轨极速 / win=2.5s / hop=0.20s", StreamingConfig(model_name="scnet", context_sec=2.5, hop_sec=0.20, lookahead_sec=0.15, fade_sec=0.08, precision="fp16")),
    ]

    table = Table(title="GPU 滑动窗 Overlap-Add 实时性能实测")
    table.add_column("配置方案", style="cyan")
    table.add_column("单帧平均耗时", justify="right")
    table.add_column("单帧最大耗时", justify="right")
    table.add_column("RTF", justify="right")
    table.add_column("算法延迟", justify="right")
    table.add_column("显存峰值", justify="right")

    rng = np.random.default_rng(42)
    for label, cfg in configs:
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
        sep = StreamingDemucsSeparator(cfg)
        sep.warmup(runs=2)
        dummy = (rng.standard_normal((sep.window_samples, 2)).astype(np.float32)) * 0.15
        times = [sep.process_window(dummy)[1] for _ in range(args.iters)]
        avg_ms = float(np.mean(times))
        max_ms = float(np.max(times))
        rtf = avg_ms / (cfg.hop_sec * 1000.0)
        lat_ms = sep.algorithmic_latency_sec * 1000.0 + avg_ms
        mem_mb = torch.cuda.max_memory_allocated() / (1024 * 1024) if torch.cuda.is_available() else 0.0
        table.add_row(label, f"{avg_ms:.1f} ms", f"{max_ms:.1f} ms", f"{rtf:.3f}", f"{lat_ms:.0f} ms", f"{mem_mb:.0f} MB")
        del sep
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    console.print(table)
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    audio, sr = sf.read(args.input_file, dtype="float32", always_2d=True)
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    elif audio.shape[1] > 2:
        audio = audio[:, :2]

    cfg = StreamingConfig(
        model_name=args.model,
        hop_sec=args.hop,
        lookahead_sec=args.lookahead,
        fade_sec=args.fade,
        precision=args.precision,
    )
    sep = StreamingDemucsSeparator(cfg)
    sep.warmup(runs=2)

    if sr != sep.samplerate:
        import soxr

        audio = soxr.resample(audio, sr, sep.samplerate, quality="HQ").astype(np.float32)
        sr = sep.samplerate

    win = sep.window_samples
    hop = sep.hop_samples
    padded = np.concatenate([np.zeros((win, 2), dtype=np.float32), audio, np.zeros((hop * 2, 2), dtype=np.float32)], axis=0)

    out_chunks = []
    infer_times = []
    for end in range(win, padded.shape[0] + 1, hop):
        emitted, ms = sep.process_window(padded[end - win : end])
        out_chunks.append(emitted)
        infer_times.append(ms)

    full_stems = np.concatenate(out_chunks, axis=0)
    os.makedirs(args.out_dir, exist_ok=True)
    vocals = full_stems[:, 3, :]
    accompaniment = full_stems[:, 0, :] + full_stems[:, 1, :] + full_stems[:, 2, :] + full_stems[:, 4, :]
    sf.write(os.path.join(args.out_dir, "stream_vocals.wav"), vocals, sr)
    sf.write(os.path.join(args.out_dir, "stream_accompaniment.wav"), accompaniment, sr)
    sf.write(os.path.join(args.out_dir, "stream_reconstructed.wav"), accompaniment + vocals, sr)
    console.print(f"[green]✔ 渲染完成！平均 {np.mean(infer_times):.1f} ms/帧，输出目录：{os.path.abspath(args.out_dir)}[/green]")
    return 0


def _bar(val: float, color: str = "green", width: int = 14) -> str:
    clamped = max(0.0, min(val, 1.0))
    filled = int(round(clamped * width))
    return f"[{color}]{'█' * filled}[/{color}][dim]{'░' * (width - filled)}[/dim] {int(round(val * 100)):>3d}%"


def _build_dashboard(engine: FocusStageEngine, last_action: str, global_hk_ok: bool) -> Panel:
    t = engine.get_telemetry()
    m = engine.mixer.snapshot() if engine.mixer else {}
    f = engine.focus_monitor.snapshot()
    v = engine.voice_monitor.snapshot()

    if t.last_error:
        status_badge = f"[bold red]{t.last_error}[/bold red]"
    elif m.get("bypass"):
        status_badge = "[bold yellow]直通模式 (Bypass · 看视频零 AI 延迟)[/bold yellow]"
    elif t.gpu_sleeping:
        status_badge = "[dim cyan]静音节能休眠（等待音乐播放）[/dim cyan]"
    else:
        status_badge = f"[bold green]{engine.gpu_label} 实时分轨运行中 ({t.model_name})[/bold green]"

    outer = Table.grid(padding=(0, 0))

    # Critical safety alert if Windows default mic is still VB-Cable!
    if v.vbcable_default_mic_warn:
        outer.add_row(
            Panel(
                "[bold white on red] ⚠ 重要提醒：Windows 系统默认麦克风当前仍是 CABLE Output！ [/bold white on red]\n"
                "[yellow]请立刻去「Windows 设置 → 系统 → 声音 → 输入」改回「麦克风阵列 (Realtek)」，\n"
                "否则开腾讯会议 / QQ / 微信时对方会听到你的歌而不是你的说话声！改完后本提示会自动消失。[/yellow]",
                border_style="red",
            )
        )

    info_table = Table.grid(padding=(0, 2))
    info_table.add_column(style="bold cyan", justify="right", width=14)
    info_table.add_column()
    info_table.add_row("运行状态", f"{status_badge}  [dim]{time.strftime('%H:%M:%S')}[/dim]")
    info_table.add_row("当前模式", f"[bold white]{m.get('preset', '-')}[/bold white]   [dim]最近操作：{last_action}[/dim]")
    info_table.add_row("音频链路", f"{t.input_device} → {t.output_device}")
    info_table.add_row(
        "GPU 与缓冲",
        f"单帧 {t.infer_ms_avg:.0f} ms (RTF {t.rtf:.2f}) | 算法延迟 {t.algo_latency_ms:.0f} ms | 缓冲 {t.out_buffer_ms:.0f} ms | 欠载 {t.out_underruns}",
    )
    outer.add_row(info_table)
    outer.add_row(Text(""))

    # Phase 2 Smart Monitors section
    smart_table = Table.grid(padding=(0, 2))
    smart_table.add_column(style="bold magenta", justify="right", width=14)
    smart_table.add_column()

    # Focus status
    if f.enabled:
        app_hint = f"{f.app_name or '未知'}" + (" [green](干活窗口)[/green]" if f.is_work_app else " [dim](休息/聊天)[/dim]")
        focus_detail = (
            f"{_bar(f.effective_amount, 'cyan', 12)}  "
            f"[bold]{f.state_label}[/bold]\n"
            f"[dim]当前窗口：{app_hint} | 打字节拍：{f.typing_kpm:.0f} 键/分 | 推远深度：{int(f.depth*100)}% (按 , / . 调节)[/dim]"
        )
    else:
        focus_detail = "[dim]未开启（按 2 或 4 启用自动专注 · 尼尔风大厅推远）[/dim]"
    smart_table.add_row("🧠 专注感知", focus_detail)

    # Voice ducking status
    if v.enabled:
        if v.ducking_active:
            who = []
            if v.mic_speaking:
                who.append("你在说话")
            if v.remote_speaking:
                who.append(f"对方说话({v.remote_app_name})")
            who_str = " + ".join(who) if who else "防抖保持中"
            duck_badge = f"[bold red]● 正在 20ms 压低原唱！({who_str})[/bold red]"
        else:
            duck_badge = "[green]○ 监听待命中（开口或腾讯会议/QQ/微信出声即瞬压原唱）[/green]"
        voice_detail = (
            f"{duck_badge}\n"
            f"[dim]本机麦：{v.mic_device_name} ({v.mic_db:.0f} dB / 底噪 {v.mic_noise_floor_db:.0f} dB) | "
            f"语音软件电平：{v.remote_peak:.3f}[/dim]"
        )
    else:
        voice_detail = "[dim]未开启（按 3 或 4 启用连麦 20ms 自动只消原唱）[/dim]"
    smart_table.add_row("🎙️ 连麦消原唱", voice_detail)

    # Midnight status
    if m.get("midnight", 0.0) > 0.05:
        smart_table.add_row("🌙 深夜护耳", f"[bold yellow]已开启[/bold yellow]（柔和高频滚降 + 突发鼓点柔和压限）")

    outer.add_row(smart_table)
    outer.add_row(Text(""))

    # Real-time mix output bars
    mix_table = Table.grid(padding=(0, 2))
    mix_table.add_column(style="bold white", justify="right", width=14)
    mix_table.add_column()
    mix_table.add_row("🎤 主唱实时", _bar(m.get("effective_vocals", 1.0), "yellow" if v.ducking_active else "green"))
    mix_table.add_row("🎹 伴奏实时", _bar(m.get("other", 1.0), "green"))
    outer.add_row(mix_table)
    outer.add_row(Text(""))

    hk_line = (
        "[bold green]全局热键（在 QQ 音乐 / 腾讯会议里直接按也生效）：[/bold green]"
        "Ctrl+Alt+1~7 切模式 | Ctrl+Alt+B 切直通"
        if global_hk_ok
        else "[yellow]全局热键未注册，请在控制台窗口内按键[/yellow]"
    )
    controls = Text.from_markup(
        f"{hk_line}\n"
        "[bold yellow]模式快捷：[/bold yellow]"
        "[1]原声  [2]专注干活  [3]连麦消原唱  [4]专注+连麦双开  [5]深夜护耳  [6]纯伴奏  [7]纯人声  [b]直通\n"
        "[bold yellow]细调控制：[/bold yellow]"
        "[f]切换手动强制专注  [m]独立开关连麦压人声  [, / .]调专注推远深度  [[ / ]]调主唱  [- / =]调伴奏  [q]退出"
    )
    outer.add_row(controls)

    return Panel(outer, title="[bold cyan]FocusStage 阶段 2 · 专注 / 连麦声场伴侣[/bold cyan]", border_style="cyan")


LATENCY_PROFILES: dict[str, tuple[float, float, float]] = {
    "fast": (0.20, 0.15, 0.08),
    "balanced": (0.28, 0.25, 0.10),
    "studio": (0.45, 0.45, 0.18),
}


def cmd_run(args: argparse.Namespace) -> int:
    _disable_windows_quick_edit()

    p_hop, p_la, p_fade = LATENCY_PROFILES[args.latency]
    hop = args.hop if args.hop is not None else p_hop
    lookahead = args.lookahead if args.lookahead is not None else p_la
    fade = args.fade if args.fade is not None else p_fade
    context = args.context

    if args.model == "roformer" and context is None:
        context = 2.2 if args.latency == "fast" else (3.0 if args.latency == "balanced" else 4.5)
    elif args.model == "scnet" and context is None:
        context = 2.5 if args.latency == "fast" else (4.0 if args.latency == "balanced" else 6.0)

    if args.model == "htdemucs_pro" and hop < 0.40:
        console.print("[yellow]提示：htdemucs_pro 双模型单帧约 190ms，自动将 hop 调整为 0.40s 以防卡顿。[/yellow]")
        hop = 0.40

    cfg = StreamingConfig(
        model_name=args.model,
        hop_sec=hop,
        lookahead_sec=lookahead,
        fade_sec=fade,
        context_sec=context,
        precision=args.precision,
    )
    engine = FocusStageEngine(
        streaming_config=cfg,
        input_device_spec=args.input,
        output_device_spec=args.output,
        mic_keyword=args.mic,
        capture_mode=args.capture,
        capture_process_name=args.process,
        input_file=args.file,
        loop_file=not args.no_loop,
    )

    try:
        engine.start(status_cb=lambda msg: console.print(f"[cyan]•[/cyan] {msg}"))
    except Exception as exc:
        console.print(f"[bold red]启动失败：[/bold red]{exc}")
        return 1

    last_action = f"已启动（模型 {args.model}）"
    if args.preset in PRESETS:
        p = engine.apply_preset(args.preset)
        last_action = f"初始模式：{p.name}"

    action_q: queue.Queue[str] = queue.Queue()
    global_hk = _WindowsGlobalHotkeyListener(action_q)
    global_hk_ok = global_hk.start()

    use_msvcrt = sys.platform == "win32"
    if use_msvcrt:
        import msvcrt

    def _handle_key(ch: str, source: str) -> bool:
        nonlocal last_action
        assert engine.mixer is not None
        if ch in PRESETS:
            p = engine.apply_preset(ch)
            last_action = f"[{source}] 切换 → {p.name}"
        elif ch == "b":
            bp = engine.mixer.toggle_bypass()
            last_action = f"[{source}] {'开启直通 Bypass' if bp else '恢复实时分轨'}"
        elif ch == "f":
            cur = engine.focus_monitor.snapshot().mode
            nxt = "force" if cur != "force" else "auto"
            engine.focus_monitor.set_mode(nxt)
            last_action = f"[{source}] 专注模式 → {'手动强制推远' if nxt == 'force' else '自动感知'}"
        elif ch == "m":
            nxt = not engine.voice_monitor.is_enabled()
            engine.voice_monitor.set_enabled(nxt)
            last_action = f"[{source}] 连麦 20ms 消原唱 → {'已开启' if nxt else '已关闭'}"
        elif ch == ",":
            d = engine.focus_monitor.nudge_depth(-0.10)
            last_action = f"[{source}] 专注推远深度 → {int(round(d * 100))}%"
        elif ch == ".":
            d = engine.focus_monitor.nudge_depth(+0.10)
            last_action = f"[{source}] 专注推远深度 → {int(round(d * 100))}%"
        elif ch == "[":
            v = engine.mixer.nudge_vocals(-0.10)
            last_action = f"[{source}] 主唱音量 → {int(round(v * 100))}%"
        elif ch == "]":
            v = engine.mixer.nudge_vocals(+0.10)
            last_action = f"[{source}] 主唱音量 → {int(round(v * 100))}%"
        elif ch == "-":
            v = engine.mixer.nudge_accompaniment(-0.10)
            last_action = f"[{source}] 伴奏音量 → {int(round(v * 100))}%"
        elif ch == "=":
            v = engine.mixer.nudge_accompaniment(+0.10)
            last_action = f"[{source}] 伴奏音量 → {int(round(v * 100))}%"
        elif ch == "q":
            return True
        return False

    try:
        with Live(
            _build_dashboard(engine, last_action, global_hk_ok),
            console=console,
            refresh_per_second=10,
            transient=False,
        ) as live:
            while True:
                while True:
                    try:
                        hk_ch = action_q.get_nowait()
                    except queue.Empty:
                        break
                    if _handle_key(hk_ch, "全局热键"):
                        return 0

                if use_msvcrt:
                    while msvcrt.kbhit():
                        ch = msvcrt.getwch().lower()
                        if _handle_key(ch, "按键"):
                            return 0

                live.update(_build_dashboard(engine, last_action, global_hk_ok))
                time.sleep(0.08)
    except KeyboardInterrupt:
        return 0
    finally:
        global_hk.stop()
        console.print("\n[dim]正在停止音频、监听与 GPU 引擎...[/dim]")
        engine.stop()
        console.print("[green]已安全退出。[/green]")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="focus-stage",
        description="FocusStage — 本地 GPU 实时专注 / 连麦声场伴侣",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gui = sub.add_parser("gui", help="启动复古纸质悬浮控条 + 系统托盘桌面版")
    p_gui.set_defaults(func=lambda _args: __import__("focus_stage.gui", fromlist=["launch_gui"]).launch_gui())

    p_dev = sub.add_parser("devices", help="查看本机音频设备（自动识别 VB-Cable、蓝牙立体声与安全内置麦）")
    p_dev.add_argument("--wasapi-only", action="store_true", help="只显示 WASAPI 设备")
    p_dev.set_defaults(func=cmd_devices)

    p_bench = sub.add_parser("benchmark", help="实测本地 GPU 实时流式分轨延迟与 RTF")
    p_bench.add_argument("--iters", type=int, default=6)
    p_bench.set_defaults(func=cmd_benchmark)

    p_render = sub.add_parser("render", help="离线流式渲染本地音频，检验接缝音质")
    p_render.add_argument("input_file")
    p_render.add_argument("--out-dir", default="out_stream_test")
    p_render.add_argument("--model", default="roformer", choices=["roformer", "scnet", "htdemucs", "vocals_ft", "htdemucs_pro"])
    p_render.add_argument("--hop", type=float, default=0.28)
    p_render.add_argument("--lookahead", type=float, default=0.25)
    p_render.add_argument("--fade", type=float, default=0.10)
    p_render.add_argument("--precision", choices=["fp16", "bf16", "fp32"], default="fp16")
    p_render.set_defaults(func=cmd_render)

    p_run = sub.add_parser("run", help="启动实时分轨与阶段 2 智能声场引擎")
    p_run.add_argument(
        "--model",
        default="roformer",
        choices=["roformer", "scnet", "htdemucs", "vocals_ft", "htdemucs_pro"],
        help="分轨模型：roformer(默认, MelBandRoformer纯人声天花板) / scnet(超快4轨新王) / vocals_ft / htdemucs / htdemucs_pro",
    )
    p_run.add_argument(
        "--latency",
        default="balanced",
        choices=["fast", "balanced", "studio"],
        help="延迟档位：fast(~0.6s) / balanced(默认 ~0.85s) / studio(~1.4s)",
    )
    p_run.add_argument("--context", type=float, default=None, help="手动指定历史上下文窗口秒数")
    p_run.add_argument(
        "--capture",
        default="process",
        choices=["process", "vbcable"],
        help="抓取模式：process(默认免驱动单进程直抓) / vbcable(传统虚拟声卡)",
    )
    p_run.add_argument("--process", default=None, help="单进程直抓目标程序名（例如 qqmusic.exe / spotify.exe，默认自动识别）")
    p_run.add_argument("--input", default=None, help="手动指定音乐采集设备 ID 或名称")
    p_run.add_argument("--output", default=None, help="播放输出设备 ID 或名称（默认蓝牙耳机/扬声器）")
    p_run.add_argument("--mic", default=None, help="连麦检测麦克风名称关键字（默认自动选 Realtek 麦克风阵列）")
    p_run.add_argument("--file", default=None, help="改用本地音频文件模拟实时流")
    p_run.add_argument("--no-loop", action="store_true")
    p_run.add_argument("--preset", default="4", choices=list(PRESETS.keys()), help="初始模式（默认 4: 专注+连麦双开）")
    p_run.add_argument("--hop", type=float, default=None)
    p_run.add_argument("--lookahead", type=float, default=None)
    p_run.add_argument("--fade", type=float, default=None)
    p_run.add_argument("--precision", choices=["fp16", "bf16", "fp32"], default="fp16")
    p_run.set_defaults(func=cmd_run)

    return parser


def main(argv: Optional[list[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
