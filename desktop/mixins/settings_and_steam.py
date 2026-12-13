"""Profiles, voices, dependencies, Steam integration, typography, locale, and overlay controls mixin."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from install_diagnostics import scaleform_installed
from journal_store import (
    VOICE_DEPOT_IDS,
    clear_app_audio_cache,
    copy_text_to_windows_clipboard,
    detect_ready_steam_depots,
    get_active_game_voice_lang,
    get_depot_download_progress,
    import_steam_content_depots,
    remove_voice_pack,
)
from profile_db import (
    get_default_data_dir,
    load_capture_settings,
    locate_kcd2_game_dir,
    save_capture_settings,
)
from steam_launch import (
    configure_steam_launch,
    find_steam_path,
    get_wrapper_path,
    is_steam_launch_configured,
    is_steam_running,
    list_steam_profiles,
    unconfigure_steam_launch,
)


def _copy_to_clipboard(text: str) -> bool:
    app = QApplication.instance()
    if app is not None:
        cb = app.clipboard()
        if cb is not None:
            cb.setText(text)
            return True
    return copy_text_to_windows_clipboard(text)


def _open_url_or_path(target: str) -> None:
    if os.name == "nt":
        os.startfile(target)  # type: ignore[attr-defined]
        return
    if target.startswith("steam://"):
        sp = find_steam_path()
        if sp is not None and "com.valvesoftware.Steam" in str(sp) and shutil.which("flatpak"):
            subprocess.Popen(
                ["flatpak", "run", "com.valvesoftware.Steam", target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return
    url = QUrl.fromLocalFile(target) if Path(target).exists() else QUrl(target)
    if not QDesktopServices.openUrl(url):
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen(
                [opener, target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        else:
            raise OSError(f"Cannot open {target}")

try:
    from constants import ROOT, TEXT_LANGS
    from i18n import resolve_ui_locale, tr as ui_tr
    from widgets import KcdModalDialog
    from process_ipc import _effective_ui_mode as _effective_ui_mode_fn
except ImportError:
    from desktop.constants import ROOT, TEXT_LANGS
    from desktop.i18n import resolve_ui_locale, tr as ui_tr
    from desktop.widgets import KcdModalDialog
    from desktop.process_ipc import _effective_ui_mode as _effective_ui_mode_fn


class SettingsAndSteamMixin:
    def _refresh_profiles(self) -> None:
        self.prof_list.clear()
        active_id = self.db.get_active_context()["profile_id"]
        for p in self.db.list_profiles():
            mark = "★ " if p["profile_id"] == active_id else ""
            it = QListWidgetItem(
                self._tr("prof_row", mark=mark, name=p["name"], events=p["event_count"], cards=p["vocab_count"])
            )
            it.setData(Qt.ItemDataRole.UserRole, p["profile_id"])
            self.prof_list.addItem(it)

    def _refresh_voices(self) -> None:
        while self.voice_cards_lay.count():
            item = self.voice_cards_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self.game_dir:
            lbl = QLabel(self._tr("game_dir_missing"))
            lbl.setStyleSheet("color: #d8c8a8; padding: 12px;")
            self.voice_cards_lay.addWidget(lbl)
            self.voice_cards_lay.addStretch(1)
            return

        loc_dir = self.game_dir / "Localization"
        statuses = self._get_cached_voice_pack_status(force=True)
        active_voice = get_active_game_voice_lang(self.game_dir)
        ready_depots = {r["lang"]: r for r in detect_ready_steam_depots(game_dir=self.game_dir)}
        progress_depots = {p["lang"]: p for p in get_depot_download_progress(game_dir=self.game_dir)}
        watching = getattr(self, "_watching_voice_depots", set())
        importing_code = getattr(self, "_importing_voice_code", None)
        for rc in list(watching):
            if rc in ready_depots or (statuses.get(rc) or {}).get("installed"):
                watching.discard(rc)
        if watching or progress_depots:
            self._start_depot_watch_timer()
        else:
            self._stop_depot_watch_timer()

        for code, label_full, xml_lang in TEXT_LANGS:
            display_name = label_full.split(" ", 1)[1] if " " in label_full else label_full
            text_pak = (loc_dir / f"{xml_lang}_xml.pak").is_file()
            text_mark = self._tr("vp_text_ok") if text_pak else self._tr("vp_text_missing")

            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #16120c; border: 1px solid #3d3120; border-radius: 5px; }"
            )
            card_lay = QHBoxLayout(card)
            card_lay.setContentsMargins(12, 8, 12, 8)
            card_lay.setSpacing(10)

            left_col = QVBoxLayout()
            left_col.setSpacing(2)
            lbl_title = QLabel(f"[{code.upper()}] {display_name} · {text_mark}")
            lbl_title.setStyleSheet("color: #f6ebd4; font-weight: 600; border: none; background: transparent;")
            left_col.addWidget(lbl_title)

            info = statuses.get(code)
            if info is None:
                lbl_sub = QLabel(self._tr("vp_voice_none"))
                lbl_sub.setStyleSheet("color: #9e9178; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)
            elif info.get("installed"):
                lbl_sub = QLabel(self._tr("vp_voice_installed", paks=info["pak_count"], gib=info["total_gib"]))
                lbl_sub.setStyleSheet("color: #82d173; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)

                if code == active_voice:
                    btn_prot = QPushButton(self._tr("vp_btn_primary"))
                    btn_prot.setEnabled(False)
                    btn_prot.setMinimumWidth(190)
                    btn_prot.setStyleSheet(
                        "QPushButton { background-color: #2b2112; color: #d8c08a; border: 1px solid #6b5530; }"
                    )
                    card_lay.addWidget(btn_prot)
                else:
                    btn_inst = QPushButton(self._tr("vp_btn_installed"))
                    btn_inst.setEnabled(False)
                    btn_inst.setMinimumWidth(145)
                    btn_inst.setStyleSheet(
                        "QPushButton { background-color: #1d321c; color: #a8e49c; border: 1px solid #3f6d3b; }"
                    )
                    btn_del = QPushButton("✕")
                    btn_del.setFixedWidth(38)
                    btn_del.setToolTip(f"[{code.upper()}]")
                    btn_del.setStyleSheet(
                        "QPushButton { background-color: #3a1a1a; color: #f2b4b4; border: 1px solid #7a3838; }"
                        "QPushButton:hover { background-color: #552323; border-color: #d97373; }"
                    )
                    btn_del.clicked.connect(lambda _=False, c=code: self._ui_remove_voice_code(c))
                    card_lay.addWidget(btn_inst)
                    card_lay.addWidget(btn_del)
            elif code in ready_depots:
                rd = ready_depots[code]
                lbl_sub = QLabel(
                    f"Скачано в Steam ({rd['pak_count']} PAK, {rd['total_gib']} GiB) — готово к установке! Нажмите кнопку справа."
                )
                lbl_sub.setStyleSheet("color: #9ef0c8; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)

                is_busy = importing_code == code
                btn_imp = QPushButton("⏳ Установка озвучки..." if is_busy else "✓ Установить озвучку")
                btn_imp.setEnabled(not is_busy and importing_code is None)
                btn_imp.setMinimumWidth(190)
                btn_imp.setStyleSheet(
                    "QPushButton { background-color: #214a29; color: #dfffe6; border: 2px solid #59c973; font-weight: bold; }"
                    "QPushButton:hover { background-color: #2b6136; }"
                    "QPushButton:disabled { background-color: #1c2c1f; color: #8cb594; border-color: #3a5c40; }"
                )
                btn_imp.clicked.connect(lambda _=False, c=code: self._ui_import_ready_depot(c))
                card_lay.addWidget(btn_imp)
            else:
                prog = progress_depots.get(code)
                is_watched = code in watching
                if prog is not None:
                    lbl_sub = QLabel(
                        f"Загрузка в Steam: {prog['gib']:.2f} / ~{prog['expected_gib']:.1f} GiB ({prog['pct']:.1f}%)"
                    )
                    lbl_sub.setStyleSheet("color: #f5d47a; font-size: 13px; border: none; background: transparent;")
                    left_col.addWidget(lbl_sub)
                    pbar = QProgressBar()
                    pbar.setRange(0, 100)
                    pbar.setValue(int(prog["pct"]))
                    pbar.setFixedHeight(10)
                    pbar.setTextVisible(False)
                    pbar.setStyleSheet(
                        "QProgressBar { background-color: #110e0a; border: 1px solid #4a3d28; border-radius: 4px; }"
                        "QProgressBar::chunk { background-color: #c89b3c; border-radius: 3px; }"
                    )
                    left_col.addWidget(pbar)
                elif is_watched:
                    lbl_sub = QLabel("Ожидание загрузки в Steam... Вставьте команду в консоль Steam")
                    lbl_sub.setStyleSheet("color: #e6c67c; font-size: 13px; border: none; background: transparent;")
                    left_col.addWidget(lbl_sub)
                    pbar = QProgressBar()
                    pbar.setRange(0, 0)
                    pbar.setFixedHeight(8)
                    pbar.setTextVisible(False)
                    pbar.setStyleSheet(
                        "QProgressBar { background-color: #110e0a; border: 1px solid #4a3d28; border-radius: 4px; }"
                        "QProgressBar::chunk { background-color: #b58932; border-radius: 3px; }"
                    )
                    left_col.addWidget(pbar)
                else:
                    lbl_sub = QLabel(self._tr("vp_voice_missing"))
                    lbl_sub.setStyleSheet("color: #b5a78c; font-size: 13px; border: none; background: transparent;")
                    left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)

                btn_dl = QPushButton(self._tr("vp_btn_download"))
                btn_dl.setMinimumWidth(190)
                if code == active_voice:
                    btn_dl.setStyleSheet(
                        "QPushButton { background-color: #6b4c14; color: #fff4cc; border: 2px solid #f5c84c; font-weight: bold; }"
                        "QPushButton:hover { background-color: #8a641c; }"
                    )
                    self._missing_active_dl_btn = btn_dl
                    self._start_missing_voice_pulse()
                btn_dl.clicked.connect(lambda _=False, c=code: self._ui_install_voice_code(c))
                card_lay.addWidget(btn_dl)

            self.voice_cards_lay.addWidget(card)

        self.voice_cards_lay.addStretch(1)

    def _start_missing_voice_pulse(self) -> None:
        if getattr(self, "_missing_voice_timer", None) is None:
            from PySide6.QtCore import QTimer as _QTimer
            self._missing_voice_timer = _QTimer(self)
            self._missing_voice_timer.setInterval(550)
            self._missing_voice_pulse_on = False
            self._missing_voice_timer.timeout.connect(self._tick_missing_voice_pulse)
        if not self._missing_voice_timer.isActive():
            self._missing_voice_timer.start()

    def _tick_missing_voice_pulse(self) -> None:
        btn = getattr(self, "_missing_active_dl_btn", None)
        if btn is None:
            if getattr(self, "_missing_voice_timer", None) is not None:
                self._missing_voice_timer.stop()
            return
        try:
            self._missing_voice_pulse_on = not getattr(self, "_missing_voice_pulse_on", False)
            if self._missing_voice_pulse_on:
                btn.setStyleSheet(
                    "QPushButton { background-color: #9b6c18; color: #ffffff; border: 2px solid #ffe680; font-weight: bold; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #4f3810; color: #ffe699; border: 2px solid #c99732; font-weight: bold; }"
                )
        except RuntimeError:
            self._missing_active_dl_btn = None
            if getattr(self, "_missing_voice_timer", None) is not None:
                self._missing_voice_timer.stop()

    def _refresh_dependency_ui(self) -> None:
        if not hasattr(self, "lbl_dep_diag"):
            return
        try:
            from install_diagnostics import check_dependencies

            bundle_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
            dep = check_dependencies(self.game_dir, bundle_dir=bundle_dir)
            g = dep["game"]
            lines: list[str] = []
            if not g["valid"]:
                errs = ", ".join(g.get("errors") or [])
                lines.append(f"<b style='color:#ff8a8a;'>KCD2: папка игры не подтверждена</b> ({errs})")
            else:
                bid = f" (Steam build {g['buildid']})" if g.get("buildid") else ""
                lines.append(f"<b style='color:#9be38a;'>KCD2 подтверждена</b>{bid}")

            def _badge(status: str, ok_vals: tuple[str, ...]) -> str:
                col = "#9be38a" if status in ok_vals else "#ffcf6e"
                return f"<span style='color:{col};'>{status}</span>"

            di = dep["dinput8_dll"]
            sf = dep["sound_framework_asi"]
            si = dep["sound_framework_ini"]
            fl = dep["sfw_flush_asi"]
            jb = dep["journal_bridge_asi"]
            lines.append(
                f"• Ultimate ASI Loader (dinput8.dll, MIT): {_badge(di['status'], ('present_known', 'present_third_party'))}"
                + (f" — <a style='color:#ffe699;' href='{di['url']}'>Скачать с GitHub</a>" if di["status"] == "missing" else "")
            )
            lines.append(
                f"• KCD2 Sound Framework (MIT): {_badge(sf['status'], ('present_known', 'present_other_version'))}"
                + (f" — <a style='color:#ffe699;' href='{sf['url']}'>Скачать с GitHub</a>" if sf["status"] == "missing" else "")
            )
            lines.append(f"• SoundFramework.ini (SpeakLog): {_badge(si['status'], ('speaklog_enabled',))}")
            lines.append(
                f"• Наши компоненты: lj_sfw_flush.asi={_badge(fl['status'], ('up_to_date', 'installed'))}, "
                f"KCD2_JournalBridge.asi={_badge(jb['status'], ('up_to_date', 'installed'))}"
            )
            self.lbl_dep_diag.setText("<br>".join(lines))
            need_download = bool(g["valid"]) and (di["status"] == "missing" or sf["status"] == "missing")
            need_deploy = bool(g["valid"]) and (
                fl["status"] not in ("up_to_date", "installed")
                or jb["status"] not in ("up_to_date", "installed")
            )
            sf_present = str(deps.get("sound_framework", {}).get("status") or "").startswith("present")
            need_speaklog = bool(g["valid"]) and (
                si["status"] == "speaklog_disabled"
                or (si["status"] == "missing" and sf_present)
            )

            if hasattr(self, "btn_dep_download"):
                self.btn_dep_download.setVisible(need_download)
                self.btn_dep_download.setEnabled(need_download)
            if hasattr(self, "btn_dep_speaklog"):
                self.btn_dep_speaklog.setEnabled(need_speaklog)
            if hasattr(self, "btn_dep_deploy"):
                self.btn_dep_deploy.setEnabled(bool(g["valid"]))

            self._sync_dep_blink(
                need_download=need_download,
                need_deploy=need_deploy,
                need_speaklog=need_speaklog,
            )
        except Exception as exc:
            self.lbl_dep_diag.setText(f"Ошибка диагностики зависимостей: {exc}")

    def _sync_dep_blink(self, *, need_download: bool, need_deploy: bool, need_speaklog: bool) -> None:
        targets: list[QPushButton] = []
        if need_download and hasattr(self, "btn_dep_download"):
            targets.append(self.btn_dep_download)
        elif hasattr(self, "btn_dep_download"):
            self.btn_dep_download.setStyleSheet("")
        if need_deploy and hasattr(self, "btn_dep_deploy"):
            targets.append(self.btn_dep_deploy)
        elif hasattr(self, "btn_dep_deploy"):
            self.btn_dep_deploy.setStyleSheet("")
        if need_speaklog and hasattr(self, "btn_dep_speaklog"):
            targets.append(self.btn_dep_speaklog)
        elif hasattr(self, "btn_dep_speaklog"):
            self.btn_dep_speaklog.setStyleSheet("")

        self._dep_blink_targets = targets
        if not targets:
            if getattr(self, "_dep_blink_timer", None) is not None:
                self._dep_blink_timer.stop()
            return
        if getattr(self, "_dep_blink_timer", None) is None:
            self._dep_blink_on = True
            self._dep_blink_timer = QTimer(self)
            self._dep_blink_timer.setInterval(650)
            self._dep_blink_timer.timeout.connect(self._on_dep_blink_tick)
        self._apply_dep_blink_style()
        if not self._dep_blink_timer.isActive():
            self._dep_blink_timer.start()

    def _apply_dep_blink_style(self) -> None:
        style = (
            "QPushButton { background-color: #8a2020; color: #ffffff; border: 2px solid #ff6b6b; font-weight: bold; }"
            if getattr(self, "_dep_blink_on", True)
            else "QPushButton { background-color: #4a1515; color: #ffd4d4; border: 2px solid #a83838; font-weight: bold; }"
        )
        for btn in getattr(self, "_dep_blink_targets", ()):
            try:
                btn.setStyleSheet(style)
            except RuntimeError:
                pass

    def _on_dep_blink_tick(self) -> None:
        if not getattr(self, "_dep_blink_targets", None):
            if getattr(self, "_dep_blink_timer", None) is not None:
                self._dep_blink_timer.stop()
            return
        self._dep_blink_on = not getattr(self, "_dep_blink_on", True)
        self._apply_dep_blink_style()

    def _ui_download_third_party_deps(self) -> None:
        if not self.game_dir:
            return
        if hasattr(self, "overlay") and self.overlay.is_game_running():
            QMessageBox.warning(self, "Игра запущена", "Закройте KCD2 перед установкой ASI-компонентов.")
            return
        import hashlib
        import io
        import urllib.request
        import zipfile
        try:
            from installer_gui import _PINNED_DEPS, _InstallWorker
        except ImportError:
            from desktop.installer_gui import _PINNED_DEPS, _InstallWorker

        installed: list[str] = []
        try:
            for dep_key, spec in _PINNED_DEPS.items():
                dest = self.game_dir.joinpath(*spec["dest_rel"])
                if dest.is_file():
                    continue
                source_tag = "pinned"
                raw: bytes | None = None
                try:
                    req = urllib.request.Request(
                        spec["url"],
                        headers={"User-Agent": "KCD2-Language-Journal"},
                    )
                    with urllib.request.urlopen(req, timeout=45) as resp:
                        raw = resp.read()
                except Exception:
                    source_tag, latest_url = _InstallWorker._fetch_latest_github_asset(
                        spec["api_url"], spec["asset_pattern"]
                    )
                    req2 = urllib.request.Request(
                        latest_url,
                        headers={"User-Agent": "KCD2-Language-Journal"},
                    )
                    with urllib.request.urlopen(req2, timeout=45) as resp2:
                        raw = resp2.read()
                assert raw is not None
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    target = next(
                        (n for n in zf.namelist() if Path(n).name.lower() == spec["zip_member"].lower()),
                        None,
                    )
                    if not target:
                        raise RuntimeError(f"В архиве {dep_key} не найден файл {spec['zip_member']}")
                    member_bytes = zf.read(target)
                digest = hashlib.sha256(member_bytes).hexdigest().lower()
                if digest != spec["sha256"].lower():
                    ans = QMessageBox.question(
                        self,
                        "Новая версия компонента на GitHub",
                        f"Для {spec['label']} ({dep_key}) получен релиз ({source_tag}) с новым SHA-256:\n"
                        f"{digest}\n\nУстановить этот файл?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.Yes,
                    )
                    if ans != QMessageBox.StandardButton.Yes:
                        continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(member_bytes)
                installed.append(dep_key)
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка скачивания", str(exc))
            self._refresh_dependency_ui()
            return

        self._refresh_dependency_ui()
        if installed:
            QMessageBox.information(
                self,
                "Готово",
                f"Установлены ASI-зависимости: {', '.join(installed)}.",
            )

    def _ui_deploy_game_components(self) -> None:
        if not self.game_dir:
            return
        if hasattr(self, "overlay") and self.overlay.is_game_running():
            QMessageBox.warning(self, "Игра запущена", "Закройте KCD2 перед установкой компонентов в папку игры.")
            return
        from install_diagnostics import deploy_own_game_components

        bundle_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
        res = deploy_own_game_components(
            self.game_dir, bundle_dir, install_scaleform=False,
            manifest_path=bundle_dir / "install_manifest.json",
        )
        self._refresh_dependency_ui()
        if res.get("ok"):
            QMessageBox.information(
                self,
                "Компоненты обновлены",
                f"Установлено/обновлено собственных файлов: {len(res.get('installed_files') or [])}\n"
                "Сторонние dinput8.dll и KCD2_SoundFramework.asi не изменялись.",
            )
        else:
            QMessageBox.warning(self, "Ошибка", str(res.get("reason")))

    def _ui_enable_speaklog(self) -> None:
        if not self.game_dir:
            return
        from install_diagnostics import ensure_soundframework_speaklog

        res = ensure_soundframework_speaklog(self.game_dir)
        self._refresh_dependency_ui()
        if res.get("ok"):
            QMessageBox.information(self, "Готово", "SpeakLog=* включён в KCD2_SoundFramework.ini (создана резервная копия .lj_bak).")
        else:
            QMessageBox.warning(self, "Ошибка", str(res.get("reason")))

    def _sync_game_lua(self) -> None:
        try:
            if self.db.db_path.resolve() != (get_default_data_dir() / "journal.db").resolve():
                return
            # Avoid competing with live Supervisor GameSyncScheduler on the same game files
            if self._is_supervisor_running():
                return
            from journal_supervisor import sync_game_lua_state
            sync_game_lua_state(self.db, self.game_dir)
        except Exception:
            pass

    def _refresh_steam_hook_ui(self) -> None:
        if not hasattr(self, "btn_steam_hook"):
            return
        rdir = self._runtime_dir()
        if is_steam_launch_configured(data_dir=rdir):
            if hasattr(self, "_steam_blink_timer"):
                self._steam_blink_timer.stop()
            self.btn_steam_hook.setText(self._tr("steam_ok"))
            self.btn_steam_hook.setToolTip("Запуск KCD2 из Steam автоматически запускает KCD2 Language Journal")
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #1f4d28; color: #b8f2b8; border: 2px solid #5cb85c; padding: 5px 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #296635; border-color: #82e682; }"
            )
        else:
            self.btn_steam_hook.setText(self._tr("steam_no"))
            self.btn_steam_hook.setToolTip("Нажмите, чтобы прописать автозапуск моста в параметры запуска KCD2 в Steam")
            self._apply_steam_blink_style()
            if hasattr(self, "_steam_blink_timer") and not self._steam_blink_timer.isActive():
                self._steam_blink_timer.start()

    def _apply_steam_blink_style(self) -> None:
        if self._steam_blink_on:
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #8a2020; color: #ffffff; border: 2px solid #ff6b6b; padding: 5px 10px; font-weight: bold; }"
            )
        else:
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #4a1515; color: #ffd4d4; border: 2px solid #a83838; padding: 5px 10px; font-weight: bold; }"
            )

    def _on_steam_blink_tick(self) -> None:
        if is_steam_launch_configured(data_dir=self._runtime_dir()):
            self._refresh_steam_hook_ui()
            return
        self._steam_blink_on = not self._steam_blink_on
        self._apply_steam_blink_style()

    def _prompt_steam_hook_on_startup(self) -> None:
        if self.game_dir is None or is_steam_launch_configured(data_dir=self._runtime_dir()):
            self._refresh_steam_hook_ui()
            return
        self._on_steam_hook_clicked(from_startup=True)

    def _on_steam_hook_clicked(self, _checked: bool = False, from_startup: bool = False) -> None:
        if hasattr(self, "overlay") and self.overlay.is_game_running():
            if not from_startup:
                KcdModalDialog(
                    self,
                    "Ограничение во время игры",
                    "KCD2 сейчас запущена.\n\n"
                    "Закройте игру перед изменением параметров запуска Steam, чтобы не прервать игровой сеанс.",
                    [("ok", "Понятно", True)],
                ).exec()
            return
        rdir = self._runtime_dir()
        if is_steam_launch_configured(data_dir=rdir):
            wrapper = get_wrapper_path(rdir)
            dlg = KcdModalDialog(
                self,
                "Интеграция со Steam",
                f"Автозапуск KCD2 Language Journal уже прописан в Steam (AppID 1771300).\n\n"
                f"Параметры запуска:\n\"{wrapper}\" %command%",
                [("keep", "Оставить", True), ("remove", "Убрать из Steam", False)],
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen_id == "remove":
                do_restart = False
                if is_steam_running():
                    rdlg = KcdModalDialog(
                        self,
                        "Перезапуск Steam",
                        "Steam сейчас запущен. Для применения изменений требуется закрыть и заново открыть Steam.\n\n"
                        "Выполнить мягкий перезапуск Steam сейчас?",
                        [("restart", "Перезапустить Steam", True), ("no_restart", "Изменить без перезапуска", False)],
                    )
                    if rdlg.exec() != QDialog.DialogCode.Accepted:
                        return
                    do_restart = rdlg.chosen_id == "restart"
                unconfigure_steam_launch(data_dir=rdir, restart_steam=do_restart, allow_force_kill=False)
                self._refresh_steam_hook_ui()
            return

        wrapper = get_wrapper_path(rdir)
        steam_running = is_steam_running()
        steam_note = (
            "\n\nВнимание: Steam сейчас запущен — можно выполнить мягкий перезапуск Steam (без принудительного завершения), "
            "либо применить после ручного перезапуска Steam."
            if steam_running
            else ""
        )
        prefix = (
            "Автозапуск помощника KCD2 Language Journal ещё не прописан в Steam.\n\n"
            if from_startup
            else ""
        )
        dlg = KcdModalDialog(
            self,
            "Прописать запуск в Steam",
            f"{prefix}В параметры запуска Kingdom Come: Deliverance 2 (Steam AppID 1771300) "
            f"будет прописана ссылка запуска:\n\n\"{wrapper}\" %command%\n\n"
            f"После этого вы сможете запускать игру обычной кнопкой «Играть» в Steam.{steam_note}\n\n"
            "Прописать сейчас?",
            [("yes", "Прописать", True), ("no", "Позже", False)],
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen_id == "yes":
            profiles = list_steam_profiles(data_dir=rdir)
            selected_ids: list[str] | None = None
            if len(profiles) > 1:
                labels = [f"{p['persona_name']} (ID {p['account_id']})" for p in profiles]
                chosen, ok_sel = QInputDialog.getItem(
                    self,
                    "Выбор профиля Steam",
                    "Обнаружено несколько профилей Steam. Выберите профиль для интеграции:",
                    labels,
                    0,
                    False,
                )
                if not ok_sel or chosen not in labels:
                    return
                selected_ids = [profiles[labels.index(chosen)]["account_id"]]
            do_restart = False
            if steam_running:
                rdlg = KcdModalDialog(
                    self,
                    "Перезапуск Steam",
                    "Steam сейчас запущен. Мягко перезапустить Steam после записи localconfig.vdf?",
                    [("restart", "Да, перезапустить Steam", True), ("no_restart", "Нет, только записать файл", False)],
                )
                if rdlg.exec() != QDialog.DialogCode.Accepted:
                    return
                do_restart = rdlg.chosen_id == "restart"

            res = configure_steam_launch(
                ROOT,
                data_dir=rdir,
                restart_steam=do_restart,
                allow_force_kill=False,
                profile_ids=selected_ids,
            )
            self._refresh_steam_hook_ui()
            if not res.get("ok"):
                reason = res.get("reason")
                if reason == "third_party_command_conflict":
                    confs = res.get("conflicts") or []
                    msg = confs[0].get("manual_instruction") if confs else "Конфликт стороннего %command%."
                    KcdModalDialog(
                        self,
                        "Обнаружен сторонний лаунчер Steam",
                        f"Автоматическое объединение отменено, чтобы не повредить ваши параметры запуска.\n\n{msg}",
                        [("ok", "Понятно", True)],
                    ).exec()
                else:
                    KcdModalDialog(
                        self,
                        "Ошибка настройки Steam",
                        f"Не удалось настроить Steam: {reason}",
                        [("ok", "Понятно", True)],
                    ).exec()
            else:
                KcdModalDialog(
                    self,
                    "Готово",
                    "Параметры запуска в Steam обновлены! Теперь можно запускать KCD2 прямо из Steam.",
                    [("ok", "Отлично", True)],
                ).exec()

    def _ui_select_profile(self) -> None:
        it = self.prof_list.currentItem()
        if not it:
            return
        self.db.select_profile(it.data(Qt.ItemDataRole.UserRole))
        self._sync_game_lua()
        self.refresh_all()

    def _ui_new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый профиль", "Название профиля:")
        if ok and name.strip():
            self.db.create_profile(name.strip(), select=True)
            self._sync_game_lua()
            self.refresh_all()

    def _ui_new_playthrough(self) -> None:
        name, ok = QInputDialog.getText(self, "Новое прохождение", "Название кампании/прохождения:")
        if ok and name.strip():
            pid = self.db.get_active_context()["profile_id"]
            self.db.create_playthrough(pid, name.strip(), select=True)
            self._sync_game_lua()
            self.refresh_all()

    def _ui_clear_dialogs(self) -> None:
        it = self.prof_list.currentItem()
        ctx = self.db.get_active_context()
        pid = it.data(Qt.ItemDataRole.UserRole) if it else ctx["profile_id"]
        profs = {p["profile_id"]: p for p in self.db.list_profiles()}
        prof = profs.get(pid)
        pname = prof["name"] if prof else ctx["profile_name"]
        cnt = int(prof.get("event_count", 0)) if prof else len(self.db.get_events(pid))
        ans = QMessageBox.question(
            self,
            "Очистить диалоги профиля",
            f"Удалить {cnt} реплик из «{pname}»?\nСловарь сохранится, перед очисткой будет создан бэкап .kcdlj.",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.db.clear_profile_dialogs(pid, confirm=True)
            self._sync_game_lua()
            self.refresh_all()

    def _ui_delete_profile(self) -> None:
        it = self.prof_list.currentItem()
        ctx = self.db.get_active_context()
        pid = it.data(Qt.ItemDataRole.UserRole) if it else ctx["profile_id"]
        profs = {p["profile_id"]: p for p in self.db.list_profiles()}
        if pid not in profs:
            return
        if pid == "default":
            QMessageBox.warning(self, "Удаление невозможно", "Нельзя удалить базовый профиль «Default».")
            return
        if len(profs) <= 1:
            QMessageBox.warning(self, "Удаление невозможно", "Нельзя удалить последний активный профиль.")
            return
        pname = profs[pid]["name"]
        ans = QMessageBox.question(
            self,
            "Удалить профиль",
            f"Удалить профиль «{pname}» со всеми его репликами и словарём?\nПеред удалением будет создан бэкап .kcdlj.",
        )
        if ans == QMessageBox.StandardButton.Yes:
            res = self.db.delete_profile(pid, confirm=True)
            if not res.get("ok"):
                QMessageBox.warning(self, "Ошибка удаления", str(res.get("reason")))
                return
            self._sync_game_lua()
            self.refresh_all()

    def _ui_export_kcdlj(self) -> None:
        ctx = self.db.get_active_context()
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт профиля .kcdlj", f"{ctx['profile_name']}.kcdlj", "KCD2 Journal (*.kcdlj)")
        if path:
            self.db.export_profile_kcdlj(ctx["profile_id"], Path(path))
            QMessageBox.information(self, "Экспорт завершён", f"Профиль сохранён в {path}")

    def _ui_import_kcdlj(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт профиля .kcdlj", "", "KCD2 Journal (*.kcdlj)")
        if path:
            res = self.db.import_profile_kcdlj(Path(path), mode="new", game_dir=self.game_dir)
            self._sync_game_lua()
            if res.get("ok"):
                self.db.select_profile(res["profile_id"])
                self.refresh_all()
                QMessageBox.information(self, "Импорт завершён", f"Импортировано реплик: {res['imported_events']}, карточек: {res['imported_vocab']}")
            else:
                QMessageBox.warning(self, "Ошибка импорта", str(res.get("reason")))

    def _apply_list_typography(self, *_args, save: bool = True) -> None:
        sz = int(self.list_size_combo.currentData() or 14)
        list_qss = f"font-size: {sz}px; color: #f8eed8;"
        for lst in (self.ev_list, self.conv_lines, self.vocab_list):
            lst.setStyleSheet(list_qss)
        if save:
            save_capture_settings({"list_font_size": sz}, self.db.db_path.parent)

    def _make_field_style_bar(self, field_key: str, target_edit: QTextEdit) -> QWidget:
        cfg = (load_capture_settings(self.db.db_path.parent).get("field_styles") or {}).get(field_key, {})
        host = QWidget()
        bar = QHBoxLayout(host)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(3)

        cb_ff = QComboBox()
        cb_ff.setMaximumWidth(95)
        for ff in ("Segoe UI", "Georgia", "Palatino Linotype", "Verdana", "Consolas"):
            cb_ff.addItem(ff, ff)
        ff_i = cb_ff.findData(cfg.get("font", "Segoe UI"))
        cb_ff.setCurrentIndex(ff_i if ff_i >= 0 else 0)

        cb_sz = QComboBox()
        cb_sz.setMaximumWidth(64)
        for lbl_s, sz in (("H3·14", 14), ("H2·16", 16), ("H1·19", 19), ("XL·22", 22)):
            cb_sz.addItem(lbl_s, sz)
        sz_i = cb_sz.findData(int(cfg.get("size", 16)))
        cb_sz.setCurrentIndex(sz_i if sz_i >= 0 else 1)

        btn_b = QPushButton(self._tr("btn_bold"))
        btn_b.setCheckable(True)
        btn_b.setChecked(bool(cfg.get("bold", False)))
        btn_b.setFixedWidth(26)
        btn_b.setStyleSheet("font-weight: bold; padding: 3px;")

        btn_i = QPushButton(self._tr("btn_italic"))
        btn_i.setCheckable(True)
        btn_i.setChecked(bool(cfg.get("italic", False)))
        btn_i.setFixedWidth(26)
        btn_i.setStyleSheet("font-style: italic; padding: 3px;")

        cb_col = QComboBox()
        cb_col.setMaximumWidth(95)
        for ckey, chex in (
            ("col_cream", "#fff8e6"),
            ("col_yellow", "#ffe66d"),
            ("col_gold", "#f5c84c"),
            ("col_white", "#ffffff"),
            ("col_blue", "#9ad8ff"),
            ("col_mint", "#9ef0c8"),
            ("col_peach", "#ffc299"),
        ):
            cb_col.addItem(self._tr(ckey), chex)
        c_i = cb_col.findData(cfg.get("color", "#fff8e6"))
        cb_col.setCurrentIndex(c_i if c_i >= 0 else 0)

        def _apply(save_it: bool = True) -> None:
            ff_v = str(cb_ff.currentData() or "Segoe UI")
            sz_v = int(cb_sz.currentData() or 16)
            b_v = btn_b.isChecked()
            i_v = btn_i.isChecked()
            col_v = str(cb_col.currentData() or "#fff8e6")
            target_edit.setStyleSheet(
                f"font-family: '{ff_v}'; font-size: {sz_v}px; "
                f"font-weight: {'bold' if b_v else 'normal'}; "
                f"font-style: {'italic' if i_v else 'normal'}; "
                f"color: {col_v}; background-color: #19140e; border: 1px solid #7a6438; padding: 6px;"
            )
            if save_it:
                save_capture_settings(
                    {"field_styles": {field_key: {"font": ff_v, "size": sz_v, "bold": b_v, "italic": i_v, "color": col_v}}},
                    self.db.db_path.parent,
                )

        for w in (cb_ff, cb_sz, cb_col):
            w.currentIndexChanged.connect(lambda _ix: _apply(True))
        for b in (btn_b, btn_i):
            b.toggled.connect(lambda _ch: _apply(True))
        _apply(False)

        for w in (cb_ff, cb_sz, btn_b, btn_i, cb_col):
            bar.addWidget(w)
        self._style_bar_widgets.append({"btn_b": btn_b, "btn_i": btn_i, "cb_col": cb_col})
        return host

    def _audio_pak_cache_dir(self) -> str:
        return str(self.db.db_path.parent / "pak_index_cache")

    def _sync_audio_pak_cache_setting(self) -> None:
        if self.game_dir is None:
            return
        self.audio.submit(
            {
                "command": "set_pak_index_cache",
                "use_disk_cache": self.chk_audio_pak_cache.isChecked(),
                "cache_dir": self._audio_pak_cache_dir(),
            },
            tag="set_pak_index_cache",
        )

    def _trigger_audio_warmup(self) -> None:
        if self.game_dir is None:
            return
        self.audio.submit(
            {
                "command": "warmup",
                "use_disk_cache": self.chk_audio_pak_cache.isChecked(),
                "cache_dir": self._audio_pak_cache_dir(),
            },
            tag="warmup",
        )

    def _current_ui_locale(self) -> str:
        val = str(self.cmb_ui_locale.currentData() or "auto") if hasattr(self, "cmb_ui_locale") else "auto"
        return resolve_ui_locale(val, self.game_dir)

    def _on_ui_locale_changed(self) -> None:
        if not hasattr(self, "cmb_ui_locale"):
            return
        val = str(self.cmb_ui_locale.currentData() or "auto")
        save_capture_settings({"ui_locale": val}, self.db.db_path.parent)
        self._apply_ui_locale()
        self.refresh_all(full=True)

    def _apply_ui_locale(self) -> None:
        loc = self._current_ui_locale()
        self._ui_loc = loc
        self.setWindowTitle(ui_tr(loc, "app_title"))
        tab_keys = ("tab_feed", "tab_conv", "tab_choices", "tab_vocab", "tab_profiles", "tab_settings")
        if hasattr(self, "tabs"):
            for i, k in enumerate(tab_keys):
                if i < self.tabs.count():
                    self.tabs.setTabText(i, ui_tr(loc, k))
        mapping = (
            ("global_search_edit", "setPlaceholderText", "global_search_ph"),
            ("search_edit", "setPlaceholderText", "search_ph"),
            ("chk_search_filter", "setText", "chk_filter"),
            ("btn_feed_back", "setText", "btn_back_feed"),
            ("lbl_ev_meta", "setText", "lbl_select_left"),
            ("btn_browse_game", "setText", "btn_browse_game"),
            ("chk_record_ambient", "setText", "chk_ambient"),
            ("chk_audio_preload", "setText", "chk_preload"),
            ("chk_audio_pak_cache", "setText", "chk_pak_cache"),
            ("lbl_ui_mode_title", "setText", "lbl_ui_mode"),
            ("lbl_ui_locale_title", "setText", "lbl_ui_locale"),
            ("btn_apply_cache", "setText", "btn_apply_cache"),
            ("btn_clear_cache", "setText", "btn_clear_cache"),
            ("btn_rescan_voices", "setText", "btn_rescan"),
            ("btn_stop", "setText", "btn_stop"),
            ("btn_conv_editor", "setText", "btn_editor"),
            ("btn_ch_expand", "setText", "btn_expand_all"),
            ("btn_ch_collapse", "setText", "btn_collapse_all"),
            ("btn_conv_open", "setText", "btn_open_feed"),
            ("btn_hud", "setText", "btn_hud"),
            ("lbl_vp_hdr", "setText", "vp_hdr"),
            ("lbl_cache_limit", "setText", "lbl_cache_limit"),
            ("lbl_conv_hdr", "setText", "conv_lines_hdr"),
            ("lbl_choice_meta", "setText", "choice_empty_meta"),
        )
        for attr, method, key in mapping:
            w = getattr(self, attr, None)
            if w is not None and hasattr(w, method):
                getattr(w, method)(ui_tr(loc, key))
        if hasattr(self, "cmb_ui_locale") and self.cmb_ui_locale.count() > 0:
            self.cmb_ui_locale.setItemText(0, ui_tr(loc, "ui_locale_auto"))
        if hasattr(self, "cmb_ui_mode"):
            for i, ukey in enumerate(("ui_mode_overlay", "ui_mode_scaleform")):
                if i < self.cmb_ui_mode.count():
                    self.cmb_ui_mode.setItemText(i, ui_tr(loc, ukey))
        if hasattr(self, "list_size_combo"):
            for i, lkey in enumerate(("list_h3", "list_h2", "list_h1")):
                if i < self.list_size_combo.count():
                    self.list_size_combo.setItemText(i, ui_tr(loc, lkey))
        if hasattr(self, "btn_pause"):
            self.btn_pause.setText(ui_tr(loc, "btn_pause"))
        if hasattr(self, "btn_repeat"):
            self.btn_repeat.setText(ui_tr(loc, "btn_repeat_on" if self.loop_all else "btn_repeat_off"))
        if hasattr(self, "btn_ab_loop"):
            self.btn_ab_loop.setText(ui_tr(loc, "btn_ab_on" if self.ab_loop else "btn_ab_off"))
        if hasattr(self, "btn_conv_sort"):
            self.btn_conv_sort.setText(ui_tr(loc, "sort_new" if self._conv_newest_first else "sort_old"))
        if hasattr(self, "btn_choices_sort"):
            self.btn_choices_sort.setText(ui_tr(loc, "sort_new" if self._choices_newest_first else "sort_old"))
        if hasattr(self, "search_mode_combo"):
            for i, skey in enumerate(("search_all", "search_spk", "search_dt")):
                if i < self.search_mode_combo.count():
                    self.search_mode_combo.setItemText(i, ui_tr(loc, skey))
        for cmb_name in ("cmb_conv_follow", "cmb_choices_follow"):
            cmb = getattr(self, cmb_name, None)
            if cmb is not None:
                for i, fkey in enumerate(("follow_new", "follow_lock", "follow_keep")):
                    if i < cmb.count():
                        cmb.setItemText(i, ui_tr(loc, fkey))
        col_keys = ("col_cream", "col_yellow", "col_gold", "col_white", "col_blue", "col_mint", "col_peach")
        for sb in getattr(self, "_style_bar_widgets", []):
            sb["btn_b"].setText(ui_tr(loc, "btn_bold"))
            sb["btn_i"].setText(ui_tr(loc, "btn_italic"))
            cb_col = sb["cb_col"]
            for i, ckey in enumerate(col_keys):
                if i < cb_col.count():
                    cb_col.setItemText(i, ui_tr(loc, ckey))
        lane_keys = ("lane_primary", "lane_study1", "lane_study2")
        for idx, lw in enumerate(getattr(self, "lane_widgets", [])):
            if idx < len(lane_keys) and lw.get("lbl_hdr") is not None:
                lw["lbl_hdr"].setText(ui_tr(loc, lane_keys[idx]))
            if lw.get("btn_save") is not None:
                lw["btn_save"].setText(ui_tr(loc, "btn_save_vocab"))
        for side in getattr(self, "conv_sides", []):
            if side.get("save") is not None:
                side["save"].setText(ui_tr(loc, "btn_save_vocab"))
            if side.get("play") is not None and not side["play"].isEnabled():
                side["play"].setText(ui_tr(loc, "no_audio"))
        for idx, cs in enumerate(getattr(self, "choice_sides", [])):
            if idx < len(lane_keys) and cs.get("lbl_hdr") is not None:
                cs["lbl_hdr"].setText(ui_tr(loc, lane_keys[idx]))
            if cs.get("btn_vocab") is not None:
                cs["btn_vocab"].setText(ui_tr(loc, "btn_save_vocab"))
        for idx, hdr in enumerate(getattr(self, "vocab_side_hdrs", [])):
            hdr.setText(ui_tr(loc, "lang_a" if idx == 0 else "lang_b"))
        for pb in getattr(self, "vocab_play_btns", []):
            pb.setText(ui_tr(loc, "btn_listen"))
        for pkey, pb in getattr(self, "prof_btns_map", {}).items():
            pb.setText(ui_tr(loc, pkey))
        self._sync_overlay_buttons()
        self._refresh_supervisor_ui()
        self._refresh_steam_hook_ui()

    def _on_ui_mode_changed(self) -> None:
        if not hasattr(self, "cmb_ui_mode"):
            return
        um = str(self.cmb_ui_mode.currentData() or "desktop_overlay")
        if um == "classic_scaleform" and not scaleform_installed(self.game_dir):
            self._refresh_ui_modes()
            um = "desktop_overlay"
        save_capture_settings({"ui_mode": um}, self.db.db_path.parent)
        try:
            from journal_supervisor import _GAME_SYNC_HASHES, _GAME_SYNC_WRITE_LOCK, sync_game_lua_state, sync_ui_mode_marker
            sync_ui_mode_marker(self.game_dir, um)
            if um == "classic_scaleform" and self.game_dir is not None and not self._is_supervisor_running():
                with _GAME_SYNC_WRITE_LOCK:
                    _GAME_SYNC_HASHES.clear()
                sync_game_lua_state(self.db, self.game_dir)
        except Exception:
            pass
        if hasattr(self, "overlay"):
            if um == "classic_scaleform":
                if self.overlay.mode == "overlay":
                    self.overlay.show_desktop()
                self.overlay.disarm_global_hotkey()
            else:
                self.overlay.install_global_hotkey()

    def _effective_ui_mode(self) -> str:
        return _effective_ui_mode_fn(self.db.db_path.parent, self.game_dir)

    def _refresh_ui_modes(self) -> None:
        combo = self.cmb_ui_mode
        previous = combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(self._tr("ui_mode_overlay"), "desktop_overlay")
            if scaleform_installed(self.game_dir):
                combo.addItem(self._tr("ui_mode_scaleform"), "classic_scaleform")
            combo.setCurrentIndex(combo.findData(self._effective_ui_mode()))
        finally:
            combo.blockSignals(previous)

    def _save_capture_ui(self) -> None:
        save_capture_settings(
            {
                "record_ambient": self.chk_record_ambient.isChecked(),
                "audio_preload_on_start": self.chk_audio_preload.isChecked(),
                "audio_pak_index_cache": self.chk_audio_pak_cache.isChecked(),
            },
            self.db.db_path.parent,
        )
        if not os.environ.get("PYTEST_CURRENT_TEST") and self.game_dir is not None:
            if self.chk_audio_preload.isChecked():
                self._trigger_audio_warmup()
            else:
                self._sync_audio_pak_cache_setting()

    def _ui_browse_game(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку KingdomComeDeliverance2")
        if folder:
            loc = locate_kcd2_game_dir(Path(folder))
            if loc:
                self.game_dir = loc
                save_capture_settings({"game_dir": str(loc)}, self.db.db_path.parent)
                if hasattr(self, "overlay"):
                    self.overlay.game_dir = loc
                self._refresh_ui_modes()
                self._on_ui_mode_changed()
                self.audio.restart_with_game_dir(loc)
                if self._is_supervisor_running():
                    self._on_supervisor_btn_clicked()
                self.refresh_all()
            else:
                QMessageBox.warning(self, "Не найдено", "В выбранной папке отсутствует подкаталог Localization/.")

    def _ui_apply_cache_limit(self) -> None:
        try:
            self.audio.cmd({"command": "set_cache_limit", "max_mib": self.spin_cache.value()})
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка кэша", str(exc))

    def _ui_clear_app_cache(self) -> None:
        res = clear_app_audio_cache()
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            try:
                self.audio.cmd({"command": "clear_cache"})
            except Exception as exc:
                QMessageBox.warning(self, "Ошибка очистки кэша", str(exc))
                return
        QMessageBox.information(self, "Кэш очищен", f"Удалено временных файлов: {res['removed_files']}")

    def _ui_open_logs_dir(self) -> None:
        data_dir = get_default_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        try:
            _open_url_or_path(str(data_dir))
        except OSError as exc:
            QMessageBox.warning(self, "Ошибка", f"Не удалось открыть папку:\n{data_dir}\n\n{exc}")

    def _ui_export_diagnostics(self) -> None:
        from datetime import datetime
        from export_diagnostics import export_diagnostics

        data_dir = get_default_data_dir()
        diag_dir = data_dir / "diagnostics"
        diag_dir.mkdir(parents=True, exist_ok=True)
        out_zip = diag_dir / f"kcdlj_diagnostics_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        install_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
        try:
            export_diagnostics(data_dir, out_zip, install_dir=install_dir)
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка экспорта диагностики", str(exc))
            return
        box = QMessageBox(self)
        box.setWindowTitle("Диагностика сохранена")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            "Санитизированный архив диагностики создан (без БД и личных путей):\n"
            f"{out_zip}"
        )
        btn_open = box.addButton("Открыть папку", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is btn_open:
            try:
                _open_url_or_path(str(diag_dir))
            except OSError:
                pass

    def _ui_remove_voice_code(self, code: str) -> None:
        if not self.game_dir:
            return
        if hasattr(self, "overlay") and self.overlay.is_game_running():
            QMessageBox.warning(
                self,
                "Удаление недоступно во время игры",
                "KCD2 сейчас запущена.\n\nЗакройте игру перед удалением голосовых пакетов PAK.",
            )
            return
        plan = remove_voice_pack(code, game_dir=self.game_dir, dry_run=True)
        if not plan.get("ok"):
            QMessageBox.warning(self, "Удаление недоступно", str(plan.get("reason")))
            return
        ans = QMessageBox.question(
            self,
            "Подтверждение физического удаления",
            f"Удалить озвучку [{code.upper()}] ({plan['file_count']} файлов, {plan['total_gib']} GiB)?\n{plan['warning']}",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.audio.stop_worker()
            res = remove_voice_pack(code, game_dir=self.game_dir, confirm=True)
            self.refresh_all()
            if not res.get("ok"):
                QMessageBox.warning(self, "Частичная или полная ошибка", str(res))

    def _start_depot_watch_timer(self) -> None:
        timer = getattr(self, "_depot_watch_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setInterval(2500)
            timer.timeout.connect(self._on_depot_watch_tick)
            self._depot_watch_timer = timer
        if not timer.isActive():
            timer.start()

    def _stop_depot_watch_timer(self) -> None:
        timer = getattr(self, "_depot_watch_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()

    def _on_depot_watch_tick(self) -> None:
        if not self.game_dir or getattr(self, "_importing_voice_code", None):
            return
        self._refresh_voices()

    def _ui_import_ready_depot(self, code: str) -> None:
        if not self.game_dir or getattr(self, "_importing_voice_code", None):
            return
        self._importing_voice_code = code
        self._refresh_voices()

        game_dir = self.game_dir

        class _ImportWorker(QThread):
            done = Signal(str, list, str)

            def run(self_w) -> None:
                try:
                    moved = import_steam_content_depots(game_dir=game_dir, lang_code=code)
                    self_w.done.emit(code, list(moved), "")
                except Exception as exc:
                    self_w.done.emit(code, [], str(exc))

        worker = _ImportWorker(self)
        self._depot_import_worker = worker
        worker.done.connect(self._on_depot_import_done)
        worker.start()

    def _on_depot_import_done(self, code: str, moved: list, err: str) -> None:
        self._importing_voice_code = None
        self._depot_import_worker = None
        if err:
            self._refresh_voices()
            QMessageBox.warning(self, "Ошибка установки озвучки", err)
            return
        self._get_cached_voice_pack_status(force=True)
        self.refresh_all()
        if moved:
            QMessageBox.information(
                self,
                "Озвучка установлена",
                f"Установлено файлов для [{code.upper()}]: {len(moved)}.\nТеперь озвучка доступна для прослушивания.",
            )
        else:
            QMessageBox.information(
                self,
                "Файлы не найдены",
                f"Готовые файлы depot для [{code.upper()}] не найдены.",
            )

    def _ui_install_voice_code(self, code: str) -> None:
        depot = VOICE_DEPOT_IDS.get(code)
        if not depot:
            QMessageBox.information(self, "Недоступно", f"Для [{code.upper()}] нет отдельного Steam Depot озвучки.")
            return
        if not hasattr(self, "_watching_voice_depots"):
            self._watching_voice_depots = set()
        self._watching_voice_depots.add(code)
        self._start_depot_watch_timer()
        self._refresh_voices()
        cmd = f"download_depot 1771300 {depot}"
        _copy_to_clipboard(cmd)
        try:
            _open_url_or_path("steam://open/console")
        except OSError:
            pass
        box = QMessageBox(self)
        box.setWindowTitle("Скачивание озвучки через Steam")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            f"Команда скопирована в буфер обмена:\n{cmd}\n\n"
            "Вставьте её в консоль Steam (steam://open/console), дождитесь загрузки "
            "и нажмите «↻ Проверить папку»."
        )
        btn_copy = box.addButton("Скопировать ещё раз", QMessageBox.ButtonRole.ActionRole)
        btn_console = box.addButton("Открыть консоль Steam", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        while True:
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_copy:
                _copy_to_clipboard(cmd)
                continue
            if clicked is btn_console:
                try:
                    _open_url_or_path("steam://open/console")
                except OSError:
                    pass
                continue
            break

    def _sync_overlay_buttons(self, *_args) -> None:
        if not hasattr(self, "btn_overlay_mode"):
            return
        if self.overlay.mode == "overlay":
            self.btn_overlay_mode.setText(self._tr("btn_desktop"))
            self.btn_overlay_layout.setVisible(True)
            self.btn_overlay_layout.setText(self._tr("btn_full" if self.overlay.overlay_layout == "compact" else "btn_compact"))
        else:
            self.btn_overlay_mode.setText(self._tr("btn_overlay"))
            self.btn_overlay_layout.setVisible(False)

    def _on_overlay_mode_clicked(self) -> None:
        if self.overlay.mode == "overlay":
            self.overlay.show_desktop()
        else:
            self.overlay.show_overlay(pause_from_user=True)

    def _on_overlay_layout_clicked(self) -> None:
        next_layout = "full" if self.overlay.overlay_layout == "compact" else "compact"
        self.overlay.set_overlay_layout(next_layout)

    def on_overlay_shown(self) -> None:
        try:
            sig = self.db.get_sync_signature()
            if sig != getattr(self, "_db_sync_sig", None):
                self.refresh_all(full=False)
        except Exception:
            pass

    def handle_instance_command(self, cmd: str) -> None:
        c = str(cmd or "").strip().lower()
        if c == "show_overlay":
            self.overlay.show_overlay(pause_from_user=True)
        elif c == "prepare_overlay":
            self.overlay.prepare_overlay(QApplication.instance())
        elif c == "toggle_overlay":
            self.overlay.toggle_overlay()
        elif c == "ensure_supervisor":
            self._ensure_supervisor_running()
        elif c == "exit_desktop":
            QTimer.singleShot(0, self, QApplication.quit)
        else:
            self.overlay.show_desktop()
