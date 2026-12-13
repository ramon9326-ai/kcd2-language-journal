"""Offline Game Dialogue & Character Library tab mixin for MainWindow."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from game_library import (
    build_library_index,
    get_library_stats,
    query_library_groups,
    query_library_lines,
)
from journal_store import get_voice_pack_status


_SCENE_LABELS_RU: dict[str, str] = {
    "open_world": "Открытый мир",
    "trosecko": "Троски",
    "kutnohorsko": "Кутна-Гора",
    "random_events": "Случайные встречи",
    "utils": "Системное",
    "klaster": "Монастырь",
    "gossip_a_situace": "Слухи и ситуации",
    "shop": "Торговля и лавки",
    "svepomoc": "Взаимопомощь и реакция NPC",
    "punishment": "Стража и наказания",
    "svatba": "Свадьба",
    "prepadeninaceste": "Нападение на дороге",
    "skirmish_barks": "Боевые выкрики",
    "combat": "Бой",
    "professions": "Ремесленники и профессии",
    "zikmunduvtabor": "Лагерь Сигизмунда",
    "pocestny": "Путники",
    "samomluva_obecna": "Мысли вслух",
    "klaster_hibernate_mode": "Режим монастыря",
    "sedmstatecnych2": "Семь смелых",
    "kubaparalu": "Куба Парал",
    "nebakovpruzkum": "Разведка Небакова",
    "kralovskestribro": "Королевское серебро",
    "bohuta__cirkevni_rada": "Богута — церковный совет",
    "prepadenivlasskehodvora": "Нападение на Влашский двор",
    "legacy_of_the_forge": "Наследие кузницы",
    "fandici_barky": "Толпа и зеваки",
}


def _humanize_scene(scene: str, ui_locale: str) -> str:
    if ui_locale != "ru":
        return scene.replace("_", " ").replace("/", " / ")
    parts: list[str] = []
    for p in scene.split("/"):
        low = p.casefold()
        if low in _SCENE_LABELS_RU:
            parts.append(_SCENE_LABELS_RU[low])
        else:
            parts.append(p.replace("_", " ").capitalize())
    return " / ".join(parts)


_DIALOG_LABELS_RU: dict[str, str] = {
    "cin": "Кат-сцена",
    "dial": "Общий диалог",
    "bark": "Реплики и выкрики",
    "goss": "Слухи",
    "ques": "Подсказки по квесту",
    "misc": "Прочее",
    "ptac": "Диалог с Птачеком",
    "ruth": "Диалог с Рутхардом",
    "roza": "Диалог с Розой",
    "henr": "Генри",
    "hans": "Диалог с Гансом",
    "kona": "Диалог с Конаржем",
}


def _humanize_group(gname: str, ui_locale: str) -> str:
    """Scene group name is ``scene|dialog``: show 'Сцена ▸ Диалог'."""
    if "|" not in gname:
        return _humanize_scene(gname, ui_locale)
    scene, dialog = gname.rsplit("|", 1)
    if ui_locale == "ru":
        dlg = _DIALOG_LABELS_RU.get(dialog.casefold(), f"Диалог: {dialog}")
    else:
        dlg = f"Dialog: {dialog}"
    return f"{_humanize_scene(scene, ui_locale)} ▸ {dlg}"


def _humanize_speaker(speaker: str, ui_locale: str) -> str:
    if ui_locale != "ru":
        return speaker
    if speaker.startswith("Goss ["):
        return speaker.replace("Goss [", "Слухи / прохожий [", 1)
    if speaker.startswith("Shop ["):
        return speaker.replace("Shop [", "Торговец [", 1)
    if speaker.startswith("Combat ["):
        return speaker.replace("Combat [", "Боец [", 1)
    if speaker.startswith("Punish ["):
        return speaker.replace("Punish [", "Стражник [", 1)
    return speaker


class _LibraryIndexWorker(QThread):
    progress = Signal(int, str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, game_dir: Path, db_path: Path) -> None:
        super().__init__()
        self.game_dir = game_dir
        self.db_path = db_path

    def run(self) -> None:
        try:
            stats = build_library_index(
                self.game_dir,
                self.db_path,
                progress_cb=lambda pct, msg: self.progress.emit(pct, msg),
            )
            self.finished_ok.emit(stats)
        except Exception as exc:
            self.failed.emit(str(exc))


class LibraryTabMixin:
    def _library_db_path(self) -> Path:
        return Path(self.db.db_path).parent / "game_library.db"

    def _build_library_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.btn_lib_index = QPushButton("🔍 Проиндексировать диалоги игры")
        self.btn_lib_index.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_lib_index.clicked.connect(self._on_lib_build_index)
        top.addWidget(self.btn_lib_index)

        self.btn_lib_scenes = QPushButton("По сценам / квестам")
        self.btn_lib_scenes.setCheckable(True)
        self.btn_lib_scenes.setChecked(True)
        self.btn_lib_scenes.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_lib_scenes.clicked.connect(lambda: self._set_lib_mode("scenes"))
        top.addWidget(self.btn_lib_scenes)

        self.btn_lib_speakers = QPushButton("По героям")
        self.btn_lib_speakers.setCheckable(True)
        self.btn_lib_speakers.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_lib_speakers.clicked.connect(lambda: self._set_lib_mode("speakers"))
        top.addWidget(self.btn_lib_speakers)

        self.edit_lib_search = QLineEdit()
        self.edit_lib_search.setPlaceholderText("Поиск по сцене, герою или тексту реплики...")
        self.edit_lib_search.textChanged.connect(self._on_lib_search_changed)
        top.addWidget(self.edit_lib_search, 1)
        lay.addLayout(top)

        self.lbl_lib_status = QLabel("Нажмите «Проиндексировать диалоги игры» для чтения локальных архивов KCD2.")
        self.lbl_lib_status.setStyleSheet("color: #f5d97e; font-size: 12px;")
        lay.addWidget(self.lbl_lib_status)

        self.lib_progress = QProgressBar()
        self.lib_progress.setVisible(False)
        lay.addWidget(self.lib_progress)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(splitter, 1)

        self.lib_group_list = QListWidget()
        self.lib_group_list.currentItemChanged.connect(self._on_lib_group_selected)
        splitter.addWidget(self.lib_group_list)

        right_w = QWidget()
        right_lay = QVBoxLayout(right_w)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(6)

        play_row = QHBoxLayout()
        self.lbl_lib_sel = QLabel("Выберите сцену или героя слева")
        self.lbl_lib_sel.setStyleSheet("color: #a8d8ff; font-weight: bold;")
        play_row.addWidget(self.lbl_lib_sel, 1)

        self.lib_play_row = QHBoxLayout()
        self.lib_play_row.setSpacing(6)
        play_row.addLayout(self.lib_play_row)
        self.lib_play_btns: dict[str, QPushButton] = {}
        self._rebuild_lib_play_buttons()

        self.btn_lib_add_vocab = QPushButton("☆ В словарь")
        self.btn_lib_add_vocab.setToolTip("Добавить выбранную реплику в словарь")
        self.btn_lib_add_vocab.clicked.connect(self._on_lib_add_vocab_clicked)
        play_row.addWidget(self.btn_lib_add_vocab)
        right_lay.addLayout(play_row)

        self.lib_lines_list = QListWidget()
        self.lib_lines_list.setWordWrap(True)
        self.lib_lines_list.currentItemChanged.connect(lambda *_: self._update_lib_vocab_button())
        self.lib_lines_list.itemDoubleClicked.connect(lambda _it: self._on_lib_play_clicked("cs"))
        right_lay.addWidget(self.lib_lines_list, 1)

        splitter.addWidget(right_w)
        splitter.setSizes([360, 760])

        self._lib_mode = "scenes"
        self._lib_worker: _LibraryIndexWorker | None = None
        self._refresh_library_overview()
        return w

    def _rebuild_lib_play_buttons(self) -> None:
        while self.lib_play_row.count():
            it = self.lib_play_row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self.lib_play_btns.clear()

        codes: list[str] = []
        if self.game_dir and Path(self.game_dir).is_dir():
            vp = get_voice_pack_status(Path(self.game_dir))
            codes = [c for c in ("cs", "en", "fr", "de", "ja", "es") if vp.get(c, {}).get("installed")]
        if not codes:
            codes = ["cs", "en"]
        for code in codes:
            pb = QPushButton(f"▶ Озвучить ({code.upper()})")
            pb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            pb.clicked.connect(lambda _=False, lc=code: self._on_lib_play_clicked(lc))
            self.lib_play_btns[code] = pb
            self.lib_play_row.addWidget(pb)

    def _set_lib_mode(self, mode: str) -> None:
        self._lib_mode = "speakers" if mode == "speakers" else "scenes"
        self.btn_lib_scenes.setChecked(self._lib_mode == "scenes")
        self.btn_lib_speakers.setChecked(self._lib_mode == "speakers")
        self._refresh_library_groups()

    def _refresh_library_overview(self) -> None:
        stats = get_library_stats(self._library_db_path())
        if stats.get("indexed"):
            self.lbl_lib_status.setText(
                f"Проиндексировано: {stats['lines']} реплик  •  "
                f"Сцен: {stats['scenes']}  •  Персонажей: {stats['speakers']}"
            )
            self._refresh_library_groups()
        else:
            self.lbl_lib_status.setText(
                "Индекс ещё не создан. Нажмите «Проиндексировать диалоги игры» (займёт ~5–10 сек)."
            )

    def _on_lib_build_index(self) -> None:
        if not self.game_dir or not Path(self.game_dir).is_dir():
            QMessageBox.warning(self, "Нет папки игры", "Укажите папку Kingdom Come: Deliverance II в настройках.")
            return
        if self._lib_worker is not None and self._lib_worker.isRunning():
            return
        self.btn_lib_index.setEnabled(False)
        self.lib_progress.setVisible(True)
        self.lib_progress.setValue(0)
        self._lib_worker = _LibraryIndexWorker(Path(self.game_dir), self._library_db_path())
        self._lib_worker.progress.connect(self._on_lib_index_progress)
        self._lib_worker.finished_ok.connect(self._on_lib_index_done)
        self._lib_worker.failed.connect(self._on_lib_index_failed)
        self._lib_worker.start()

    def _on_lib_index_progress(self, pct: int, msg: str) -> None:
        self.lib_progress.setValue(pct)
        self.lbl_lib_status.setText(msg)

    def _on_lib_index_done(self, stats: dict) -> None:
        self.btn_lib_index.setEnabled(True)
        self.lib_progress.setVisible(False)
        self._rebuild_lib_play_buttons()
        self._refresh_library_overview()

    def _on_lib_index_failed(self, err: str) -> None:
        self.btn_lib_index.setEnabled(True)
        self.lib_progress.setVisible(False)
        self.lbl_lib_status.setText(f"Ошибка индексации: {err}")
        QMessageBox.warning(self, "Ошибка", err)

    def _on_lib_search_changed(self, _txt: str) -> None:
        self._refresh_library_groups()
        cur = self.lib_group_list.currentItem()
        if cur is not None:
            self._on_lib_group_selected(cur, None)

    def _refresh_library_groups(self) -> None:
        db_p = self._library_db_path()
        q = self.edit_lib_search.text().strip() if hasattr(self, "edit_lib_search") else ""
        groups = query_library_groups(db_p, mode=self._lib_mode, search=q)
        loc = self._current_ui_locale() if hasattr(self, "_current_ui_locale") else "ru"
        self.lib_group_list.clear()
        for gname, cnt in groups:
            disp = _humanize_speaker(gname, loc) if self._lib_mode == "speakers" else _humanize_group(gname, loc)
            it = QListWidgetItem(f"{disp} ({cnt})")
            it.setData(Qt.ItemDataRole.UserRole, gname)
            it.setToolTip(gname)
            self.lib_group_list.addItem(it)
        if self.lib_group_list.count() > 0:
            self.lib_group_list.setCurrentRow(0)

    def _on_lib_group_selected(self, cur: QListWidgetItem | None, _prev) -> None:
        self.lib_lines_list.clear()
        if cur is None:
            return
        gname = cur.data(Qt.ItemDataRole.UserRole)
        if not gname:
            return
        loc = self._current_ui_locale() if hasattr(self, "_current_ui_locale") else "ru"
        disp = _humanize_speaker(str(gname), loc) if self._lib_mode == "speakers" else _humanize_group(str(gname), loc)
        self.lbl_lib_sel.setText(disp)
        q = self.edit_lib_search.text().strip() if hasattr(self, "edit_lib_search") else ""
        kw = {"speaker": gname} if self._lib_mode == "speakers" else {"scene": gname}
        rows = query_library_lines(self._library_db_path(), **kw, search=q)
        for row in rows:
            spk_disp = _humanize_speaker(row["speaker"], loc)
            parts = [f"[{spk_disp}]"]
            if row["text_ru"]:
                parts.append(f"RU: {row['text_ru']}")
            if row["text_cs"]:
                parts.append(f"CS: {row['text_cs']}")
            if row["text_en"]:
                parts.append(f"EN: {row['text_en']}")
            it = QListWidgetItem("\n".join(parts))
            it.setData(Qt.ItemDataRole.UserRole, row)
            self.lib_lines_list.addItem(it)

    def _on_lib_play_clicked(self, short_code: str) -> None:
        cur = self.lib_lines_list.currentItem()
        if cur is None and self.lib_lines_list.count() > 0:
            cur = self.lib_lines_list.item(0)
            self.lib_lines_list.setCurrentItem(cur)
        if cur is None:
            return
        row = cur.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return
        lang_map = {"cs": "czech", "en": "english", "fr": "french", "de": "german", "ja": "japanese", "es": "spanish"}
        chosen_code = short_code
        if self.game_dir:
            vp = get_voice_pack_status(self.game_dir)
            if not vp.get(chosen_code, {}).get("installed"):
                fallback = next((k for k, v in vp.items() if v.get("installed") and k in lang_map), None)
                if fallback:
                    chosen_code = fallback
        voice_lang = lang_map.get(chosen_code, "english")

        rec_path = Path(self.db.db_path).parent / "library_playback.jsonl"
        rec_obj = {
            "event_uid": row["text_key"],
            "sequence_in_log": 1,
            "sequence_in_profile": 1,
            "text_key": row["text_key"],
            "voice_path": row["rel_ogg"],
            "voice_candidates": {},
        }
        rec_path.write_text(json.dumps(rec_obj, ensure_ascii=False) + "\n", encoding="utf-8")

        if self.game_dir and self.audio.game_dir != self.game_dir:
            self.audio.restart_with_game_dir(self.game_dir)
        else:
            self.audio.start()
        self.lbl_pos.setText(self._tr("loading_voice"))
        self.btn_pause.setText(self._tr("btn_pause"))
        self.audio.submit(
            [
                {
                    "command": "load",
                    "sequence": 1,
                    "language": voice_lang,
                    "records": str(rec_path),
                    "event_uid": row["text_key"],
                    "context_key": f"lib:{row['id']}:{time.time_ns()}",
                },
                {"command": "play"},
            ],
            tag="play_lib",
        )
        self.audio.last_status["state"] = "playing"

    @staticmethod
    def _lib_row_source(row: dict) -> tuple[str, str]:
        if row.get("text_cs"):
            return "cs", str(row["text_cs"]).strip()
        if row.get("text_en"):
            return "en", str(row["text_en"]).strip()
        return "ru", str(row.get("text_ru") or "").strip()

    def _is_lib_row_in_vocab(self, row: dict) -> bool:
        source_lang, _ = self._lib_row_source(row)
        tk = str(row.get("text_key") or "")
        ev_uid = f"lib:{tk or row.get('id') or ''}"
        vkeys = getattr(self, "_vocab_keys", set())
        tkeys = getattr(self, "_vocab_text_keys", set())
        return (ev_uid, source_lang) in vkeys or (bool(tk) and (tk, source_lang) in tkeys)

    def _update_lib_vocab_button(self) -> None:
        if not hasattr(self, "btn_lib_add_vocab"):
            return
        cur = self.lib_lines_list.currentItem() if hasattr(self, "lib_lines_list") else None
        row = cur.data(Qt.ItemDataRole.UserRole) if cur is not None else None
        if isinstance(row, dict) and self._is_lib_row_in_vocab(row):
            self.btn_lib_add_vocab.setText("★ В словаре")
            self.btn_lib_add_vocab.setStyleSheet("color: #f0c040; border: 1px solid #c89b3c; font-weight: bold;")
        else:
            self.btn_lib_add_vocab.setText("☆ В словарь")
            self.btn_lib_add_vocab.setStyleSheet("")

    def _on_lib_add_vocab_clicked(self) -> None:
        cur = self.lib_lines_list.currentItem()
        if cur is None:
            QMessageBox.information(self, "В словарь", "Сначала выберите реплику в списке.")
            return
        row = cur.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return
        source_lang, sel = self._lib_row_source(row)
        if not sel:
            return
        if self._is_lib_row_in_vocab(row):
            QMessageBox.information(self, "В словарь", "Эта фраза уже добавлена в словарь.")
            return
        default_tr = str(row.get("text_ru") or "").strip() if source_lang != "ru" else ""
        loc = str(getattr(self, "_ui_locale", "ru") or "ru")
        scene = str(row.get("scene") or "")
        default_cat = _humanize_scene(scene, loc) if scene else ""
        res = self._prompt_vocab_save(sel, default_translation=default_tr, default_category=default_cat)
        if res is None:
            return
        user_tr, chosen_cat = res
        translations: dict[str, str] = {}
        for code, field in (("ru", "text_ru"), ("cs", "text_cs"), ("en", "text_en")):
            val = str(row.get(field) or "").strip()
            if val:
                translations[code] = val
        spk = _humanize_speaker(str(row.get("speaker") or ""), loc)
        self.db.save_vocabulary_card(
            event_uid=f"lib:{row.get('text_key') or row.get('id') or ''}",
            sequence_in_profile=0,
            text_key=str(row.get("text_key") or ""),
            selected_text=sel,
            source_lang=source_lang,
            user_translation=user_tr,
            note=f"[{spk}] {scene}".strip(),
            translations=translations,
            voice_path=str(row.get("rel_ogg") or ""),
            category=chosen_cat,
        )
        self._refresh_vocab()
        self._update_lib_vocab_button()
        if hasattr(self, "lbl_lib_status"):
            self.lbl_lib_status.setText(f"Добавлено в словарь ({chosen_cat or 'Общий'}): {sel[:40]}")
