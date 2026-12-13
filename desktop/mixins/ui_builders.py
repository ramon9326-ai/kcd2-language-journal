"""Tab and player-bar UI construction mixin for MainWindow."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from journal_store import ALL_16_LANGS
from profile_db import load_capture_settings

try:
    from constants import TEXT_LANGS
    from widgets import ABTimelineSlider, ConvTreeWidget, FlowLayout
except ImportError:
    from desktop.constants import TEXT_LANGS
    from desktop.widgets import ABTimelineSlider, ConvTreeWidget, FlowLayout


class UiBuildersMixin:
    """Builds the 6 main tabs and bottom audio player bar for MainWindow."""

    def _build_feed_tab(self, t_cfg: dict) -> None:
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

    def _build_conversations_tab(self, t_cfg: dict) -> None:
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
        from PySide6.QtWidgets import QCheckBox as _QCheckBox
        self.chk_conv_autoplay = _QCheckBox("🔊 Автоплей ↑")
        self.chk_conv_autoplay.setChecked(False)
        self.chk_conv_autoplay.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.chk_conv_autoplay.setToolTip(
            "Последовательное проигрывание реплик беседы от старых к новым (не работает при включённом повторе фразы)"
        )
        self.btn_conv_editor = QPushButton("✎ Редактор")
        self.btn_conv_editor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_editor.setToolTip("Инструменты редактирования беседы и говорящего")
        self.btn_conv_editor.clicked.connect(self._show_conv_editor_popup)
        conv_hdr_row1.addWidget(self.btn_conv_sort)
        conv_hdr_row1.addWidget(self.lbl_conv_hdr)
        conv_hdr_row1.addWidget(self.cmb_conv_follow)
        conv_hdr_row1.addWidget(self.chk_conv_autoplay)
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

    def _build_choices_tab(self, t_cfg: dict) -> None:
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

    def _build_vocab_tab(self, t_cfg: dict) -> None:
        self.tab_vocab = QWidget()
        self.tabs.addTab(self.tab_vocab, "IV. Словарь")
        voc_lay = QVBoxLayout(self.tab_vocab)
        voc_filter_row = QHBoxLayout()
        voc_filter_row.addWidget(QLabel("Словарь / категория:"))
        self.vocab_category_combo = QComboBox()
        self.vocab_category_combo.setMinimumWidth(260)
        self.vocab_category_combo.addItem("Все словари", "__all__")
        self.vocab_category_combo.currentIndexChanged.connect(lambda *_: self._refresh_vocab())
        voc_filter_row.addWidget(self.vocab_category_combo)
        voc_filter_row.addStretch(1)
        voc_lay.addLayout(voc_filter_row)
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

    def _build_profiles_tab(self) -> None:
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


    def _build_settings_tab(self) -> None:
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
        self.btn_dep_download = QPushButton("Скачать ASI-зависимости (GitHub)")
        self.btn_dep_download.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dep_download.clicked.connect(self._ui_download_third_party_deps)
        dep_btns.addWidget(self.btn_dep_refresh)
        dep_btns.addWidget(self.btn_dep_download)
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
        self.btn_export_diagnostics = QPushButton("Экспорт диагностики")
        self.btn_export_diagnostics.clicked.connect(self._ui_export_diagnostics)
        self.btn_open_logs = QPushButton("Открыть папку логов")
        self.btn_open_logs.clicked.connect(self._ui_open_logs_dir)
        cache_row.addWidget(self.spin_cache)
        cache_row.addWidget(self.btn_apply_cache)
        cache_row.addWidget(self.btn_clear_cache)
        cache_row.addWidget(self.btn_rescan_voices)
        cache_row.addWidget(self.btn_export_diagnostics)
        cache_row.addWidget(self.btn_open_logs)
        set_lay.addLayout(cache_row)

        self.tab_library = self._build_library_tab()
        self.tabs.addTab(self.tab_library, "VII. Библиотека игры")

    def _build_player_bar(self, root_lay: QVBoxLayout) -> None:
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
