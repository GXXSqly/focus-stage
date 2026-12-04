"""Windows SMTC media monitor with QQ Music priority, track-change callback, and window-title fallback."""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import sys
import threading
import time
from typing import Callable, Optional

import psutil


PREFERRED_APP_HINTS: tuple[str, ...] = (
    "qqmusic",
    "cloudmusic",
    "spotify",
    "kugou",
    "kuwo",
    "applemusic",
    "foobar2000",
    "musicbee",
)


@dataclass(frozen=True)
class MediaSnapshot:
    title: str = ""
    artist: str = ""
    album: str = ""
    is_playing: bool = False
    app_id: str = ""
    source: str = ""  # "smtc" or "window"

    @property
    def has_track(self) -> bool:
        return bool(self.title.strip())

    @property
    def display_text(self) -> str:
        t = self.title.strip()
        a = self.artist.strip()
        if not t:
            return ""
        if a:
            return f"{t} · {a}"
        return t


def _read_qqmusic_window_title_fallback() -> Optional[MediaSnapshot]:
    """Fallback if QQ Music SMTC is disabled: inspect top-level QQMusic.exe window title."""
    if sys.platform != "win32":
        return None
    try:
        qq_pids = {
            p.pid
            for p in psutil.process_iter(["name"])
            if (p.info.get("name") or "").lower() in ("qqmusic.exe", "qqmusicexternal.exe")
        }
        if not qq_pids:
            return None

        user32 = ctypes.windll.user32
        found_titles: list[str] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd, _lparam):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in qq_pids:
                length = user32.GetWindowTextLengthW(hwnd)
                if 2 < length < 200:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    txt = buf.value.strip()
                    if txt and txt not in ("QQ音乐", "QQMusic", "桌面歌词") and " - " in txt:
                        found_titles.append(txt)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        if not found_titles:
            return None

        raw = found_titles[0]
        parts = raw.rsplit(" - ", 1)
        title = parts[0].strip()
        artist = parts[1].strip() if len(parts) > 1 else ""
        if not title:
            return None
        return MediaSnapshot(
            title=title,
            artist=artist,
            is_playing=True,
            app_id="QQMusic.exe",
            source="window",
        )
    except Exception:
        return None


class MediaMonitor:
    """Polls Windows Global SMTC (with QQ Music priority) and notifies on track switches."""

    def __init__(self, on_track_change: Optional[Callable[[MediaSnapshot], None]] = None) -> None:
        self._on_track_change = on_track_change
        self._lock = threading.Lock()
        self._snapshot = MediaSnapshot()
        self._last_track_key = ""
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._pending_cmd: Optional[str] = None  # "play_pause" | "next" | "prev"

    def snapshot(self) -> MediaSnapshot:
        with self._lock:
            return self._snapshot

    def send_command(self, cmd: str) -> None:
        """Queue a media transport command ('play_pause', 'next', 'prev') to the active SMTC session."""
        with self._lock:
            self._pending_cmd = cmd

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._thread_main, name="FocusStage-SMTC", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._async_poll_loop())
        except Exception:
            pass
        finally:
            try:
                loop.close()
            except Exception:
                pass
            self._loop = None

    def _pick_session(self, manager):
        sessions = list(manager.get_sessions())
        if not sessions:
            return manager.get_current_session()

        def _score(sess) -> tuple[int, int]:
            app_id = str(getattr(sess, "source_app_user_model_id", "") or "").lower()
            try:
                pb = sess.get_playback_info()
                # GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING == 4
                is_playing = 0 if int(pb.playback_status) == 4 else 1
            except Exception:
                is_playing = 1

            app_rank = len(PREFERRED_APP_HINTS)
            for idx, hint in enumerate(PREFERRED_APP_HINTS):
                if hint in app_id:
                    app_rank = idx
                    break
            return (is_playing, app_rank)

        sessions.sort(key=_score)
        return sessions[0]

    async def _async_poll_loop(self) -> None:
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
            )

            manager = await MediaManager.request_async()
            smtc_ok = True
        except Exception:
            manager = None
            PlaybackStatus = None
            smtc_ok = False

        while not self._stop_event.is_set():
            snap = MediaSnapshot()
            sess = None

            if smtc_ok and manager is not None:
                try:
                    sess = self._pick_session(manager)
                    if sess is not None:
                        # Execute any queued transport command immediately
                        with self._lock:
                            cmd = self._pending_cmd
                            self._pending_cmd = None
                        if cmd == "play_pause":
                            await sess.try_toggle_play_pause_async()
                        elif cmd == "next":
                            await sess.try_skip_next_async()
                        elif cmd == "prev":
                            await sess.try_skip_previous_async()

                        props = await sess.try_get_media_properties_async()
                        pb = sess.get_playback_info()
                        is_playing = bool(
                            PlaybackStatus is not None and pb.playback_status == PlaybackStatus.PLAYING
                        )
                        title = str(getattr(props, "title", "") or "").strip()
                        artist = str(getattr(props, "artist", "") or "").strip()
                        album = str(getattr(props, "album_title", "") or "").strip()
                        app_id = str(getattr(sess, "source_app_user_model_id", "") or "")
                        if title:
                            snap = MediaSnapshot(
                                title=title,
                                artist=artist,
                                album=album,
                                is_playing=is_playing,
                                app_id=app_id,
                                source="smtc",
                            )
                except Exception:
                    pass

            # Graceful fallback to QQ Music desktop window title if SMTC gave nothing
            if not snap.has_track:
                fb = _read_qqmusic_window_title_fallback()
                if fb is not None:
                    snap = fb

            track_changed = False
            with self._lock:
                self._snapshot = snap
                if snap.has_track:
                    key = f"{snap.title}||{snap.artist}"
                    if self._last_track_key and key != self._last_track_key:
                        track_changed = True
                    self._last_track_key = key

            if track_changed and self._on_track_change is not None:
                try:
                    self._on_track_change(snap)
                except Exception:
                    pass

            await asyncio.sleep(0.15)
