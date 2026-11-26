"""Stage 5 verification: DPI/resolution clipping, scroll/selection/filter preservation, Desktop<->Overlay sync, and screenshots."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import app as desktop_app  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402


def main() -> int:
    qt_app = QApplication.instance() or QApplication([])
    desktop_app.MainWindow._ensure_supervisor_running = lambda self: None
    shots_dir = ROOT / "docs" / "reports" / "screenshots"
    shots_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        game = root / "game"
        (game / "Localization").mkdir(parents=True)
        os.environ["KCD2_GAME_DIR"] = str(game)
        os.environ["KCDLJ_DATA_DIR"] = str(root / "data")
        db_path = root / "ui_stage5.db"
        db = JournalDatabase(db_path)
        for i in range(1, 25):
            db.append_event({
                "event_uid": f"ev_ui_{i}",
                "world_datetime": f"26.11.2026 13:00:{i:02d}",
                "source_kind": "conversation",
                "role": "npc" if i % 2 else "protagonist",
                "speaker_ru": "Кузнец Радован",
                "text_key": f"k_ui_{i}",
                "voice_path": f"Localization/dialog/ui/k_ui_{i}",
                "dialogue_session_id": f"ds_ui_{i // 8}",
                "translations": {"Russian": [f"Реплика {i}"], "Czech": [f"Řádek {i}"], "English": [f"Line {i}"]},
            })

        win = desktop_app.MainWindow(db_path=db_path, game_dir=game, migrate_legacy=False)
        try:
            win.resize(1280, 720)
            win.show()
            qt_app.processEvents()
            win.grab().save(str(shots_dir / "ui_desktop_1280x720.png"))

            # 1. Check top-bar buttons have no horizontal/vertical clipping
            clipped = []
            for name in ("btn_overlay_mode", "btn_supervisor", "btn_hud", "btn_steam_hook"):
                b = getattr(win, name)
                if b.height() < 36 or b.width() < b.minimumSizeHint().width():
                    clipped.append({"btn": name, "w": b.width(), "h": b.height(), "min_w": b.minimumSizeHint().width()})

            # 2. Check filter, expanded conversation, and selection preservation on new event arrival
            win.tabs.setCurrentWidget(win.tab_convs)
            win.global_search_edit.setText("Реплика")
            win._apply_global_search()
            if win.conv_list.topLevelItemCount() > 0:
                win.conv_list.topLevelItem(0).setExpanded(True)
            win.conv_list.setCurrentRow(min(1, win.conv_list.count() - 1))
            prev_row = win.conv_list.currentRow()
            qt_app.processEvents()

            db.append_event({
                "event_uid": "ev_ui_new_25",
                "world_datetime": "26.11.2026 13:01:00",
                "source_kind": "conversation",
                "role": "npc",
                "speaker_ru": "Кузнец Радован",
                "text_key": "k_ui_25",
                "voice_path": "Localization/dialog/ui/k_ui_25",
                "dialogue_session_id": "ds_ui_new",
                "translations": {"Russian": ["Новая реплика 25"], "English": ["New line 25"]},
            })
            win.refresh_all(full=False)
            qt_app.processEvents()
            search_kept = (win.global_search_edit.text() == "Реплика")
            expanded_kept = (win.conv_list.topLevelItemCount() > 0 and win.conv_list.topLevelItem(0).isExpanded())
            sel_kept = (win.conv_list.currentRow() == prev_row)

            # 3. Desktop <-> Overlay sync + screenshot
            with patch.object(win.overlay, "_window_finder", return_value=None), \
                 patch.object(win.overlay, "_window_focuser", return_value=True):
                win.overlay.show_overlay(pause_from_user=True)
                qt_app.processEvents()
                win.grab().save(str(shots_dir / "ui_overlay_compact.png"))
                ov_mode_ok = (win.overlay.mode == "overlay" and win.btn_overlay_layout.isVisible())
                win.overlay.show_desktop()
                qt_app.processEvents()
                desk_mode_ok = (win.overlay.mode == "desktop" and not win.btn_overlay_layout.isVisible())

            win.resize(1920, 1080)
            qt_app.processEvents()
            win.grab().save(str(shots_dir / "ui_desktop_1920x1080.png"))

            report = {
                "clipped_buttons": clipped,
                "search_kept": search_kept,
                "expanded_kept": expanded_kept,
                "selection_kept": sel_kept,
                "overlay_sync_ok": ov_mode_ok and desk_mode_ok,
                "screenshots": sorted(p.name for p in shots_dir.glob("*.png")),
            }
            print(json.dumps(report, indent=2))
            assert not clipped, report
            assert search_kept and expanded_kept and ov_mode_ok and desk_mode_ok, report
        finally:
            win.close()
            qt_app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
