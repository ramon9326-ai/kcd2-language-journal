#!/usr/bin/env python3
"""KCD2 Language Journal Desktop (PySide6 / Qt 6) — standalone viewer & PAK audio player."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    from process_ipc import (
        _effective_ui_mode,
        _independent_process_env,
        _install_crash_logging,
        _send_single_instance_command,
        _single_instance_server_name,
        _spawn_detached_supervisor,
    )
except ImportError:
    from desktop.process_ipc import (
        _effective_ui_mode,
        _independent_process_env,
        _install_crash_logging,
        _send_single_instance_command,
        _single_instance_server_name,
        _spawn_detached_supervisor,
    )

if __name__ == "__main__":
    _install_crash_logging(sys.argv[1:])

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygon, QShortcut
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
TOOLS_DIR = ROOT / "tools"
WORKER_PATH = TOOLS_DIR / "audio_worker.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from journal_store import (  # noqa: E402
    ALL_16_LANGS,
    HISTORY_PATH,
    VOCAB_PATH,
    VOICE_DEPOT_IDS,
    VOICE_LANG_FOLDERS,
    clear_app_audio_cache,
    copy_text_to_windows_clipboard,
    get_active_game_voice_lang,
    get_voice_pack_status,
    remove_voice_pack,
)
from conversation_grouping import (  # noqa: E402
    build_conversation_groups,
    character_id,
    collapse_consecutive_choices,
    conversation_character,
    localized_character_names,
)
from profile_db import (  # noqa: E402
    JournalDatabase,
    get_default_data_dir,
    load_capture_settings,
    locate_kcd2_game_dir,
    save_capture_settings,
)
from steam_launch import (  # noqa: E402
    configure_steam_launch,
    get_wrapper_path,
    is_steam_launch_configured,
    is_steam_running,
    list_steam_profiles,
    unconfigure_steam_launch,
)
from install_diagnostics import scaleform_installed  # noqa: E402
try:
    from i18n import resolve_ui_locale, tr as ui_tr  # noqa: E402
except ImportError:
    from desktop.i18n import resolve_ui_locale, tr as ui_tr  # noqa: E402

TEXT_LANGS = [
    ("ru", "RU Русский", "Russian"),
    ("cs", "CS Čeština", "Czech"),
    ("en", "EN English", "English"),
    ("pl", "PL Polski", "Polish"),
    ("fr", "FR Français", "French"),
    ("de", "DE Deutsch", "German"),
    ("ja", "JA 日本語", "Japanese"),
    ("es", "ES Español", "Spanish"),
]
CODE_TO_XML = {c: x for c, _lbl, x in TEXT_LANGS}


try:
    from widgets import (
        DARK_QSS,
        ABTimelineSlider,
        ConvTreeWidget,
        CrossedSwordsWidget,
        FlowLayout,
        KcdModalDialog,
        get_kcd_app_icon,
    )
    from audio_controller import AudioController
except ImportError:
    from desktop.widgets import (
        DARK_QSS,
        ABTimelineSlider,
        ConvTreeWidget,
        CrossedSwordsWidget,
        FlowLayout,
        KcdModalDialog,
        get_kcd_app_icon,
    )
    from desktop.audio_controller import AudioController

try:
    from mixins import (
        AudioActionsMixin,
        ChoicesTabMixin,
        ConversationsTabMixin,
        SearchAndFeedMixin,
        SettingsAndSteamMixin,
        VocabTabMixin,
    )
except ImportError:
    from desktop.mixins import (
        AudioActionsMixin,
        ChoicesTabMixin,
        ConversationsTabMixin,
        SearchAndFeedMixin,
        SettingsAndSteamMixin,
        VocabTabMixin,
    )

class MainWindow(
    SearchAndFeedMixin,
    VocabTabMixin,
    ConversationsTabMixin,
    SettingsAndSteamMixin,
    AudioActionsMixin,
    ChoicesTabMixin,
    QMainWindow,
):
    """Main desktop window with 6 tabs: Feed, Conversations, Choices, Vocabulary, Profiles, Languages & Voices."""

    def __init__(
        self,
        db_path: Path | None = None,
        game_dir: Path | None = None,
        migrate_legacy: bool = True,
        initial_mode: str = "desktop",
        start_hidden: bool = False,
        hotkey_mode: str = "home",
    ) -> None:
        super().__init__()
        self._start_hidden = bool(start_hidden)
        self._started_in_overlay = (initial_mode == "overlay")
        self.setWindowTitle("KCD2 Language Journal Desktop")
        self.resize(1460, 880)
        self._overlay_drag_offset: QPoint | None = None
        self._search_debounce_timer = QTimer(self)
        self._search_debounce_timer.setSingleShot(True)
        self._search_debounce_timer.setInterval(120)
        self._search_debounce_timer.timeout.connect(self._apply_global_search)
        self._search_index_cache: dict[tuple, dict[int, str]] = {}
        self.setStyleSheet(DARK_QSS)

        data_dir = get_default_data_dir()
        self.db = JournalDatabase(db_path or (data_dir / "journal.db"))
        legacy_dir = self.db.db_path.parent
        legacy_hist = legacy_dir / "journal_history.jsonl"
        legacy_vocab = legacy_dir / "vocabulary.json"
        if migrate_legacy and (legacy_hist.is_file() or legacy_vocab.is_file()):
            self.db.migrate_legacy_storage(legacy_hist, legacy_vocab)
        with self.db._connect() as _conn:
            _migrated_row = _conn.execute("SELECT value FROM schema_meta WHERE key='speaker_fix_v5_applied'").fetchone()
            if not _migrated_row:
                for _p in self.db.list_profiles(include_archived=True):
                    self.db.reclassify_events(_p["profile_id"])
                _conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES('speaker_fix_v5_applied', '1')")

        self.game_dir = locate_kcd2_game_dir(game_dir)
        self._hud_relaunch_args: list[str] | None = None
        self._managed_by_main = False
        self._effective_ui_mode()
        self.audio = AudioController(self.game_dir, parent=self)
        self.audio.result_ready.connect(self._on_audio_result)
        self.audio.error_ready.connect(self._on_audio_error)
        self.records_jsonl = self.db.db_path.parent / "active_records.jsonl"
        self._ensure_supervisor_running()

        self.events: list[dict] = []
        self.filtered_events: list[dict] = []
        self.selected_event: dict | None = None
        self.selected_vocab_card: dict | None = None
        self._xml_cache: dict[str, dict[str, str]] = {}
        self.ab_start_s = 0.0
        self.ab_end_s = 0.0
        self.ab_loop = False
        self.loop_all = False
        self.seeking_drag = False
        self._last_played_code: str | None = None
        self._vocab_keys: set[tuple[str, str]] = set()
        self._style_bar_widgets: list[dict] = []
        self._ui_loc = resolve_ui_locale(load_capture_settings(self.db.db_path.parent).get("ui_locale"), self.game_dir)

        self._build_ui()
        self._apply_list_typography(save=False)

        try:
            from overlay_controller import OverlayController  # noqa: E402
        except ImportError:
            from desktop.overlay_controller import OverlayController  # noqa: E402
        self.overlay = OverlayController(
            self,
            game_dir=self.game_dir,
            initial_mode=initial_mode,
            hotkey_mode=hotkey_mode,
        )
        self.overlay.mode_changed.connect(self._sync_overlay_buttons)
        self.overlay.layout_changed.connect(self._sync_overlay_buttons)
        self._sync_overlay_buttons()

        self.refresh_all()
        self._space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._space_shortcut.activated.connect(self._ui_toggle_pause)
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._esc_shortcut.activated.connect(self.overlay.handle_escape)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(200)
        self.poll_timer.timeout.connect(self._on_audio_tick)
        self.poll_timer.start()

        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(150)
        self.sync_timer.timeout.connect(self._on_db_sync_tick)
        self.sync_timer.start()

        self._steam_blink_on = False
        self._steam_blink_timer = QTimer(self)
        self._steam_blink_timer.setInterval(550)
        self._steam_blink_timer.timeout.connect(self._on_steam_blink_tick)
        self._apply_ui_locale()
        if (
            not self._start_hidden
            and not self._started_in_overlay
            and self.db.db_path.resolve() == (get_default_data_dir() / "journal.db").resolve()
        ):
            QTimer.singleShot(450, self, self._prompt_steam_hook_on_startup)
        if not os.environ.get("PYTEST_CURRENT_TEST") and self.game_dir is not None:
            if self.chk_audio_preload.isChecked():
                QTimer.singleShot(250, self, self._trigger_audio_warmup)
            elif self.chk_audio_pak_cache.isChecked():
                QTimer.singleShot(250, self, self._sync_audio_pak_cache_setting)

    def _build_ui(self) -> None:
        central = QWidget()
        central.setMinimumWidth(0)
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)

        # Top header bar: active profile/playthrough + game status + Steam launch hook button
        top_bar = QHBoxLayout()
        self.lbl_ctx = QLabel()
        self.lbl_ctx.setStyleSheet("font-weight: bold; color: #ffe699; font-size: 15px;")
        self.lbl_ctx.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_ctx.setMinimumWidth(0)
        self.lbl_game = QLabel()
        self.lbl_game.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_game.setMinimumWidth(0)
        self.btn_steam_hook = QPushButton("● Steam: не прописан")
        self.btn_steam_hook.setMinimumWidth(186)
        self.btn_steam_hook.setMinimumHeight(36)
        self.btn_steam_hook.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_steam_hook.clicked.connect(self._on_steam_hook_clicked)
        self.btn_supervisor = QPushButton("● Супервизор")
        self.btn_supervisor.setMinimumWidth(152)
        self.btn_supervisor.setMinimumHeight(36)
        self.btn_supervisor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_supervisor.clicked.connect(self._on_supervisor_btn_clicked)
        self.btn_hud = QPushButton("🟢 HUD")
        self.btn_hud.setMinimumWidth(96)
        self.btn_hud.setMinimumHeight(36)
        self.btn_hud.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_hud.setToolTip("Перезагрузить интерфейс HUD без перезапуска игры.")
        self.btn_hud.setStyleSheet(
            "QPushButton { background-color: #1f4d28; color: #b8f2b8; border: 2px solid #5cb85c; padding: 2px 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #296635; border-color: #82e682; }"
        )
        self.btn_hud.clicked.connect(self._on_hud_btn_clicked, Qt.ConnectionType.QueuedConnection)
        self.btn_overlay_mode = QPushButton("Оверлей")
        self.btn_overlay_mode.setMinimumWidth(96)
        self.btn_overlay_mode.setMinimumHeight(36)
        self.btn_overlay_mode.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_overlay_mode.setToolTip("Переключить режим: Обычное окно ↔ Оверлей поверх KCD2")
        self.btn_overlay_mode.clicked.connect(self._on_overlay_mode_clicked)
        self.btn_overlay_layout = QPushButton("Компакт")
        self.btn_overlay_layout.setMinimumWidth(88)
        self.btn_overlay_layout.setMinimumHeight(36)
        self.btn_overlay_layout.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_overlay_layout.setToolTip("Размер оверлея: Компакт ↔ Полный")
        self.btn_overlay_layout.clicked.connect(self._on_overlay_layout_clicked)
        top_bar.addWidget(self.lbl_ctx, 1)
        top_bar.addWidget(self.lbl_game, 1)
        top_bar.addWidget(self.btn_overlay_mode)
        top_bar.addWidget(self.btn_overlay_layout)
        top_bar.addWidget(self.btn_supervisor)
        top_bar.addWidget(self.btn_hud)
        top_bar.addWidget(self.btn_steam_hook)
        root_lay.addLayout(top_bar)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setMinimumWidth(0)
        self.tabs.currentChanged.connect(lambda _i: self._update_search_matches_badge())

        t_cfg = load_capture_settings(self.db.db_path.parent)
        typo_corner = QWidget()
        typo_lay = QHBoxLayout(typo_corner)
        typo_lay.setContentsMargins(4, 2, 4, 4)
        typo_lay.setSpacing(6)

        self.global_search_edit = QLineEdit()
        self.global_search_edit.setPlaceholderText("Поиск...")
        self.global_search_edit.setClearButtonEnabled(True)
        self.global_search_edit.setFixedWidth(185)
        self.global_search_edit.textChanged.connect(self._on_global_search_changed)
        self.global_search_edit.returnPressed.connect(self._search_next_match)
        typo_lay.addWidget(self.global_search_edit)

        self.btn_search_matches = QPushButton("≡ 0")
        self.btn_search_matches.setMinimumWidth(62)
        self.btn_search_matches.setMaximumWidth(84)
        self.btn_search_matches.setStyleSheet("QPushButton { padding: 4px 6px; }")
        self.btn_search_matches.setEnabled(False)
        self.btn_search_matches.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_search_matches.setToolTip("Показать список всех найденных вхождений на вкладке")
        self.btn_search_matches.clicked.connect(self._show_search_matches_popup)
        typo_lay.addWidget(self.btn_search_matches)

        self.chk_search_filter = QCheckBox("Фильтр")
        self.chk_search_filter.setChecked(False)
        self.chk_search_filter.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.chk_search_filter.setToolTip("Вкл: скрывать несовпадающие строки. Выкл: переход и подсветка без скрытия")
        self.chk_search_filter.toggled.connect(lambda _c: self._apply_global_search())
        typo_lay.addWidget(self.chk_search_filter)

        self.search_mode_combo = QComboBox()
        self.search_mode_combo.setMaximumWidth(120)
        self.search_mode_combo.addItem("Все поля", "all")
        self.search_mode_combo.addItem("По имени", "speaker")
        self.search_mode_combo.addItem("По дате / часам", "datetime")
        self.search_mode_combo.currentIndexChanged.connect(self._apply_global_search)
        typo_lay.addWidget(self.search_mode_combo)

        self.list_size_combo = QComboBox()
        self.list_size_combo.setMaximumWidth(135)
        for lbl_s, sz in (("Список: H3 (14px)", 14), ("Список: H2 (16px)", 16), ("Список: H1 (18px)", 18)):
            self.list_size_combo.addItem(lbl_s, sz)
        ls_idx = self.list_size_combo.findData(t_cfg["list_font_size"])
        self.list_size_combo.setCurrentIndex(ls_idx if ls_idx >= 0 else 0)
        self.list_size_combo.currentIndexChanged.connect(self._apply_list_typography)
        typo_lay.addWidget(self.list_size_combo)
        self.tabs.setCornerWidget(typo_corner, Qt.Corner.TopRightCorner)
        root_lay.addWidget(self.tabs, 1)

        # Tab 1: Feed + 3 simultaneous language lanes
        self.tab_feed = QWidget()
        self.tabs.addTab(self.tab_feed, "I. Лента мира")
        feed_lay = QVBoxLayout(self.tab_feed)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Поиск по тексту, NPC, дате или ключу...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_tab_search_changed)
        filter_row.addWidget(self.search_edit, 1)
        feed_lay.addLayout(filter_row)

        role_row = FlowLayout(h_spacing=6, v_spacing=4)
        self._active_role_filter = "all"
        self._feed_group_key: str | None = None
        self._last_conv_groups: list[dict] = []
        self.role_filter_btns: dict[str, QPushButton] = {}
        for rcode, rlbl in (
            ("all", "Все"),
            ("npc", "NPC"),
            ("protagonist", "Герой"),
            ("ambient", "Фоновые"),
        ):
            rb = QPushButton(rlbl)
            rb.setCheckable(True)
            rb.setChecked(rcode == "all")
            rb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            rb.clicked.connect(lambda _=False, rc=rcode: self._set_role_filter(rc))
            self.role_filter_btns[rcode] = rb
            role_row.addWidget(rb)
        self.btn_feed_back = QPushButton("Назад к списку")
        self.btn_feed_back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_feed_back.setVisible(False)
        self.btn_feed_back.setStyleSheet(
            "QPushButton { background: #3e1d1b; color: #ffe8bd; border: 1px solid #d46a4e; "
            "border-radius: 4px; padding: 5px 11px; font-weight: bold; } "
            "QPushButton:hover { background: #592925; border-color: #f59b71; } "
            "QPushButton:pressed { background: #2c1312; }"
        )
        hare_icon = self._build_hare_back_icon()
        self.btn_feed_back.setIcon(hare_icon)
        self.btn_feed_back.setIconSize(QSize(22, 22))
        self.btn_feed_back.clicked.connect(self._on_feed_back_clicked)
        role_row.addWidget(self.btn_feed_back)
        feed_lay.addLayout(role_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        feed_lay.addWidget(splitter, 1)

        self.ev_list = QListWidget()
        self.ev_list.setMinimumWidth(0)
        self.ev_list.currentRowChanged.connect(self._on_event_selected)
        self.ev_list.itemClicked.connect(self._on_feed_item_clicked)
        self.ev_list.itemDoubleClicked.connect(self._on_feed_item_double_clicked)
        splitter.addWidget(self.ev_list)

        right_w = QWidget()
        right_w.setMinimumWidth(0)
        right_lay = QVBoxLayout(right_w)
        splitter.addWidget(right_w)
        splitter.setSizes([430, 690])

        self.lbl_ev_meta = QLabel("Выберите реплику слева")
        self.lbl_ev_meta.setMinimumWidth(0)
        self.lbl_ev_meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_ev_meta.setStyleSheet("color: #f5d97e; font-weight: bold;")
        right_lay.addWidget(self.lbl_ev_meta)

        self.lane_widgets: list[dict] = []
        for idx, (title, def_lang) in enumerate([
            ("Основной текст", "ru"),
            ("Учебный ряд 1", "cs"),
            ("Учебный ряд 2", "en"),
        ]):
            hdr = FlowLayout(h_spacing=6, v_spacing=4)
            lbl = QLabel(title)
            lbl.setStyleSheet("color: #a8d8ff; font-weight: bold;")
            cmb = QComboBox()
            cmb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cmb.setMinimumContentsLength(8)
            for code, lstr, _x in TEXT_LANGS:
                cmb.addItem(lstr, code)
            cmb.setCurrentIndex(next(i for i, t in enumerate(TEXT_LANGS) if t[0] == def_lang))
            cmb.currentIndexChanged.connect(self._render_selected_event)

            btn_play = QPushButton("▶ Слушать")
            btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_play.clicked.connect(lambda _=False, i=idx: self._play_lane(i))
            btn_save = QPushButton("☆ В словарь")
            btn_save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_save.clicked.connect(lambda _=False, i=idx: self._save_lane_to_vocab(i))

            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(64)

            hdr.addWidget(lbl)
            hdr.addWidget(cmb)
            hdr.addWidget(self._make_field_style_bar(f"feed_{idx}", te))
            hdr.addWidget(btn_save)
            hdr.addWidget(btn_play)
            right_lay.addLayout(hdr)
            right_lay.addWidget(te)
            self.lane_widgets.append({
                "lbl_hdr": lbl,
                "combo": cmb,
                "text": te,
                "play": btn_play,
                "btn_save": btn_save,
                "save": btn_save,
                "save_base": "В словарь",
            })

        # Tab 2: Conversations
        self.tab_convs = QWidget()
        self.tabs.addTab(self.tab_convs, "II. Беседы")
        conv_lay = QHBoxLayout(self.tab_convs)
        conv_splitter = QSplitter(Qt.Orientation.Horizontal)
        conv_lay.addWidget(conv_splitter)

        conv_left_w = QWidget()
        conv_left_w.setMinimumWidth(0)
        conv_left_col = QVBoxLayout(conv_left_w)
        conv_left_col.setContentsMargins(0, 0, 0, 0)
        conv_sec_row = FlowLayout(h_spacing=6, v_spacing=4)
        self._active_conv_section = "hero"
        self.conv_section_btns: dict[str, QPushButton] = {}
        for scode, slbl in (
            ("hero", "Диалоги с Генри"),
            ("hero_self", "Мысли Генри"),
            ("quick", "Быстрые"),
            ("ambient", "Фоновые сценки"),
            ("npc", "Сценки NPC"),
        ):
            sb = QPushButton(slbl)
            sb.setCheckable(True)
            sb.setChecked(scode == "hero")
            sb.setMinimumWidth(0)
            sb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            sb.clicked.connect(lambda _=False, sc=scode: self._set_conv_section(sc))
            self.conv_section_btns[scode] = sb
            conv_sec_row.addWidget(sb)
        conv_left_col.addLayout(conv_sec_row)
        self.conv_list = ConvTreeWidget()
        self.conv_list.setMinimumWidth(0)
        self.conv_list.currentRowChanged.connect(self._on_conv_selected)
        self.conv_list.itemClicked.connect(self._on_conv_tree_item_clicked)
        conv_left_col.addWidget(self.conv_list, 1)
        conv_splitter.addWidget(conv_left_w)

        conv_right_w = QWidget()
        conv_right_w.setMinimumWidth(0)
        conv_right = QVBoxLayout(conv_right_w)
        conv_right.setContentsMargins(0, 0, 0, 0)
        conv_hdr_row1 = FlowLayout(h_spacing=6, v_spacing=4)
        self._conv_newest_first = bool(load_capture_settings(self.db.db_path.parent).get("conv_newest_first", False))
        self.btn_conv_sort = QPushButton("↓ Новые сверху" if self._conv_newest_first else "↑ Старые сверху")
        self.btn_conv_sort.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_sort.clicked.connect(self._toggle_conv_sort)
        self.lbl_conv_hdr = QLabel("Реплики беседы")
        self.lbl_conv_hdr.setStyleSheet("color: #f5d97e; font-weight: bold;")
        self._conv_follow_mode = str(load_capture_settings(self.db.db_path.parent).get("conv_follow_mode", "scroll_top_keep"))
        self.cmb_conv_follow = QComboBox()
        self.cmb_conv_follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cmb_conv_follow.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cmb_conv_follow.setMinimumWidth(235)
        self.cmb_conv_follow.setMaximumWidth(340)
        self.cmb_conv_follow.addItem("🎯 Автофокус на новом", "follow_new")
        self.cmb_conv_follow.addItem("🔒 Зафиксировать выбор", "lock_current")
        self.cmb_conv_follow.addItem("👁 Верх на новом, выбор на старом", "scroll_top_keep")
        fm_idx = self.cmb_conv_follow.findData(self._conv_follow_mode)
        if fm_idx >= 0:
            self.cmb_conv_follow.setCurrentIndex(fm_idx)
        self.cmb_conv_follow.currentIndexChanged.connect(self._on_conv_follow_changed)
        self.btn_conv_editor = QPushButton("✎ Редактор")
        self.btn_conv_editor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_editor.setToolTip("Инструменты редактирования беседы и говорящего")
        self.btn_conv_editor.clicked.connect(self._show_conv_editor_popup)
        conv_hdr_row1.addWidget(self.btn_conv_sort)
        conv_hdr_row1.addWidget(self.lbl_conv_hdr)
        conv_hdr_row1.addWidget(self.cmb_conv_follow)
        conv_hdr_row1.addWidget(self.btn_conv_editor)
        conv_right.addLayout(conv_hdr_row1)

        self.conv_version_bar = QWidget()
        self.conv_version_bar.setMinimumWidth(0)
        self.conv_version_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.conv_version_lay = QHBoxLayout(self.conv_version_bar)
        self.conv_version_lay.setContentsMargins(0, 0, 0, 0)
        self.conv_version_lay.setSpacing(4)
        conv_right.addWidget(self.conv_version_bar)
        self.conv_version_bar.setVisible(False)

        self.conv_lines = QListWidget()
        self.conv_lines.setMinimumWidth(0)
        self.conv_lines.currentRowChanged.connect(self._on_conv_line_selected)
        self.conv_lines.itemDoubleClicked.connect(self._on_conv_line_double_clicked)
        conv_right.addWidget(self.conv_lines, 3)

        conv_split = QHBoxLayout()
        self.conv_sides: list[dict] = []
        for default_code in ("cs", "en"):
            side_box = QVBoxLayout()
            hdr = FlowLayout(h_spacing=4, v_spacing=4)
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(default_code))
            cb.currentIndexChanged.connect(self._render_conv_detail)
            btn_play = QPushButton("▶ Слушать")
            btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_play.clicked.connect(lambda _c=False, c=cb: self._play_code(c.currentData()))
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(65)
            btn_save = QPushButton("☆ В словарь")
            btn_save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_save.clicked.connect(lambda _c=False, c=cb, t=te: self._save_code_to_vocab(c.currentData(), t))
            hdr.addWidget(cb)
            hdr.addWidget(btn_play)
            hdr.addWidget(btn_save)
            side_box.addLayout(hdr)
            side_box.addWidget(te)
            conv_split.addLayout(side_box, 1)
            self.conv_sides.append({
                "combo": cb,
                "play": btn_play,
                "save": btn_save,
                "save_base": "В словарь",
                "text": te,
            })
        conv_right.addLayout(conv_split, 2)

        conv_foot = FlowLayout(h_spacing=6, v_spacing=4)
        self.btn_conv_open = QPushButton("↗ Открыть в I. Лента мира")
        self.btn_conv_open.clicked.connect(self._open_conv_line_in_feed)
        conv_foot.addWidget(self.btn_conv_open)
        conv_foot.addWidget(self._make_field_style_bar("conv_0", self.conv_sides[0]["text"]))
        conv_foot.addWidget(self._make_field_style_bar("conv_1", self.conv_sides[1]["text"]))
        conv_right.addLayout(conv_foot)

        conv_splitter.addWidget(conv_right_w)
        conv_splitter.setSizes([360, 620])

        # Tab 3: Dialogue Choices (collapsible conversations & branching options)
        self.tab_choices = QWidget()
        self.tabs.addTab(self.tab_choices, "III. Выбор диалога")
        ch_lay = QVBoxLayout(self.tab_choices)
        ch_top = FlowLayout(h_spacing=6, v_spacing=4)
        self.lbl_choices_count = QLabel("Развилок: 0")
        self.lbl_choices_count.setStyleSheet("font-weight: bold; color: #ffe699;")
        ch_cfg = load_capture_settings(self.db.db_path.parent)
        self._choices_newest_first = bool(ch_cfg.get("choices_newest_first", True))
        self.btn_choices_sort = QPushButton("↓ Новые сверху" if self._choices_newest_first else "↑ Старые сверху")
        self.btn_choices_sort.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_choices_sort.clicked.connect(self._toggle_choices_sort)
        self._choices_follow_mode = str(ch_cfg.get("choices_follow_mode", "follow_new"))
        self.cmb_choices_follow = QComboBox()
        self.cmb_choices_follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cmb_choices_follow.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cmb_choices_follow.setMinimumWidth(235)
        self.cmb_choices_follow.setMaximumWidth(340)
        self.cmb_choices_follow.addItem("🎯 Автофокус на новом", "follow_new")
        self.cmb_choices_follow.addItem("🔒 Зафиксировать выбор", "lock_current")
        self.cmb_choices_follow.addItem("👁 Верх на новом, выбор на старом", "scroll_top_keep")
        cfm_idx = self.cmb_choices_follow.findData(self._choices_follow_mode)
        if cfm_idx >= 0:
            self.cmb_choices_follow.setCurrentIndex(cfm_idx)
        self.cmb_choices_follow.currentIndexChanged.connect(self._on_choices_follow_changed)
        self.btn_ch_expand = QPushButton("Развернуть всё")
        self.btn_ch_collapse = QPushButton("Свернуть всё")
        ch_top.addWidget(self.lbl_choices_count)
        ch_top.addWidget(self.btn_choices_sort)
        ch_top.addWidget(self.cmb_choices_follow)
        ch_top.addWidget(self.btn_ch_expand)
        ch_top.addWidget(self.btn_ch_collapse)
        ch_lay.addLayout(ch_top)

        ch_cat_row = FlowLayout(h_spacing=6, v_spacing=4)
        self._active_choice_category = "all"
        self.choice_cat_btns: dict[str, QPushButton] = {}
        for ccode, clbl in (
            ("all", "Все"),
            ("dialogue", "Диалоги с персонажами"),
            ("quick", "Быстрые действия"),
            ("other", "Прочие развилки"),
        ):
            cb = QPushButton(clbl)
            cb.setCheckable(True)
            cb.setChecked(ccode == "all")
            cb.setMinimumWidth(0)
            cb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            cb.clicked.connect(lambda _=False, cc=ccode: self._set_choice_category(cc))
            self.choice_cat_btns[ccode] = cb
            ch_cat_row.addWidget(cb)
        ch_lay.addLayout(ch_cat_row)

        self.choice_version_bar = QWidget()
        self.choice_version_bar.setMinimumWidth(0)
        self.choice_version_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.choice_version_lay = QHBoxLayout(self.choice_version_bar)
        self.choice_version_lay.setContentsMargins(0, 0, 0, 0)
        self.choice_version_lay.setSpacing(4)
        ch_lay.addWidget(self.choice_version_bar)
        self.choice_version_bar.setVisible(False)

        ch_split = QSplitter(Qt.Orientation.Vertical)
        self.choices_tree = QTreeWidget()
        self.choices_tree.setHeaderHidden(True)
        self.choices_tree.currentItemChanged.connect(self._on_choice_tree_selected)
        self.choices_tree.itemDoubleClicked.connect(self._jump_from_choice_to_conv)
        self.btn_ch_expand.clicked.connect(self.choices_tree.expandAll)
        self.btn_ch_collapse.clicked.connect(self.choices_tree.collapseAll)
        ch_split.addWidget(self.choices_tree)

        ch_detail = QWidget()
        ch_det_lay = QVBoxLayout(ch_detail)
        self.lbl_choice_meta = QLabel("Выберите развилку или вариант диалога (без озвучки)")
        self.lbl_choice_meta.setMinimumWidth(0)
        self.lbl_choice_meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_choice_meta.setStyleSheet("color: #c8bfa8;")
        ch_det_lay.addWidget(self.lbl_choice_meta)

        ch_lanes = QHBoxLayout()
        self.choice_sides: list[dict] = []
        for _side_idx, (hdr_title, def_code) in enumerate([
            ("Основной текст", "ru"),
            ("Учебный ряд 1", "cs"),
            ("Учебный ряд 2", "en"),
        ]):
            box = QVBoxLayout()
            hdr = FlowLayout(h_spacing=4, v_spacing=4)
            lbl = QLabel(hdr_title)
            lbl.setStyleSheet("font-weight: bold; color: #ffe699;")
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(def_code))
            cb.currentIndexChanged.connect(self._render_choice_detail)
            btn_v = QPushButton("☆ В словарь")
            btn_v.clicked.connect(lambda _c=False, c=cb: self._add_choice_to_vocab(c.currentData()))
            hdr.addWidget(lbl)
            hdr.addWidget(cb)
            hdr.addWidget(btn_v)
            box.addLayout(hdr)
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(60)
            box.addWidget(te)
            ch_lanes.addLayout(box, 1)
            self.choice_sides.append({"lbl_hdr": lbl, "combo": cb, "text": te, "btn_vocab": btn_v, "vocab": btn_v})
        ch_det_lay.addLayout(ch_lanes)
        ch_split.addWidget(ch_detail)
        ch_split.setSizes([380, 200])
        ch_lay.addWidget(ch_split)

        # Tab 4: Vocabulary
        self.tab_vocab = QWidget()
        self.tabs.addTab(self.tab_vocab, "IV. Словарь")
        voc_lay = QVBoxLayout(self.tab_vocab)
        voc_split_v = QSplitter(Qt.Orientation.Vertical)
        self.vocab_list = QListWidget()
        self.vocab_list.currentRowChanged.connect(self._on_vocab_selected)
        voc_split_v.addWidget(self.vocab_list)

        voc_bottom = QWidget()
        voc_bot_lay = QVBoxLayout(voc_bottom)
        voc_sides_row = QHBoxLayout()
        self.vocab_sides: list[dict] = []
        self.vocab_side_hdrs: list[QLabel] = []
        self.vocab_play_btns: list[QPushButton] = []
        for side_idx, default_code in enumerate(("cs", "ru")):
            box = QVBoxLayout()
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(65)
            top_row = FlowLayout(h_spacing=4, v_spacing=4)
            side_hdr = QLabel("Язык A" if side_idx == 0 else "Язык B")
            side_hdr.setStyleSheet("font-weight: bold; color: #ffe699; font-size: 14px;")
            self.vocab_side_hdrs.append(side_hdr)
            top_row.addWidget(side_hdr)
            top_row.addWidget(self._make_field_style_bar(f"vocab_{side_idx}", te))
            box.addLayout(top_row)
            hdr = FlowLayout(h_spacing=4, v_spacing=4)
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(default_code))
            cb.currentIndexChanged.connect(self._render_vocab_detail)
            btn_play = QPushButton("▶ Слушать")
            btn_play.clicked.connect(lambda _c=False, c=cb: self._play_vocab_code(c.currentData()))
            self.vocab_play_btns.append(btn_play)
            hdr.addWidget(cb)
            hdr.addWidget(btn_play)
            box.addLayout(hdr)
            box.addWidget(te)
            voc_sides_row.addLayout(box, 1)
            self.vocab_sides.append({"combo": cb, "play": btn_play, "text": te})
        voc_bot_lay.addLayout(voc_sides_row)
        voc_split_v.addWidget(voc_bottom)
        voc_split_v.setSizes([380, 220])
        voc_lay.addWidget(voc_split_v)

        # Tab 5: Profiles & .kcdlj Portability
        self.tab_profiles = QWidget()
        self.tabs.addTab(self.tab_profiles, "V. Профили и перенос")
        prof_lay = QVBoxLayout(self.tab_profiles)
        self.prof_list = QListWidget()
        prof_lay.addWidget(self.prof_list)
        prof_btns = FlowLayout(h_spacing=6, v_spacing=4)
        self.prof_btns_map: dict[str, QPushButton] = {}
        for pkey, label, cb in [
            ("prof_select", "Выбрать профиль", self._ui_select_profile),
            ("prof_new", "Новый профиль", self._ui_new_profile),
            ("prof_new_pt", "Новое прохождение", self._ui_new_playthrough),
            ("prof_clear", "Очистить диалоги", self._ui_clear_dialogs),
            ("prof_delete", "Удалить профиль", self._ui_delete_profile),
            ("prof_export", "Экспорт .kcdlj", self._ui_export_kcdlj),
            ("prof_import", "Импорт .kcdlj", self._ui_import_kcdlj),
        ]:
            b = QPushButton(label)
            b.clicked.connect(cb)
            self.prof_btns_map[pkey] = b
            prof_btns.addWidget(b)
        prof_lay.addLayout(prof_btns)

        # Tab 6: Languages, Game Path & Cache
        self.tab_settings = QWidget()
        self.tabs.addTab(self.tab_settings, "VI. Языки и настройки")
        set_lay = QVBoxLayout(self.tab_settings)
        path_row = QHBoxLayout()
        self.lbl_game_path = QLabel()
        self.lbl_game_path.setMinimumWidth(0)
        self.lbl_game_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.btn_browse_game = QPushButton("Выбрать папку KCD2...")
        self.btn_browse_game.clicked.connect(self._ui_browse_game)
        path_row.addWidget(self.lbl_game_path, 1)
        path_row.addWidget(self.btn_browse_game)
        set_lay.addLayout(path_row)

        cap_cfg = load_capture_settings(self.db.db_path.parent)
        cap_opts_row = FlowLayout(h_spacing=14, v_spacing=4)
        self.chk_record_ambient = QCheckBox("Записывать фоновые реплики окружающих NPC (Ambient)")
        self.chk_record_ambient.setChecked(cap_cfg["record_ambient"])
        self.chk_record_ambient.toggled.connect(self._save_capture_ui)
        self.chk_audio_preload = QCheckBox("Прогревать озвучку в память при старте")
        self.chk_audio_preload.setToolTip(
            "При запуске заранее индексирует оглавление голосовых PAK в ОЗУ (без записи на диск),\n"
            "чтобы первое нажатие «Слушать» воспроизводилось без задержки «Загружаю...»."
        )
        self.chk_audio_preload.setChecked(cap_cfg.get("audio_preload_on_start", False))
        self.chk_audio_preload.toggled.connect(self._save_capture_ui)
        self.chk_audio_pak_cache = QCheckBox("Кэшировать оглавление голосовых PAK на диск")
        self.chk_audio_pak_cache.setToolTip(
            "Сохраняет только карту смещений (оглавление) голосовых PAK на диск,\n"
            "чтобы ускорить холодный старт после перезапуска программы."
        )
        self.chk_audio_pak_cache.setChecked(cap_cfg.get("audio_pak_index_cache", False))
        self.chk_audio_pak_cache.toggled.connect(self._save_capture_ui)
        cap_opts_row.addWidget(self.chk_record_ambient)
        cap_opts_row.addWidget(self.chk_audio_preload)
        cap_opts_row.addWidget(self.chk_audio_pak_cache)
        set_lay.addLayout(cap_opts_row)

        ui_mode_row = FlowLayout(h_spacing=10, v_spacing=4)
        self.lbl_ui_mode_title = QLabel("Режим интерфейса в игре:")
        ui_mode_row.addWidget(self.lbl_ui_mode_title)
        self.cmb_ui_mode = QComboBox()
        self._refresh_ui_modes()
        self.cmb_ui_mode.currentIndexChanged.connect(self._on_ui_mode_changed)
        ui_mode_row.addWidget(self.cmb_ui_mode)

        self.lbl_ui_locale_title = QLabel("Язык интерфейса:")
        ui_mode_row.addWidget(self.lbl_ui_locale_title)
        self.cmb_ui_locale = QComboBox()
        self.cmb_ui_locale.addItem("Авто (язык игры)", "auto")
        for code, short, _eng, native, _st in ALL_16_LANGS:
            self.cmb_ui_locale.addItem(f"[{short}] {native}", code)
        cur_ul = str(cap_cfg.get("ui_locale") or "auto").strip().lower()
        idx_ul = max(0, self.cmb_ui_locale.findData(cur_ul))
        self.cmb_ui_locale.setCurrentIndex(idx_ul)
        self.cmb_ui_locale.currentIndexChanged.connect(self._on_ui_locale_changed)
        ui_mode_row.addWidget(self.cmb_ui_locale)
        set_lay.addLayout(ui_mode_row)

        dep_box = QFrame()
        dep_box.setStyleSheet("QFrame { background: #16120c; border: 1px solid #5c4b2d; border-radius: 5px; }")
        dep_lay = QVBoxLayout(dep_box)
        dep_lay.setContentsMargins(10, 8, 10, 8)
        dep_lay.setSpacing(6)
        self.lbl_dep_diag = QLabel("Диагностика зависимостей KCD2...")
        self.lbl_dep_diag.setWordWrap(True)
        self.lbl_dep_diag.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_dep_diag.setOpenExternalLinks(True)
        self.lbl_dep_diag.setStyleSheet("border: none; background: transparent; color: #f6ebd4; font-size: 13px;")
        dep_lay.addWidget(self.lbl_dep_diag)
        dep_btns = FlowLayout(h_spacing=8, v_spacing=4)
        self.btn_dep_refresh = QPushButton("↻ Проверить зависимости")
        self.btn_dep_refresh.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dep_refresh.clicked.connect(self._refresh_dependency_ui)
        self.btn_dep_deploy = QPushButton("Установить / обновить компоненты мода")
        self.btn_dep_deploy.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dep_deploy.clicked.connect(self._ui_deploy_game_components)
        self.btn_dep_speaklog = QPushButton("Включить SpeakLog=*")
        self.btn_dep_speaklog.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dep_speaklog.clicked.connect(self._ui_enable_speaklog)
        dep_btns.addWidget(self.btn_dep_refresh)
        dep_btns.addWidget(self.btn_dep_deploy)
        dep_btns.addWidget(self.btn_dep_speaklog)
        dep_lay.addLayout(dep_btns)
        set_lay.addWidget(dep_box)

        self.lbl_vp_hdr = QLabel("ОБНАРУЖЕННЫЕ ЯЗЫКОВЫЕ ПАКЕТЫ В LOCALIZATION/")
        self.lbl_vp_hdr.setStyleSheet("color: #f5d97e; font-weight: bold; font-size: 14px; margin-top: 6px;")
        set_lay.addWidget(self.lbl_vp_hdr)

        self.voice_scroll = QScrollArea()
        self.voice_scroll.setWidgetResizable(True)
        self.voice_scroll.setStyleSheet("QScrollArea { border: 1px solid #5c4b2d; background: #14110c; }")
        self.voice_cards_host = QWidget()
        self.voice_cards_lay = QVBoxLayout(self.voice_cards_host)
        self.voice_cards_lay.setSpacing(6)
        self.voice_cards_lay.setContentsMargins(6, 6, 6, 6)
        self.voice_scroll.setWidget(self.voice_cards_host)
        set_lay.addWidget(self.voice_scroll, 1)

        cache_row = FlowLayout(h_spacing=6, v_spacing=4)
        self.lbl_cache_limit = QLabel("Лимит ОЗУ-кэша аудио (МиБ):")
        cache_row.addWidget(self.lbl_cache_limit)
        self.spin_cache = QSpinBox()
        self.spin_cache.setRange(0, 2048)
        self.spin_cache.setValue(128)
        self.btn_apply_cache = QPushButton("Применить лимит")
        self.btn_apply_cache.clicked.connect(self._ui_apply_cache_limit)
        self.btn_clear_cache = QPushButton("Очистить кэш приложения")
        self.btn_clear_cache.clicked.connect(self._ui_clear_app_cache)
        self.btn_rescan_voices = QPushButton("↻ Проверить папку")
        self.btn_rescan_voices.clicked.connect(self._refresh_voices)
        cache_row.addWidget(self.spin_cache)
        cache_row.addWidget(self.btn_apply_cache)
        cache_row.addWidget(self.btn_clear_cache)
        cache_row.addWidget(self.btn_rescan_voices)
        set_lay.addLayout(cache_row)

        for lst in (self.ev_list, self.conv_lines, self.vocab_list):
            lst.setWordWrap(True)
            lst.setTextElideMode(Qt.TextElideMode.ElideNone)
            lst.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            lst.setResizeMode(QListWidget.ResizeMode.Adjust)

        # Bottom Audio Player Bar (Timeline row ABOVE buttons row so buttons never overlap slider)
        player_box = QVBoxLayout()
        player_box.setSpacing(4)
        player_box.setContentsMargins(0, 4, 0, 0)

        timeline_row = QHBoxLayout()
        timeline_row.setSpacing(8)
        self.slider = ABTimelineSlider()
        self.slider.setRange(0, 1000)
        self.slider.seek_started.connect(lambda: setattr(self, "seeking_drag", True))
        self.slider.seek_finished.connect(self._ui_seek_ratio)
        self.slider.ab_changed.connect(self._ui_ab_dragged)
        self.lbl_pos = QLabel("0.0s / 0.0s")
        self.lbl_pos.setMinimumWidth(96)
        timeline_row.addWidget(self.slider, 1)
        timeline_row.addWidget(self.lbl_pos)
        player_box.addLayout(timeline_row)

        player_bar = FlowLayout(h_spacing=6, v_spacing=4)
        self.btn_pause = QPushButton("⏸ Пауза")
        self.btn_pause.clicked.connect(self._ui_toggle_pause)
        self.btn_stop = QPushButton("■ Стоп")
        self.btn_stop.clicked.connect(self._ui_stop)
        self.btn_repeat = QPushButton("↻ Повтор: Выкл")
        self.btn_repeat.clicked.connect(self._ui_toggle_repeat)
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["0.75x", "1.0x", "1.25x"])
        self.speed_combo.setCurrentIndex(1)
        self.speed_combo.currentTextChanged.connect(self._ui_change_speed)
        self.btn_a = QPushButton("A: 0.0s")
        self.btn_a.clicked.connect(self._ui_mark_a)
        self.btn_b = QPushButton("B: 0.0s")
        self.btn_b.clicked.connect(self._ui_mark_b)
        self.btn_ab_loop = QPushButton("A–B: Выкл")
        self.btn_ab_loop.clicked.connect(self._ui_toggle_ab)

        for w in (self.btn_pause, self.btn_stop, self.btn_repeat, self.speed_combo, self.btn_a, self.btn_b, self.btn_ab_loop):
            if isinstance(w, QPushButton):
                w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            player_bar.addWidget(w)
        player_box.addLayout(player_bar)
        root_lay.addLayout(player_box)

    def _tr(self, key_: str, /, **kwargs) -> str:
        loc = getattr(self, "_ui_loc", None) or self._current_ui_locale()
        return ui_tr(loc, key_, **kwargs)

    _SCENE_LOCALIZATIONS: dict[str, dict[str, str]] = {
        "world": {"ru": "Мир", "en": "World", "cs": "Svět", "pl": "Świat", "uk": "Світ", "de": "Welt", "fr": "Monde"},
        "мир": {"ru": "Мир", "en": "World", "cs": "Svět", "pl": "Świat", "uk": "Світ", "de": "Welt", "fr": "Monde"},
        "open_world": {"ru": "Открытый мир", "en": "Open World", "cs": "Otevřený svět", "pl": "Otwarty świat", "uk": "Відкритий світ", "de": "Offene Welt", "fr": "Monde ouvert"},
        "открытый мир": {"ru": "Открытый мир", "en": "Open World", "cs": "Otevřený svět", "pl": "Otwarty świat", "uk": "Відкритий світ", "de": "Offene Welt", "fr": "Monde ouvert"},
        "horse": {"ru": "Лошадь", "en": "Horse", "cs": "Kůň", "pl": "Koń", "uk": "Кінь", "de": "Pferd", "fr": "Cheval"},
        "combat": {"ru": "Бой", "en": "Combat", "cs": "Boj", "pl": "Walka", "uk": "Бій", "de": "Kampf", "fr": "Combat"},
        "boj_a_zraneni": {"ru": "Бой и ранения", "en": "Combat & Injuries", "cs": "Boj a zranění", "pl": "Walka i rany", "uk": "Бій і поранення", "de": "Kampf & Verletzungen", "fr": "Combat et blessures"},
        "stavy_hrace_unavahlad": {"ru": "Усталость и голод", "en": "Fatigue & Hunger", "cs": "Únava a hlad", "pl": "Zmęczenie i głód", "uk": "Втома і голод", "de": "Müdigkeit & Hunger", "fr": "Fatigue et faim"},
        "stavy_hrace": {"ru": "Состояние героя", "en": "Hero State", "cs": "Stav hráče", "pl": "Stan bohatera", "uk": "Стан героя", "de": "Zustand", "fr": "État du héros"},
        "reakce_na_stav_hrace": {"ru": "Реакции", "en": "Reactions", "cs": "Reakce", "pl": "Reakcje", "uk": "Реакції", "de": "Reaktionen", "fr": "Réactions"},
        "реакции": {"ru": "Реакции", "en": "Reactions", "cs": "Reakce", "pl": "Reakcje", "uk": "Реакції", "de": "Reaktionen", "fr": "Réactions"},
        "legacy_of_the_forge": {"ru": "Наследие кузницы", "en": "Legacy of the Forge", "cs": "Odkaz kovárny", "pl": "Dziedzictwo kuźni", "uk": "Спадщина кузні", "de": "Vermächtnis der Schmiede", "fr": "Héritage de la forge"},
        "dlc2_lore_dialogy": {"ru": "Наследие кузницы", "en": "Legacy of the Forge", "cs": "Odkaz kovárny", "pl": "Dziedzictwo kuźni", "uk": "Спадщина кузні", "de": "Vermächtnis der Schmiede", "fr": "Héritage de la forge"},
        "наследие кузницы": {"ru": "Наследие кузницы", "en": "Legacy of the Forge", "cs": "Odkaz kovárny", "pl": "Dziedzictwo kuźni", "uk": "Спадщина кузні", "de": "Vermächtnis der Schmiede", "fr": "Héritage de la forge"},
        "pocestny": {"ru": "Путник", "en": "Wayfarer", "cs": "Pocestný", "pl": "Wędrowiec", "uk": "Подорожній", "de": "Wanderer", "fr": "Voyageur"},
        "путник": {"ru": "Путник", "en": "Wayfarer", "cs": "Pocestný", "pl": "Wędrowiec", "uk": "Подорожній", "de": "Wanderer", "fr": "Voyageur"},
        "minihry": {"ru": "Мини-игры", "en": "Mini-games", "cs": "Minihry", "pl": "Minigry", "uk": "Міні-ігри", "de": "Minispiele", "fr": "Mini-jeux"},
        "мини-игры": {"ru": "Мини-игры", "en": "Mini-games", "cs": "Minihry", "pl": "Minigry", "uk": "Міні-ігри", "de": "Minispiele", "fr": "Mini-jeux"},
        "pozdravy_na_zacatku_dialogu": {"ru": "Приветствие", "en": "Greeting", "cs": "Pozdrav", "pl": "Powitanie", "uk": "Привітання", "de": "Begrüßung", "fr": "Salutation"},
        "приветствие": {"ru": "Приветствие", "en": "Greeting", "cs": "Pozdrav", "pl": "Powitanie", "uk": "Привітання", "de": "Begrüßung", "fr": "Salutation"},
        "setkanivratbori1": {"ru": "Встреча в Ратборже", "en": "Meeting in Ratboř", "cs": "Setkání v Ratboři", "pl": "Spotkanie w Ratborzu", "uk": "Зустріч у Ратборі", "de": "Treffen in Ratboř", "fr": "Rencontre à Ratboř"},
        "setkanivratbori": {"ru": "Встреча в Ратборже", "en": "Meeting in Ratboř", "cs": "Setkání v Ratboři", "pl": "Spotkanie w Ratborzu", "uk": "Зустріч у Ратборі", "de": "Treffen in Ratboř", "fr": "Rencontre à Ratboř"},
    }

    def _localize_scene_name(self, raw_scene: str) -> str:
        sc = str(raw_scene or "").strip()
        if not sc or sc.casefold() in ("world", "мир"):
            return self._tr("scene_world")
        loc = getattr(self, "_ui_loc", "ru")
        key = sc.casefold()
        entry = self._SCENE_LOCALIZATIONS.get(key) or self._SCENE_LOCALIZATIONS.get(re.sub(r"\d+$", "", key))
        if entry:
            return entry.get(loc) or entry.get("en") or entry.get("ru") or sc
        # Fallback for unseen internal keys (snake_case / camelCase): make human-readable instead of raw key
        if "_" in sc or re.search(r"[a-z][A-Z]", sc):
            cleaned = re.sub(r"\d+$", "", sc)
            cleaned = re.sub(r"([a-z])([A-Z])", r"\1 \2", cleaned).replace("_", " ").strip()
            if cleaned:
                return cleaned[:1].upper() + cleaned[1:]
        return sc

    def _localize_group_title(self, raw_title: str, *, short_bv: bool = False) -> str:
        t = str(raw_title or "").strip()
        if not t:
            return self._tr("grp_dlg_world")
        if t == "Прочие развилки":
            return self._tr("other_choices")
        if t == "Диалог (Мир)":
            return self._tr("grp_dlg_world")
        if t.startswith("Диалог с "):
            return self._tr("grp_dlg_with", npc=self._localize_scene_name(t[len("Диалог с "):].strip()))
        if t.startswith("Диалог: "):
            return self._tr("grp_dlg_list", npcs=t[len("Диалог: "):].strip())
        if t.startswith("Диалог (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Диалог ("):-1].strip())
            return self._tr("grp_dlg_scene", scene=sc)
        if t.startswith("Быстрое взаимодействие: "):
            return self._tr("grp_bv_with" if short_bv else "grp_bv_full", npcs=t[len("Быстрое взаимодействие: "):].strip())
        if t.startswith("Быстрое взаимодействие (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Быстрое взаимодействие ("):-1].strip())
            return self._tr("grp_bv_scene", scene=sc)
        if t.startswith("Мысли Генри (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Мысли Генри ("):-1].strip())
            return self._tr("grp_thoughts", scene=sc)
        if t.startswith("Фоновая сценка: "):
            return self._tr("grp_ambient", npcs=t[len("Фоновая сценка: "):].strip())
        if t.startswith("Фоновая сценка (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Фоновая сценка ("):-1].strip())
            return self._tr("grp_ambient_scene", scene=sc)
        return self._localize_scene_name(t)

    def _localize_speaker(self, ev: dict) -> str:
        if ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice":
            return self._tr("spk_henry_choice")
        return self._format_speaker_for_display(ev)

    def _build_groups_cached(self, events: list[dict], overrides: list[dict] | None = None) -> list[dict]:
        """Cache build_conversation_groups across repeated calls in refresh_all/tabs."""
        n = len(events)
        first_uid = events[0].get("event_uid") if n else None
        mid_uid = events[n // 2].get("event_uid") if n else None
        last_uid = events[-1].get("event_uid") if n else None
        sync_sig = getattr(self, "_db_sync_sig", None)
        if sync_sig is None:
            sync_sig = self.db.get_sync_signature()
        is_full = events is getattr(self, "events", None)
        if is_full:
            scope: tuple = ("full",)
        else:
            q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
            mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
            scope = ("filtered", getattr(self, "_active_role_filter", "all"), q, mode, self._is_search_filter_mode())
        ov_sig = tuple(
            (
                o.get("override_id"),
                o.get("override_type"),
                o.get("target_key"),
                o.get("payload_json") if "payload_json" in o else json.dumps(o.get("payload") or {}, sort_keys=True),
                o.get("created_at"),
            )
            for o in (overrides or ())
        )
        key = (sync_sig, scope, n, first_uid, mid_uid, last_uid, ov_sig)
        cache = getattr(self, "_groups_cache", None)
        if cache is None:
            cache = {}
            self._groups_cache = cache
        if key in cache:
            return cache[key]
        groups = build_conversation_groups(events, overrides=overrides)
        if len(cache) >= 4:
            cache.clear()
        cache[key] = groups
        return groups

    def refresh_all(self, *, full: bool = True) -> None:
        ctx = self.db.get_active_context()
        self.lbl_ctx.setText(self._tr("ctx_header", profile=ctx["profile_name"], playthrough=ctx["playthrough_name"]))
        if self.game_dir is not None:
            self.lbl_game.setText(self._tr("game_found", path=self.game_dir))
            self.lbl_game.setStyleSheet("color: #a6e278;")
            self.lbl_game_path.setText(str(self.game_dir))
        else:
            self.lbl_game.setText(self._tr("game_not_found"))
            self.lbl_game.setStyleSheet("color: #f0a860;")
            self.lbl_game_path.setText(self._tr("not_selected"))

        events: list[dict] = []
        synced_sig = None
        for _ in range(3):
            sig_before = self.db.get_sync_signature()
            events = self.db.get_events(ctx["profile_id"], ctx["playthrough_id"])
            sig_after = self.db.get_sync_signature()
            if sig_before == sig_after:
                synced_sig = sig_after
                break
        self.events = events
        self._db_sync_sig = synced_sig
        self._write_active_records_jsonl()
        self._refresh_conversations()
        self._refresh_choices_tab()
        self._apply_filter()
        self._refresh_vocab()
        self._refresh_profiles()
        if full:
            self._refresh_dependency_ui()
            self._refresh_voices()
            self._refresh_all_lang_combos()
            self._sync_game_lua()

    def _write_active_records_jsonl(self) -> None:
        # When Supervisor is running on the default DB, it is the single authoritative writer.
        try:
            if (
                self._is_supervisor_running()
                and self.db.db_path.resolve() == (get_default_data_dir() / "journal.db").resolve()
            ):
                return
        except OSError:
            pass
        lines = []
        seen_uids: set[str] = set()
        for ev in self.events:
            uid = str(ev.get("event_uid") or "")
            if uid:
                seen_uids.add(uid)
            row = {
                "sequence_in_log": ev["sequence_in_profile"],
                "sequence_in_profile": ev["sequence_in_profile"],
                "event_uid": uid,
                "profile_id": ev.get("profile_id", ""),
                "playthrough_id": ev.get("playthrough_id", ""),
                "voice_path": ev["voice_path"],
                "text_key": ev["text_key"],
                "translations": ev["translations"],
                "voice_candidates": {},
            }
            lines.append(json.dumps(row, ensure_ascii=False))
        # Keep vocabulary cards playable even after clearing profile dialogs.
        try:
            for card in self.db.get_vocabulary():
                uid = str(card.get("event_uid") or "")
                if not uid or uid in seen_uids:
                    continue
                seen_uids.add(uid)
                seq_p = int(card.get("sequence_in_profile") or 0)
                lines.append(json.dumps({
                    "sequence_in_log": seq_p,
                    "sequence_in_profile": seq_p,
                    "event_uid": uid,
                    "profile_id": card.get("profile_id", ""),
                    "playthrough_id": "",
                    "voice_path": card.get("voice_path", ""),
                    "text_key": card.get("text_key", ""),
                    "translations": card.get("translations") or {},
                    "voice_candidates": {},
                }, ensure_ascii=False))
        except Exception:
            pass
        # Avoid overwriting with a stale snapshot if DB advanced during UI build.
        try:
            if self.db.get_sync_signature() != getattr(self, "_db_sync_sig", None):
                return
        except Exception:
            pass
        from journal_supervisor import _safe_atomic_write_text
        _safe_atomic_write_text(
            self.records_jsonl,
            "\n".join(lines) + ("\n" if lines else ""),
        )

    def _on_db_sync_tick(self) -> None:
        now = time.monotonic()
        if now - getattr(self, "_last_sup_check", 0.0) >= 3.0:
            self._last_sup_check = now
            self._ensure_supervisor_running()
            if self.isVisible():
                self._refresh_supervisor_ui()
                try:
                    new_loc = self._current_ui_locale()
                    if new_loc and new_loc != getattr(self, "_ui_loc", None):
                        self._apply_ui_locale()
                        self.refresh_all(full=True)
                except Exception:
                    pass
        if not self.isVisible():
            return
        try:
            sig = self.db.get_sync_signature()
            if sig != getattr(self, "_db_sync_sig", None):
                self.refresh_all(full=False)
        except Exception:
            pass

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.overlay.mode == "overlay" and event.button() == Qt.MouseButton.LeftButton:
            win_handle = self.windowHandle()
            if win_handle is not None and win_handle.startSystemMove():
                self._overlay_drag_offset = None
                event.accept()
                return
            self._overlay_drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._overlay_drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._overlay_drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._overlay_drag_offset = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._shutdown()
        super().closeEvent(event)
        if not self._managed_by_main:
            self.deleteLater()

    def _shutdown(self) -> None:
        if getattr(self, "_shutting_down", False):
            return
        self._shutting_down = True
        self.poll_timer.stop()
        self.sync_timer.stop()
        self._steam_blink_timer.stop()
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        if hasattr(self, "_search_index_cache"):
            self._search_index_cache.clear()
        if hasattr(self, "_groups_cache"):
            self._groups_cache.clear()
        self.overlay.shutdown()
        srv = getattr(self, "_single_instance_server", None)
        if srv is not None:
            srv.close()
        self.audio.shutdown()
        for layout in self.findChildren(FlowLayout):
            while layout.count():
                layout.takeAt(0)



def main() -> int:
    argv = sys.argv[1:]
    if {"--audio-worker", "--supervisor", "--install-helper"}.intersection(argv):
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    if "--audio-worker" in argv:
        worker_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "tools"
        if not worker_dir.is_dir():
            worker_dir = WORKER_PATH.parent
        if str(worker_dir) not in sys.path:
            sys.path.insert(0, str(worker_dir))
        import audio_worker  # noqa: E402
        audio_worker.main()
        return 0

    if "--supervisor" in argv:
        sup_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "tools"
        if not sup_dir.is_dir():
            sup_dir = TOOLS_DIR
        if str(sup_dir) not in sys.path:
            sys.path.insert(0, str(sup_dir))
        import journal_supervisor  # noqa: E402
        journal_supervisor.main([a for a in argv if a != "--supervisor"])
        return 0

    if "--install-helper" in argv:
        tools_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "tools"
        if not tools_dir.is_dir():
            tools_dir = TOOLS_DIR
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import install_diagnostics  # noqa: E402
        return install_diagnostics.cli_main([a for a in argv if a != "--install-helper"])

    if "--export-diagnostics" in argv:
        tools_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "tools"
        if not tools_dir.is_dir():
            tools_dir = TOOLS_DIR
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import export_diagnostics  # noqa: E402
        return export_diagnostics.main([a for a in argv if a != "--export-diagnostics"])

    steam_launch = "--steam-launch" in argv
    use_overlay = "--overlay" in argv
    start_hidden = "--start-hidden" in argv
    toggle_existing = "--toggle" in argv
    exit_existing = "--exit-desktop" in argv

    if steam_launch:
        data_dir = get_default_data_dir()
        game_dir = locate_kcd2_game_dir()
        cur_ui_mode = _effective_ui_mode(data_dir, game_dir)
        if cur_ui_mode == "classic_scaleform":
            ipc_sup = _send_single_instance_command("ensure_supervisor")
            if ipc_sup == "ok":
                return 0
            if ipc_sup == "error":
                return 1
            return 0 if _spawn_detached_supervisor(data_dir, game_dir) else 1
        use_overlay = True
        start_hidden = True
    elif use_overlay and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            save_capture_settings({"ui_mode": "desktop_overlay"})
        except Exception:
            pass

    hotkey_mode = "home"
    for arg in argv:
        if arg.startswith("--hotkey="):
            val = arg.split("=", 1)[1].strip().lower()
            if val in {"home", "ctrl_alt_j"}:
                hotkey_mode = val

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KCD2.LanguageJournal.Desktop")
        except Exception:
            pass
    app = QApplication(sys.argv)

    target_cmd = (
        "exit_desktop" if exit_existing else "toggle_overlay"
        if toggle_existing
        else ("prepare_overlay" if (use_overlay and start_hidden) else ("show_overlay" if use_overlay else "show_desktop"))
    )
    server_name = _single_instance_server_name()
    ipc_status = _send_single_instance_command(target_cmd, server_name=server_name)
    if ipc_status != "no_server" or exit_existing:
        app.shutdown()
        return 1 if ipc_status == "error" else 0

    q_icon = get_kcd_app_icon()
    if not q_icon.isNull():
        app.setWindowIcon(q_icon)
    win = MainWindow(
        initial_mode=("overlay" if use_overlay else "desktop"),
        start_hidden=start_hidden,
        hotkey_mode=hotkey_mode,
    )
    win._managed_by_main = True
    if not q_icon.isNull():
        win.setWindowIcon(q_icon)

    server = QLocalServer(win)
    if server.listen(server_name):
        win._single_instance_server = server

        def _on_new_instance_conn() -> None:
            while server.hasPendingConnections():
                conn = server.nextPendingConnection()
                if conn is None:
                    continue
                if conn.bytesAvailable() or conn.waitForReadyRead(1000):
                    raw = bytes(conn.readAll()).decode("utf-8", errors="ignore").strip()
                    try:
                        win.handle_instance_command(raw)
                        conn.write(b"OK\n")
                    except Exception as exc:
                        conn.write(f"ERR: {exc}\n".encode("utf-8", errors="replace"))
                    conn.flush()
                    if conn.bytesToWrite():
                        conn.waitForBytesWritten(1000)
                conn.close()
                conn.deleteLater()

        server.newConnection.connect(_on_new_instance_conn)
    else:
        win._shutdown()
        error = server.errorString()
        win.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.shutdown()
        raise RuntimeError(f"Cannot listen on {server_name}: {error}")

    if use_overlay:
        win.overlay.install_global_hotkey(app)
        if win.overlay.hotkey_mode == "home" and win.overlay._should_register_home_hotkey() and win.overlay._registered_hotkey_id is None:
            win.overlay.hotkey_mode = "ctrl_alt_j"
            win.overlay.install_global_hotkey(app)
    elif str(load_capture_settings(win.db.db_path.parent).get("ui_mode") or "desktop_overlay") == "desktop_overlay":
        win.overlay.install_global_hotkey(app)

    if use_overlay and start_hidden:
        win.hide()
    elif use_overlay:
        win.overlay.show_overlay(pause_from_user=True)
    elif start_hidden:
        win.hide()
    else:
        win.setWindowState((win.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        win.show()
        win.raise_()
        win.activateWindow()
    try:
        rc = app.exec()
    finally:
        win._shutdown()
        relaunch = win._hud_relaunch_args
        win.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.shutdown()
    if rc == 0 and relaunch:
        subprocess.Popen(
            relaunch,
            cwd=Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT,
            env=_independent_process_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
