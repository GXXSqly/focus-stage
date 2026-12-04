"""Fast multi-stream curl Range downloader with stall retry for FocusStage checkpoints."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import shutil
import subprocess
import sys
import time

CACHE_DIR = Path(__file__).resolve().parents[1] / "models_cache"


def _head_info(url: str) -> tuple[str, int]:
    out = subprocess.check_output(
        [
            "curl.exe",
            "-s",
            "-L",
            "-D",
            "-",
            "-r",
            "0-0",
            "--max-time",
            "20",
            "-o",
            "NUL",
            "-w",
            "\nFINAL_URL:%{url_effective}\n",
            url,
        ],
        text=True,
        errors="ignore",
    )
    final_url = url
    total = 0
    for line in out.splitlines():
        low = line.lower()
        if low.startswith("content-range:") and "/" in line:
            try:
                total = int(line.split("/")[-1].strip())
            except ValueError:
                pass
        elif low.startswith("content-length:") and total == 0:
            try:
                val = int(line.split(":", 1)[1].strip())
                if val > 1024:
                    total = val
            except ValueError:
                pass
        elif line.startswith("FINAL_URL:"):
            final_url = line.split(":", 1)[1].strip()
    return final_url, total


def download_parallel(url: str, dest: Path, threads: int = 16, chunk_mb: int = 4) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    final_url, total = _head_info(url)
    if total <= 0:
        raise RuntimeError(f"无法获取文件大小: {url}")

    if dest.exists() and dest.stat().st_size == total:
        print(f"[SKIP] {dest.name} 已完整缓存 ({total / 1024 / 1024:.1f} MB)", flush=True)
        return

    parts_dir = dest.parent / f".parts_{dest.stem}"
    parts_dir.mkdir(parents=True, exist_ok=True)

    chunk_bytes = chunk_mb * 1024 * 1024
    chunks: list[tuple[int, int, int, Path]] = []
    idx = 0
    for start in range(0, total, chunk_bytes):
        end = min(total - 1, start + chunk_bytes - 1)
        chunks.append((idx, start, end, parts_dir / f"part_{idx:04d}.bin"))
        idx += 1

    print(
        f"[START] {dest.name} ({total / 1024 / 1024:.1f} MB) | {len(chunks)} 片 × {threads} 并发流...",
        flush=True,
    )
    t0 = time.time()

    def fetch_one(c_idx: int, start: int, end: int, pfile: Path) -> int:
        expected = end - start + 1
        if pfile.exists() and pfile.stat().st_size == expected:
            return expected
        for attempt in range(6):
            if pfile.exists():
                pfile.unlink(missing_ok=True)
            cmd = [
                "curl.exe",
                "-s",
                "-L",
                "--fail",
                "-r",
                f"{start}-{end}",
                "--connect-timeout",
                "15",
                "--speed-time",
                "15",
                "--speed-limit",
                "8192",
                "-o",
                str(pfile),
                final_url,
            ]
            res = subprocess.run(cmd, capture_output=True)
            if res.returncode == 0 and pfile.exists() and pfile.stat().st_size == expected:
                return expected
            time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"分片 {c_idx} ({start}-{end}) 多次重试仍失败")

    done_bytes = 0
    completed_chunks = 0
    with ThreadPoolExecutor(max_workers=threads) as ex:
        futs = [ex.submit(fetch_one, *c) for c in chunks]
        for fut in as_completed(futs):
            done_bytes += fut.result()
            completed_chunks += 1
            if completed_chunks % 4 == 0 or completed_chunks == len(chunks):
                elapsed = max(time.time() - t0, 0.1)
                mb_s = (done_bytes / 1024 / 1024) / elapsed
                pct = done_bytes * 100.0 / total
                print(
                    f"  {dest.name}: {pct:5.1f}% ({done_bytes / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MB) | {mb_s:.2f} MB/s",
                    flush=True,
                )

    tmp = dest.with_suffix(dest.suffix + ".merging")
    with open(tmp, "wb") as out_f:
        for _, _, _, pfile in chunks:
            with open(pfile, "rb") as in_f:
                shutil.copyfileobj(in_f, out_f, length=4 * 1024 * 1024)

    if dest.exists():
        dest.unlink()
    tmp.rename(dest)
    shutil.rmtree(parts_dir, ignore_errors=True)
    print(f"[DONE] {dest.name} 完成！总耗时 {time.time() - t0:.1f}s", flush=True)


def main() -> None:
    targets = sys.argv[1:] or ["scnet"]
    if "scnet" in targets:
        download_parallel(
            "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.9/SCNet-large_starrytong_fixed.ckpt",
            CACHE_DIR / "scnet_large.ckpt",
            threads=16,
            chunk_mb=4,
        )
    if "roformer" in targets:
        download_parallel(
            "https://huggingface.co/Kijai/MelBandRoFormer_comfy/resolve/main/MelBandRoformer_fp16.safetensors",
            CACHE_DIR / "MelBandRoformer_fp16.safetensors",
            threads=16,
            chunk_mb=4,
        )


if __name__ == "__main__":
    main()
