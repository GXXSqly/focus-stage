"""Windows desktop shortcut, Startup auto-launch toggle, and multi-res vintage vinyl .ico generator."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = PROJECT_ROOT / "assets"
ICON_PATH = ASSETS_DIR / "focus_stage.ico"


def _render_vinyl_png_bytes(size: int) -> bytes:
    """Render a crisp vintage cream-and-terracotta vinyl icon at `size x size` as PNG bytes."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPen

    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)

    # Rounded vintage paper tile backdrop
    margin = size * 0.06
    card = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    rad = size * 0.24
    bg = QLinearGradient(card.topLeft(), card.bottomRight())
    bg.setColorAt(0.0, QColor("#FAF3E6"))
    bg.setColorAt(1.0, QColor("#EBD9BE"))
    p.setPen(QPen(QColor("#B89874"), max(1.0, size * 0.03)))
    p.setBrush(QBrush(bg))
    p.drawRoundedRect(card, rad, rad)

    # Vinyl disc centered inside the cream stationery tile
    cx, cy = size / 2.0, size / 2.0
    r = size * 0.34
    p.setPen(QPen(QColor("#6E5641"), max(1.0, size * 0.02)))
    p.setBrush(QColor("#3A2E26"))
    p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

    # Subtle groove arcs
    p.setPen(QPen(QColor(255, 245, 230, 85), max(1.0, size * 0.025), Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    gr = r * 0.72
    p.drawArc(QRectF(cx - gr, cy - gr, gr * 2, gr * 2), 30 * 16, 65 * 16)
    p.drawArc(QRectF(cx - gr, cy - gr, gr * 2, gr * 2), 210 * 16, 65 * 16)

    # Warm terracotta center label
    lr = r * 0.44
    p.setPen(QPen(QColor("#FAF3E6"), max(0.8, size * 0.018)))
    p.setBrush(QColor("#B85D3B"))
    p.drawEllipse(QRectF(cx - lr, cy - lr, lr * 2, lr * 2))

    # Center spindle
    hr = r * 0.14
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#FAF3E6"))
    p.drawEllipse(QRectF(cx - hr, cy - hr, hr * 2, hr * 2))
    p.end()

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def ensure_vintage_icon(path: Path = ICON_PATH) -> Path:
    """Generate a crisp multi-resolution Windows .ico file (16..256px PNG-in-ICO)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sizes = (16, 24, 32, 48, 64, 128, 256)
    pngs = [_render_vinyl_png_bytes(s) for s in sizes]

    # Standard Windows ICONDIR + ICONDIRENTRY header with embedded PNG payloads
    header = struct.pack("<HHH", 0, 1, len(sizes))
    entries = []
    offset = 6 + 16 * len(sizes)
    for s, data in zip(sizes, pngs):
        w = 0 if s >= 256 else s
        h = 0 if s >= 256 else s
        entries.append(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(data), offset))
        offset += len(data)

    path.write_bytes(header + b"".join(entries) + b"".join(pngs))
    return path


def _get_desktop_dir() -> Path:
    """Resolve real Windows Desktop folder (handles OneDrive Desktop redirection cleanly)."""
    if sys.platform == "win32":
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                text=True,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            ).strip()
            if out:
                return Path(out)
        except Exception:
            pass
    return Path.home() / "Desktop"


def _get_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _create_windows_shortcut(lnk_path: Path, icon_path: Path) -> Path:
    """Create a zero-console Windows .lnk shortcut pointing to pythonw.exe -m focus_stage.gui."""
    pyw = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    target = str(pyw)
    args = "-m focus_stage.gui"
    workdir = str(PROJECT_ROOT)
    icon = str(icon_path)

    def _ps_escape(s: str) -> str:
        return s.replace("'", "''")

    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{_ps_escape(str(lnk_path))}'); "
        f"$sc.TargetPath = '{_ps_escape(target)}'; "
        f"$sc.Arguments = '{_ps_escape(args)}'; "
        f"$sc.WorkingDirectory = '{_ps_escape(workdir)}'; "
        f"$sc.IconLocation = '{_ps_escape(icon)},0'; "
        "$sc.Description = 'FocusStage - 实时专注 / 连麦声场伴侣'; "
        "$sc.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        check=True,
        creationflags=0x08000000,  # CREATE_NO_WINDOW
    )
    return lnk_path


def create_desktop_shortcut() -> Path:
    icon = ICON_PATH if ICON_PATH.exists() else ensure_vintage_icon()
    desktop = _get_desktop_dir()
    lnk = desktop / "FocusStage.lnk"
    return _create_windows_shortcut(lnk, icon)


def get_startup_shortcut_path() -> Path:
    return _get_startup_dir() / "FocusStage.lnk"


def is_autostart_enabled() -> bool:
    return get_startup_shortcut_path().exists()


def set_autostart(enabled: bool) -> bool:
    lnk = get_startup_shortcut_path()
    if enabled:
        icon = ICON_PATH if ICON_PATH.exists() else ensure_vintage_icon()
        lnk.parent.mkdir(parents=True, exist_ok=True)
        _create_windows_shortcut(lnk, icon)
        return True
    else:
        if lnk.exists():
            lnk.unlink(missing_ok=True)
        return False
