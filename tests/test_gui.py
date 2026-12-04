"""Headless-safe GUI verification test for FocusStage Phase 3 desktop capsule & tray."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from focus_stage.gui import FocusStagePillWindow, _make_orb_icon
from focus_stage.settings import UserSettings


def test_settings_persistence() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "cfg.json"
        s = UserSettings(
            model_name="scnet",
            latency="fast",
            preset_key="2",
            focus_depth_manual=0.50,
            focus_depth_dual_max=0.80,
            paper_tone="kraft",
            window_x=120,
            window_y=340,
        )
        s.save(p)
        loaded = UserSettings.load(p)
        assert loaded.model_name == "scnet"
        assert loaded.latency == "fast"
        assert loaded.preset_key == "2"
        assert abs(loaded.focus_depth_manual - 0.50) < 1e-6
        assert abs(loaded.focus_depth_dual_max - 0.80) < 1e-6
        assert loaded.paper_tone == "kraft"
        assert (loaded.window_x, loaded.window_y) == (120, 340)
    print("[PASS] settings_persistence")


def test_gui_capsule_render_and_controls() -> None:
    app = QApplication.instance() or QApplication([])
    icon = _make_orb_icon("#38bdf8")
    assert not icon.isNull(), "Tray orb icon failed to paint!"

    # Patch async engine start & config save out during unit test
    orig_start = FocusStagePillWindow._start_or_reload_engine
    orig_save = UserSettings.save
    FocusStagePillWindow._start_or_reload_engine = lambda self: None  # type: ignore[method-assign]
    UserSettings.save = lambda self, path=None: None  # type: ignore[method-assign]
    try:
        win = FocusStagePillWindow()
        win.show()
        app.processEvents()

        # Verify compact & expanded drawer toggle + paint
        assert win.width() == 472
        win._toggle_drawer()
        app.processEvents()
        h_toggled = win.height()
        win._toggle_drawer()
        app.processEvents()
        h_restored = win.height()
        assert h_toggled != h_restored, "Drawer toggle did not resize capsule!"

        # Render main capsule to QPixmap
        pm = win.grab()
        assert pm.width() > 0 and pm.height() > 0

        # Verify tray menu builds cleanly
        win._rebuild_tray_menu()
        tray_actions = win.tray_menu.actions()
        assert len(tray_actions) >= 8

        # Clean shutdown before QApplication teardown
        win._hotkeys.stop()
        win._ui_timer.stop()
        win.tray.hide()
        win.hide()
        win.deleteLater()
        app.processEvents()
        del win
        print(
            f"[PASS] gui_capsule_render_and_controls (compact/expanded={min(h_toggled, h_restored)}px/{max(h_toggled, h_restored)}px, "
            f"tray_actions={len(tray_actions)})"
        )
    finally:
        FocusStagePillWindow._start_or_reload_engine = orig_start  # type: ignore[method-assign]
        UserSettings.save = orig_save  # type: ignore[method-assign]


if __name__ == "__main__":
    test_settings_persistence()
    test_gui_capsule_render_and_controls()
    print("ALL PHASE 3 GUI TESTS PASSED!")
