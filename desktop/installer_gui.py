"""GUI installer wizard for KCD2 Language Journal.

Launched via ``KCD2LanguageJournalDesktop.exe --installer-gui`` from
``Install_KCD2_Language_Journal.bat``. Delegates the actual file/shortcut/Steam
installation to ``install_desktop.ps1 -NoPrompt -OfflineOnly`` and optionally
downloads pinned SHA-256-verified third-party ASI dependencies when the user
explicitly selects the online dependency option.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


_PINNED_DEPS = {
    "dinput8.dll": {
        "label": "Ultimate ASI Loader v10.0.4 (dinput8.dll)",
        "url": "https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases/download/v10.0.4/Ultimate-ASI-Loader_x64.zip",
        "api_url": "https://api.github.com/repos/ThirteenAG/Ultimate-ASI-Loader/releases/latest",
        "asset_pattern": r"^Ultimate-ASI-Loader_x64\.zip$",
        "zip_sha256": "b6847ebeec18a84931cf35abae020ca4634a15bccfbf76c41c3972c04e7394b8",
        "sha256": "0cdd02c8e02e8f79a036dc0ec36adb040c5011a1030a0cf956188f9111d9199d",
        "dest_rel": ("Bin", "Win64MasterMasterSteamPGO", "dinput8.dll"),
        "zip_member": "dinput8.dll",
    },
    "KCD2_SoundFramework.asi": {
        "label": "KCD2 Sound Framework v1.4.0 (KCD2_SoundFramework.asi)",
        "url": "https://github.com/tkhquang/KCD2Tools/releases/download/SoundFramework-v1.4.0/KCD2_SoundFramework_v1.4.0.zip",
        "api_url": "https://api.github.com/repos/tkhquang/KCD2Tools/releases",
        "asset_pattern": r"^KCD2_SoundFramework.*\.zip$",
        "zip_sha256": "65948c9281eb8ad1ac6466606f316d4fc3872ee7a234915d737f0e6b20317319",
        "sha256": "f7ba7f2533165e556f6d03d2ff496cf041b4214c56ec41dc7595d41737aeff54",
        "dest_rel": ("Bin", "Win64MasterMasterSteamPGO", "KCD2_SoundFramework.asi"),
        "zip_member": "KCD2_SoundFramework.asi",
    },
}

_INSTALLER_QSS = """
QWidget {
    background-color: #161310;
    color: #ede6d6;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #201b16;
    border: 1px solid #3f3428;
    border-radius: 8px;
}
QLabel#Title {
    color: #e6c67c;
    font-size: 18px;
    font-weight: 700;
}
QLabel#Subtitle {
    color: #b8ad99;
    font-size: 12px;
}
QLabel#SectionTitle {
    color: #e6c67c;
    font-size: 13px;
    font-weight: 600;
}
QLineEdit {
    background-color: #13100d;
    border: 1px solid #4a3d2f;
    border-radius: 5px;
    padding: 6px 8px;
    min-height: 22px;
    color: #ede6d6;
}
QPushButton {
    background-color: #2e261e;
    border: 1px solid #6b563a;
    border-radius: 5px;
    padding: 6px 14px;
    color: #f3ead6;
}
QPushButton:hover {
    background-color: #3d3227;
    border-color: #c8a256;
}
QPushButton:disabled {
    color: #776d5e;
    border-color: #362e25;
}
QPushButton#PrimaryBtn {
    background-color: #6b4e23;
    border: 1px solid #c8a256;
    font-weight: 700;
    padding: 8px 18px;
}
QPushButton#PrimaryBtn:hover {
    background-color: #825f2b;
}
QTextEdit {
    background-color: #110e0b;
    border: 1px solid #382f25;
    border-radius: 5px;
    font-family: Consolas, monospace;
    font-size: 12px;
    color: #d7cfbe;
}
QProgressBar {
    background-color: #13100d;
    border: 1px solid #4a3d2f;
    border-radius: 5px;
    text-align: center;
    height: 18px;
}
QProgressBar::chunk {
    background-color: #b68c3a;
    border-radius: 4px;
}
"""


def _installed_binary_name() -> str:
    if os.name == "nt":
        return "KCD2LanguageJournalDesktop.exe"
    if os.environ.get("APPIMAGE"):
        return "KCD2LanguageJournal.AppImage"
    return "KCD2LanguageJournalDesktop"


def _find_installed_binary(install_dir: Path) -> Path | None:
    if os.name == "nt":
        cand = install_dir / "KCD2LanguageJournalDesktop.exe"
        return cand if cand.is_file() else None
    for name in ("KCD2LanguageJournal.AppImage", "KCD2LanguageJournalDesktop"):
        cand = install_dir / name
        if cand.is_file():
            return cand
    return None


def _bundle_dir() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "install_desktop.ps1").is_file() or (exe_dir / "maintenance.ps1").is_file():
            return exe_dir
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return exe_dir
    return Path(__file__).resolve().parent / "installer"


def _read_bundle_version(bundle_dir: Path) -> str:
    for cand in (bundle_dir / "maintenance.ps1", bundle_dir / "installer" / "maintenance.ps1"):
        if cand.is_file():
            try:
                text = cand.read_text(encoding="utf-8-sig", errors="replace")
                m = re.search(r"\$KcdReleaseVersion\s*=\s*'([^']+)'", text)
                if m:
                    return m.group(1)
            except OSError:
                pass
    return "0.9.4-beta"


def _default_install_dir() -> Path:
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app) / "Programs" / "KCD2LanguageJournal"
    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
    return base / "KCD2LanguageJournal" / "app"


def _read_installed_version(install_dir: Path) -> str:
    manifest = install_dir / "install_manifest.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig", errors="replace"))
            ver = str(data.get("version") or data.get("release_version") or "").strip()
            if ver:
                return ver
        except (OSError, json.JSONDecodeError):
            pass
    return "неизвестна"


def _discover_existing_installs() -> list[dict]:
    """Find existing KCD2 Language Journal installations (custom and default)."""
    candidates: list[Path] = []
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"))
        data_dir = Path(os.environ.get("KCDLJ_DATA_DIR") or (local_app / "KCD2LanguageJournal"))
        wrapper = data_dir / "steam_launch_wrapper.cmd"
        if wrapper.is_file():
            try:
                txt = wrapper.read_text(encoding="utf-8", errors="replace")
                for m in re.findall(r'([A-Za-z]:\\[^"\r\n]+?KCD2LanguageJournalDesktop\.exe)', txt, re.IGNORECASE):
                    candidates.append(Path(m).parent)
            except OSError:
                pass
    else:
        from app_settings import get_default_data_dir
        data_dir = get_default_data_dir()
        wrapper = data_dir / "steam_launch_wrapper.sh"
        if wrapper.is_file():
            try:
                txt = wrapper.read_text(encoding="utf-8", errors="replace")
                m = re.search(r'^\s*KCDLJ_TARGET="((?:\\.|[^"\\])*)"', txt, re.MULTILINE)
                if m:
                    candidates.append(Path(m.group(1).replace('\\"', '"')).parent)
            except OSError:
                pass

    manifests_dir = data_dir / "install_manifests"
    if manifests_dir.is_dir():
        try:
            files = sorted(manifests_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            files = []
        for mf in files[:20]:
            try:
                data = json.loads(mf.read_text(encoding="utf-8-sig", errors="replace"))
                idir = str(data.get("install_dir") or "").strip()
                if idir:
                    candidates.append(Path(idir))
            except (OSError, json.JSONDecodeError):
                pass

    if os.name == "nt":
        # Check Desktop & Start Menu shortcuts (.lnk raw ASCII/UTF-16LE scan)
        app_data = Path(os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming"))
        lnk_paths = [
            Path.home() / "Desktop" / "KCD2 Language Journal.lnk",
            app_data / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "KCD2 Language Journal.lnk",
        ]
        for lnk in lnk_paths:
            if lnk.is_file():
                try:
                    raw = lnk.read_bytes()
                    for txt in (raw.decode("latin-1", errors="ignore"), raw.decode("utf-16-le", errors="ignore")):
                        for m in re.findall(r'([A-Za-z]:\\[^\x00"<>|\r\n]+?KCD2LanguageJournalDesktop\.exe)', txt, re.IGNORECASE):
                            candidates.append(Path(m).parent)
                except OSError:
                    pass

    default_dir = _default_install_dir()
    candidates.append(default_dir)

    seen: set[str] = set()
    found: list[dict] = []
    try:
        default_norm = str(default_dir.resolve()).lower()
    except OSError:
        default_norm = str(default_dir).lower()

    for cand in candidates:
        try:
            res = cand.resolve()
        except OSError:
            res = cand
        key = str(res).lower()
        if key in seen:
            continue
        if _find_installed_binary(res) is not None:
            seen.add(key)
            found.append({
                "path": res,
                "version": _read_installed_version(res),
                "is_default": key == default_norm,
            })
    return found


class _ManageInstallsDialog(QDialog):
    def __init__(self, parent: InstallerWizard, installs: list[dict]) -> None:
        super().__init__(parent)
        self.parent_wiz = parent
        self.selected_path: Path | None = None
        self.setWindowTitle("Найденные установки KCD2 Language Journal")
        self.setMinimumWidth(620)
        self.setStyleSheet(_INSTALLER_QSS)

        self.root_lay = QVBoxLayout(self)
        self.root_lay.setContentsMargins(16, 16, 16, 16)
        self.root_lay.setSpacing(10)

        lbl = QLabel(
            "Обнаружено несколько установленных копий программы.\n"
            "Вы можете выбрать нужную для обновления или полностью удалить лишнюю папку."
        )
        lbl.setWordWrap(True)
        self.root_lay.addWidget(lbl)

        self.list_lay = QVBoxLayout()
        self.list_lay.setSpacing(8)
        self.root_lay.addLayout(self.list_lay)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.reject)
        btn_row.addWidget(btn_close)
        self.root_lay.addLayout(btn_row)

        self._populate(installs)

    def _populate(self, installs: list[dict]) -> None:
        while self.list_lay.count():
            it = self.list_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

        if not installs:
            self.list_lay.addWidget(QLabel("Установленных копий больше не найдено."))
            return

        for item in installs:
            p: Path = item["path"]
            ver: str = item["version"]
            tag = " (по умолчанию)" if item["is_default"] else ""

            card = QFrame()
            card.setObjectName("Card")
            row = QHBoxLayout(card)
            row.setContentsMargins(10, 8, 10, 8)
            row.setSpacing(8)

            info = QLabel(f"<b>{p}</b>{tag}<br><span style='color:#b8ad99;'>Версия: {ver}</span>")
            info.setTextFormat(Qt.TextFormat.RichText)
            info.setWordWrap(True)
            row.addWidget(info, 1)

            btn_pick = QPushButton("Выбрать")
            btn_pick.setObjectName("PrimaryBtn")
            btn_pick.clicked.connect(lambda _=False, path=p: self._choose(path))
            row.addWidget(btn_pick)

            btn_del = QPushButton("Удалить")
            btn_del.setStyleSheet(
                "QPushButton { background-color: #4a1e1e; border: 1px solid #a84848; color: #ffd6d6; }"
                "QPushButton:hover { background-color: #632727; }"
            )
            btn_del.clicked.connect(lambda _=False, path=p: self._delete(path))
            row.addWidget(btn_del)

            self.list_lay.addWidget(card)

    def _choose(self, path: Path) -> None:
        self.selected_path = path
        self.accept()

    def _delete(self, path: Path) -> None:
        ans = QMessageBox.warning(
            self,
            "Полное удаление папки",
            f"Папка будет удалена полностью (вместе со всеми файлами и базой данных, если она хранится в ней):\n{path}\n\n"
            "Продолжить удаление?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            shutil.rmtree(path)
        except OSError as exc:
            QMessageBox.warning(self, "Ошибка удаления", str(exc))
            return
        updated = _discover_existing_installs()
        self.parent_wiz._sync_discovered_installs(updated)
        self._populate(updated)


class _InstallWorker(QThread):
    log_line = Signal(str)
    progress = Signal(int)
    finished_ok = Signal(bool, str)
    confirm_unpinned_dep = Signal(str, str, str, str)

    def __init__(
        self,
        *,
        bundle_dir: Path,
        install_dir: Path,
        game_dir: Path | None,
        download_missing_deps: bool,
        enable_speaklog: bool,
        remove_default_install: bool,
        launch_app: bool,
        launch_steam: bool = False,
    ) -> None:
        super().__init__()
        self.bundle_dir = bundle_dir
        self.install_dir = install_dir
        self.game_dir = game_dir
        self.download_missing_deps = download_missing_deps
        self.enable_speaklog = enable_speaklog
        self.remove_default_install = remove_default_install
        self.launch_app = launch_app
        self.launch_steam = launch_steam
        self._confirm_event = threading.Event()
        self._confirm_approved = False

    def set_confirm_result(self, approved: bool) -> None:
        self._confirm_approved = bool(approved)
        self._confirm_event.set()

    def _ask_unpinned_confirmation(self, dep_key: str, label: str, tag: str, digest: str) -> bool:
        self._confirm_approved = False
        self._confirm_event.clear()
        self.confirm_unpinned_dep.emit(dep_key, label, tag, digest)
        self._confirm_event.wait()
        return self._confirm_approved

    @staticmethod
    def _fetch_latest_github_asset(api_url: str, asset_pattern: str) -> tuple[str, str]:
        req = urllib.request.Request(
            api_url,
            headers={
                "User-Agent": "KCD2-Language-Journal-Installer",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        releases = payload if isinstance(payload, list) else [payload]
        rx = re.compile(asset_pattern, re.IGNORECASE)
        for rel in releases:
            if not isinstance(rel, dict) or rel.get("draft"):
                continue
            tag = str(rel.get("tag_name") or "latest")
            for asset in rel.get("assets") or []:
                name = str(asset.get("name") or "")
                dl_url = str(asset.get("browser_download_url") or "")
                if dl_url and rx.match(name):
                    return tag, dl_url
        raise RuntimeError(f"Не найден подходящий релиз по адресу {api_url}")

    def _download_dep(self, dep_key: str, game_dir: Path) -> None:
        spec = _PINNED_DEPS[dep_key]
        dest = game_dir.joinpath(*spec["dest_rel"])
        if dest.is_file():
            self.log_line.emit(f"[OK] {spec['label']} уже установлен: {dest}")
            return

        source_tag = "pinned"
        raw: bytes | None = None
        self.log_line.emit(f"[Скачивание] {spec['label']} ...")
        try:
            req = urllib.request.Request(
                spec["url"],
                headers={"User-Agent": "KCD2-Language-Journal-Installer"},
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                raw = resp.read()
        except Exception as exc:
            api_url = spec.get("api_url")
            asset_pat = spec.get("asset_pattern")
            if not api_url or not asset_pat:
                raise
            self.log_line.emit(
                f"[Инфо] Закреплённая ссылка недоступна ({exc}); поиск актуального релиза на GitHub..."
            )
            source_tag, latest_url = self._fetch_latest_github_asset(api_url, asset_pat)
            self.log_line.emit(f"[Скачивание] Найден релиз {source_tag}: {latest_url}")
            req2 = urllib.request.Request(
                latest_url,
                headers={"User-Agent": "KCD2-Language-Journal-Installer"},
            )
            with urllib.request.urlopen(req2, timeout=45) as resp2:
                raw = resp2.read()

        assert raw is not None
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            target = next(
                (n for n in zf.namelist() if Path(n).name.lower() == spec["zip_member"].lower()),
                None,
            )
            if not target:
                raise RuntimeError(f"В архиве {dep_key} не найден файл {spec['zip_member']}")
            member_bytes = zf.read(target)

        member_digest = hashlib.sha256(member_bytes).hexdigest().lower()
        if member_digest == spec["sha256"].lower():
            self.log_line.emit(f"[SHA-256 OK] {member_digest}")
        else:
            self.log_line.emit(
                f"[Внимание] Новый/отличающийся SHA-256 для {dep_key} ({source_tag}): {member_digest}"
            )
            if not self._ask_unpinned_confirmation(dep_key, spec["label"], source_tag, member_digest):
                raise RuntimeError(f"Установка {dep_key} отменена пользователем.")
            self.log_line.emit(f"[Подтверждено пользователем] Установка {dep_key} ({member_digest})")

        dest.write_bytes(member_bytes)
        self.log_line.emit(f"[OK] Установлен {dest}")

    def _install_linux(self) -> Path:
        """Install AppImage or onedir bundle, .desktop shortcuts, game mod, and Steam wrapper on Linux."""
        from app_settings import get_default_data_dir
        from install_diagnostics import deploy_own_game_components
        from steam_launch import configure_steam_launch

        self.install_dir.mkdir(parents=True, exist_ok=True)
        appimage_src = os.environ.get("APPIMAGE", "").strip()
        if appimage_src and Path(appimage_src).is_file():
            installed_bin = self.install_dir / "KCD2LanguageJournal.AppImage"
            if Path(appimage_src).resolve() != installed_bin.resolve():
                shutil.copy2(appimage_src, installed_bin)
            installed_bin.chmod(0o755)
            self.log_line.emit(f"[OK] AppImage установлен: {installed_bin}")
        elif getattr(sys, "frozen", False):
            src_dir = Path(sys.executable).resolve().parent
            if src_dir != self.install_dir.resolve():
                shutil.copytree(src_dir, self.install_dir, dirs_exist_ok=True)
            installed_bin = self.install_dir / Path(sys.executable).name
            if installed_bin.is_file():
                installed_bin.chmod(0o755)
            self.log_line.emit(f"[OK] Приложение скопировано в: {self.install_dir}")
        else:
            launcher = self.install_dir / "KCD2LanguageJournalDesktop"
            repo_root = Path(__file__).resolve().parents[1]
            py_exe = Path(sys.executable).resolve()
            app_py = repo_root / "desktop" / "app.py"
            launcher.write_text(
                f'#!/usr/bin/env bash\nexec "{py_exe}" "{app_py}" "$@"\n',
                encoding="utf-8",
            )
            launcher.chmod(0o755)
            installed_bin = launcher
            self.log_line.emit(f"[OK] Dev-лаунчер создан: {installed_bin}")
        self.progress.emit(55)

        # Install icon
        icon_name = "kcd2-language-journal"
        icon_dest = self.install_dir / "kcd2_journal_icon.png"
        icon_candidates = [
            self.bundle_dir / "desktop" / "assets" / "kcd2_journal_icon.png",
            Path(__file__).resolve().parent / "assets" / "kcd2_journal_icon.png",
        ]
        for ic in icon_candidates:
            if ic.is_file():
                shutil.copy2(ic, icon_dest)
                hicolor = Path.home() / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps"
                hicolor.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ic, hicolor / f"{icon_name}.png")
                break
        icon_val = str(icon_dest) if icon_dest.is_file() else icon_name

        # Create .desktop shortcuts (Applications menu + Desktop)
        desktop_entry = (
            "[Desktop Entry]\n"
            "Version=1.0\n"
            "Type=Application\n"
            "Name=KCD2 Language Journal\n"
            "Comment=Language learning journal and voice player for Kingdom Come: Deliverance II\n"
            f'Exec="{installed_bin}"\n'
            f"Icon={icon_val}\n"
            "Terminal=false\n"
            "Categories=Utility;Education;Game;\n"
            "StartupWMClass=KCD2LanguageJournalDesktop\n"
        )
        apps_dir = Path.home() / ".local" / "share" / "applications"
        apps_dir.mkdir(parents=True, exist_ok=True)
        app_desktop = apps_dir / f"{icon_name}.desktop"
        app_desktop.write_text(desktop_entry, encoding="utf-8")
        app_desktop.chmod(0o755)
        self.log_line.emit(f"[OK] Ярлык меню приложений: {app_desktop}")

        user_desktop = Path.home() / "Desktop"
        if not user_desktop.is_dir():
            user_desktop = Path.home() / "Рабочий стол"
        if user_desktop.is_dir():
            desk_file = user_desktop / "KCD2 Language Journal.desktop"
            desk_file.write_text(desktop_entry, encoding="utf-8")
            desk_file.chmod(0o755)
            try:
                subprocess.run(
                    ["gio", "set", str(desk_file), "metadata::trusted", "true"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
                )
            except Exception:
                pass
            self.log_line.emit(f"[OK] Ярлык на рабочем столе: {desk_file}")
        self.progress.emit(70)

        # Write install_manifest.json
        manifest_path = self.install_dir / "install_manifest.json"
        ver = _read_bundle_version(self.bundle_dir)
        manifest_data = {
            "app": "KCD2 Language Journal Desktop",
            "version": ver,
            "platform": "linux",
            "install_dir": str(self.install_dir.resolve()),
            "game_dir": str(self.game_dir.resolve()) if self.game_dir else "",
            "game_files": [],
        }
        if manifest_path.is_file():
            try:
                old_m = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                if isinstance(old_m, dict) and old_m.get("game_files"):
                    manifest_data["game_files"] = old_m["game_files"]
            except Exception:
                pass
        manifest_path.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8")

        # Deploy game mod components (Scaleform PAK + ASI)
        if self.game_dir is not None:
            dep_res = deploy_own_game_components(
                self.game_dir,
                source_root=self.bundle_dir,
                install_scaleform=True,
                manifest_path=manifest_path,
            )
            if dep_res.get("ok"):
                self.log_line.emit(f"[OK] Установлены компоненты мода в игру ({len(dep_res.get('installed_files', []))} файлов)")
            else:
                self.log_line.emit(f"[Предупреждение] Компоненты игры: {dep_res.get('reason', 'skipped')}")
        self.progress.emit(80)

        # Configure Steam LaunchOptions (wrapper + WINEDLLOVERRIDES=dinput8=n,b)
        data_dir = get_default_data_dir()
        st_res = configure_steam_launch(
            Path(__file__).resolve().parents[1],
            data_dir=data_dir,
            launch_target=installed_bin,
            allow_all_profiles=True,
        )
        if st_res.get("ok"):
            self.log_line.emit(f"[OK] Steam LaunchOptions настроены: {st_res.get('wrapper')}")
        else:
            self.log_line.emit(f"[Инфо] Steam LaunchOptions: {st_res.get('reason', 'skipped')}")
        return installed_bin

    def run(self) -> None:
        try:
            self.progress.emit(10)
            if self.download_missing_deps and self.game_dir is not None:
                self.log_line.emit("=== Проверка и скачивание сторонних ASI-зависимостей (GitHub + SHA-256) ===")
                self._download_dep("dinput8.dll", self.game_dir)
                self.progress.emit(25)
                self._download_dep("KCD2_SoundFramework.asi", self.game_dir)
                self.progress.emit(40)
            else:
                self.log_line.emit("=== Офлайн-режим: сторонние файлы не скачиваются ===")
                self.progress.emit(35)

            if os.name != "nt":
                self.log_line.emit(f"=== Установка Linux-версии в {self.install_dir} ===")
                installed_exe = self._install_linux()
            else:
                ps_script = self.bundle_dir / "install_desktop.ps1"
                if not ps_script.is_file():
                    raise RuntimeError(f"Не найден install_desktop.ps1 в {self.bundle_dir}")

                cmd = [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps_script),
                    "-NoPrompt",
                    "-OfflineOnly",
                    "-InstallDir",
                    str(self.install_dir),
                ]
                if self.game_dir is not None:
                    cmd.extend(["-GameDir", str(self.game_dir)])

                self.log_line.emit(f"=== Запуск установщика в {self.install_dir} ===")
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    clean = line.rstrip()
                    if clean:
                        self.log_line.emit(clean)
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f"install_desktop.ps1 завершился с кодом {rc}")
                self.progress.emit(80)
                installed_exe = self.install_dir / "KCD2LanguageJournalDesktop.exe"

            if self.remove_default_install:
                default_dir = _default_install_dir().resolve()
                if (
                    default_dir != self.install_dir.resolve()
                    and _find_installed_binary(default_dir) is not None
                ):
                    try:
                        shutil.rmtree(default_dir)
                        self.log_line.emit(f"[OK] Удалена старая установка: {default_dir}")
                    except OSError as exc:
                        self.log_line.emit(f"[Предупреждение] Не удалось удалить {default_dir}: {exc}")

            if self.enable_speaklog and self.game_dir is not None:
                from install_diagnostics import ensure_soundframework_speaklog

                res = ensure_soundframework_speaklog(self.game_dir)
                if res.get("ok"):
                    self.log_line.emit(f"[SpeakLog] ok ({res.get('speaklog', '*')}): {res.get('path', '')}")
                else:
                    self.log_line.emit(f"[SpeakLog] {res.get('reason', 'skipped')}: {res.get('path', '')}")
            self.progress.emit(95)

            if self.launch_app and installed_exe.is_file():
                self.log_line.emit(f"Запуск {installed_exe} ...")
                popen_kw: dict = {"cwd": str(self.install_dir)}
                if os.name == "nt":
                    popen_kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
                else:
                    popen_kw["start_new_session"] = True
                    popen_kw["stdout"] = subprocess.DEVNULL
                    popen_kw["stderr"] = subprocess.DEVNULL
                subprocess.Popen([str(installed_exe)], **popen_kw)

            if self.launch_steam:
                from steam_launch import find_steam_path, is_steam_running

                if is_steam_running():
                    self.log_line.emit("[Steam] Steam уже запущен.")
                else:
                    sp = find_steam_path()
                    cmd_steam: list[str] | None = None
                    if os.name == "nt":
                        if sp is not None and (sp / "steam.exe").is_file():
                            cmd_steam = [str(sp / "steam.exe")]
                    else:
                        if sp is not None and "com.valvesoftware.Steam" in str(sp) and shutil.which("flatpak"):
                            cmd_steam = ["flatpak", "run", "com.valvesoftware.Steam"]
                        elif shutil.which("steam"):
                            cmd_steam = ["steam"]
                        elif sp is not None and (sp / "steam.sh").is_file():
                            cmd_steam = [str(sp / "steam.sh")]
                    if cmd_steam:
                        self.log_line.emit(f"[Steam] Запуск Steam: {' '.join(cmd_steam)}")
                        skw: dict = {}
                        if os.name == "nt":
                            skw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
                        else:
                            skw["start_new_session"] = True
                            skw["stdout"] = subprocess.DEVNULL
                            skw["stderr"] = subprocess.DEVNULL
                        subprocess.Popen(cmd_steam, **skw)
                    else:
                        self.log_line.emit("[Steam] Не удалось найти исполняемый файл Steam для запуска.")

            self.progress.emit(100)
            self.finished_ok.emit(True, "Установка успешно завершена!")
        except Exception as exc:
            self.log_line.emit(f"[ОШИБКА] {exc}")
            self.finished_ok.emit(False, str(exc))


class InstallerWizard(QWidget):
    def __init__(self, bundle_dir: Path) -> None:
        super().__init__()
        self.bundle_dir = bundle_dir
        self.version = _read_bundle_version(bundle_dir)
        self.worker: _InstallWorker | None = None

        self.setWindowTitle(f"Установка KCD2 Language Journal ({self.version})")
        self.setMinimumSize(740, 740)
        self.setStyleSheet(_INSTALLER_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        title = QLabel(f"KCD2 Language Journal — Мастер установки ({self.version})")
        title.setObjectName("Title")
        subtitle = QLabel(
            "Офлайн-установка без скрытых загрузок. Все пути и действия видны заранее."
        )
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # 1. Paths card
        paths_card = QFrame()
        paths_card.setObjectName("Card")
        pl = QVBoxLayout(paths_card)
        pl.setSpacing(8)
        pl.addWidget(self._section_label("1. Папки установки и игры"))

        pl.addWidget(QLabel("Папка установки приложения:"))
        row_inst = QHBoxLayout()
        discovered = _discover_existing_installs()
        initial_install_dir = discovered[0]["path"] if discovered else _default_install_dir()
        self.edit_install_dir = QLineEdit(str(initial_install_dir))
        self.btn_found_installs = QPushButton()
        self.btn_found_installs.setStyleSheet(
            "QPushButton { background-color: #5c4216; border: 1px solid #e0ad48; color: #fff2cc; font-weight: 600; }"
            "QPushButton:hover { background-color: #75541d; }"
        )
        self.btn_found_installs.clicked.connect(self._open_manage_installs)
        btn_inst = QPushButton("Выбрать...")
        btn_inst.clicked.connect(self._browse_install_dir)
        row_inst.addWidget(self.edit_install_dir, 1)
        row_inst.addWidget(self.btn_found_installs)
        row_inst.addWidget(btn_inst)
        pl.addLayout(row_inst)
        self._discovered_installs = discovered
        self._sync_discovered_installs(discovered)

        self.chk_remove_default = QCheckBox(
            "Удалить старую установку из стандартной папки (%LocalAppData%\\Programs\\KCD2LanguageJournal) после переноса"
        )
        self.edit_install_dir.textChanged.connect(self._refresh_status)
        pl.addWidget(self.chk_remove_default)

        pl.addWidget(QLabel("Папка Kingdom Come: Deliverance II:"))
        row_game = QHBoxLayout()
        from app_settings import locate_kcd2_game_dir

        detected_game = locate_kcd2_game_dir()
        self.edit_game_dir = QLineEdit(str(detected_game) if detected_game else "")
        self.edit_game_dir.setPlaceholderText("Не найдена автоматически — укажите папку игры")
        self.edit_game_dir.textChanged.connect(self._refresh_status)
        btn_game = QPushButton("Выбрать...")
        btn_game.clicked.connect(self._browse_game_dir)
        row_game.addWidget(self.edit_game_dir, 1)
        row_game.addWidget(btn_game)
        pl.addLayout(row_game)
        root.addWidget(paths_card)

        # 2. Dependencies & Mode card
        deps_card = QFrame()
        deps_card.setObjectName("Card")
        dl = QVBoxLayout(deps_card)
        dl.setSpacing(6)
        dl.addWidget(self._section_label("2. Режим установки и зависимости KCD2"))

        self.lbl_deps_status = QLabel()
        self.lbl_deps_status.setWordWrap(True)
        self.lbl_deps_status.setMinimumHeight(36)
        dl.addWidget(self.lbl_deps_status)

        self.mode_group = QButtonGroup(self)
        self.radio_offline = QRadioButton(
            "Офлайн-установка (рекомендуется для Nexus — ничего не скачивает из интернета)"
        )
        self.radio_online = QRadioButton(
            "Скачать недостающие сторонние ASI-компоненты с GitHub (с проверкой SHA-256)"
        )
        self.radio_offline.setChecked(True)
        self.mode_group.addButton(self.radio_offline)
        self.mode_group.addButton(self.radio_online)
        dl.addWidget(self.radio_offline)
        dl.addWidget(self.radio_online)

        self.chk_speaklog = QCheckBox(
            "Включить SpeakLog=* в SoundFramework.ini (нужно для перехвата субтитров и озвучки)"
        )
        self.chk_speaklog.setChecked(True)
        dl.addWidget(self.chk_speaklog)
        root.addWidget(deps_card)

        # 3. Steam & Launch card
        steam_card = QFrame()
        steam_card.setObjectName("Card")
        sl = QVBoxLayout(steam_card)
        sl.setSpacing(6)
        sl.addWidget(self._section_label("3. Steam и запуск"))
        steam_row = QHBoxLayout()
        self.lbl_steam = QLabel()
        self.lbl_steam.setWordWrap(True)
        btn_recheck = QPushButton("Проверить снова")
        btn_recheck.clicked.connect(self._refresh_status)
        steam_row.addWidget(self.lbl_steam, 1)
        steam_row.addWidget(btn_recheck)
        sl.addLayout(steam_row)

        self.chk_launch_app = QCheckBox("Запустить KCD2 Language Journal после завершения установки")
        self.chk_launch_app.setChecked(True)
        sl.addWidget(self.chk_launch_app)

        self.chk_launch_steam = QCheckBox("Запустить Steam после завершения установки")
        self.chk_launch_steam.setChecked(True)
        sl.addWidget(self.chk_launch_steam)
        root.addWidget(steam_card)

        # 4. Progress & Log
        self.progress = QProgressBar()
        self.progress.setValue(0)
        root.addWidget(self.progress)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(100)
        root.addWidget(self.log_box, 1)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_close = QPushButton("Закрыть")
        self.btn_close.clicked.connect(self.close)
        self.btn_install = QPushButton("Установить")
        self.btn_install.setObjectName("PrimaryBtn")
        self.btn_install.clicked.connect(self._start_install)
        btn_row.addWidget(self.btn_close)
        btn_row.addWidget(self.btn_install)
        root.addLayout(btn_row)

        self._refresh_status()

    @staticmethod
    def _section_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("SectionTitle")
        return lbl

    def _sync_discovered_installs(self, installs: list[dict]) -> None:
        self._discovered_installs = installs
        if len(installs) >= 2:
            self.btn_found_installs.setText(f"⚠ Найдено: {len(installs)}")
            self.btn_found_installs.setToolTip(
                "Найдено несколько установленных копий — нажмите, чтобы выбрать нужную или удалить лишнюю"
            )
            self.btn_found_installs.setVisible(True)
        else:
            self.btn_found_installs.setVisible(False)
            if len(installs) == 1 and _find_installed_binary(Path(self.edit_install_dir.text().strip())) is None:
                self.edit_install_dir.setText(str(installs[0]["path"]))

    def _open_manage_installs(self) -> None:
        fresh = _discover_existing_installs()
        self._sync_discovered_installs(fresh)
        dlg = _ManageInstallsDialog(self, fresh)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_path is not None:
            self.edit_install_dir.setText(str(dlg.selected_path))

    def _browse_install_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Выберите папку установки", self.edit_install_dir.text().strip()
        )
        if chosen:
            p = Path(os.path.normpath(chosen))
            if p.name.lower() not in ("kcd2languagejournal", "kcd2_language_journal") and not (
                p / "KCD2LanguageJournalDesktop.exe"
            ).is_file():
                p = p / "KCD2LanguageJournal"
            self.edit_install_dir.setText(str(p))

    def _browse_game_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Выберите папку Kingdom Come: Deliverance II", self.edit_game_dir.text().strip()
        )
        if chosen:
            self.edit_game_dir.setText(os.path.normpath(chosen))

    def _refresh_status(self) -> None:
        default_dir = _default_install_dir()
        try:
            chosen_inst = Path(self.edit_install_dir.text().strip()).resolve()
            is_custom = chosen_inst != default_dir.resolve()
        except OSError:
            is_custom = False
        default_exists = _find_installed_binary(default_dir) is not None
        self.chk_remove_default.setVisible(is_custom and default_exists)
        if not (is_custom and default_exists):
            self.chk_remove_default.setChecked(False)

        from install_diagnostics import check_dependencies
        from steam_launch import is_steam_running

        raw_game = self.edit_game_dir.text().strip()
        game_path = Path(raw_game) if raw_game else None
        diag = check_dependencies(game_path, bundle_dir=self.bundle_dir)
        game_ok = bool(diag.get("game", {}).get("valid"))
        dinput_status = diag.get("dinput8_dll", {}).get("status", "missing")
        sfw_status = diag.get("sound_framework_asi", {}).get("status", "missing")

        if not game_ok:
            self.lbl_deps_status.setText(
                "Папка игры не подтверждена. Вы можете установить приложение сейчас и указать папку KCD2 позже."
            )
            self.radio_online.setEnabled(False)
            self.radio_offline.setChecked(True)
        else:
            missing = []
            if dinput_status == "missing":
                missing.append("dinput8.dll (Ultimate ASI Loader)")
            if sfw_status == "missing":
                missing.append("KCD2_SoundFramework.asi")
            if missing:
                self.lbl_deps_status.setText(
                    f"В папке игры отсутствуют: {', '.join(missing)}. "
                    "В офлайн-режиме установится сам журнал, а эти файлы можно добавить вручную или выбрать скачивание с GitHub ниже."
                )
                self.radio_online.setEnabled(True)
            else:
                self.lbl_deps_status.setText(
                    f"Зависимости в игре уже найдены (dinput8.dll={dinput_status}, KCD2_SoundFramework.asi={sfw_status}). "
                    "Офлайн-установка сразу готова к работе!"
                )
                self.radio_online.setEnabled(False)
                self.radio_offline.setChecked(True)

        if is_steam_running():
            self.lbl_steam.setText(
                "Steam сейчас запущен. Для применения параметров запуска закройте Steam перед нажатием «Установить» "
                "(или перезапустите Steam после установки)."
            )
        else:
            self.lbl_steam.setText("Steam сейчас не запущен — параметры запуска применятся сразу.")

    def _start_install(self) -> None:
        inst_raw = self.edit_install_dir.text().strip()
        if not inst_raw:
            QMessageBox.warning(self, "Ошибка", "Укажите папку установки.")
            return
        inst_path = Path(os.path.normpath(inst_raw))
        if inst_path.parent == inst_path:
            inst_path = inst_path / "KCD2LanguageJournal"
            self.edit_install_dir.setText(str(inst_path))
        game_raw = self.edit_game_dir.text().strip()
        game_dir = Path(game_raw) if game_raw and Path(game_raw).is_dir() else None

        self.btn_install.setEnabled(False)
        self.btn_close.setEnabled(False)
        self.log_box.clear()
        self.progress.setValue(5)

        self.worker = _InstallWorker(
            bundle_dir=self.bundle_dir,
            install_dir=inst_path,
            game_dir=game_dir,
            download_missing_deps=self.radio_online.isChecked(),
            enable_speaklog=self.chk_speaklog.isChecked(),
            remove_default_install=self.chk_remove_default.isChecked(),
            launch_app=self.chk_launch_app.isChecked(),
            launch_steam=self.chk_launch_steam.isChecked(),
        )
        self.worker.log_line.connect(self.log_box.append)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.confirm_unpinned_dep.connect(self._on_confirm_unpinned_dep)
        self.worker.finished_ok.connect(self._on_finished)
        self.worker.start()

    def _on_confirm_unpinned_dep(self, dep_key: str, label: str, tag: str, digest: str) -> None:
        ans = QMessageBox.question(
            self,
            "Новая версия компонента на GitHub",
            f"Для {label} ({dep_key}) получен релиз ({tag}) с новым SHA-256:\n"
            f"{digest}\n\n"
            "Он скачан с официального репозитория GitHub, но отличается от проверенного хеша.\n"
            "Установить этот файл?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if self.worker is not None:
            self.worker.set_confirm_result(ans == QMessageBox.StandardButton.Yes)

    def _on_finished(self, ok: bool, message: str) -> None:
        self.btn_close.setEnabled(True)
        self.btn_install.setEnabled(not ok)
        if ok:
            QMessageBox.information(self, "Готово", message)
        else:
            QMessageBox.critical(self, "Ошибка установки", message)


def run_installer_gui(argv: list[str] | None = None) -> int:
    _ = argv
    app = QApplication.instance() or QApplication(sys.argv)
    try:
        from widgets import get_kcd_app_icon
    except ImportError:
        from desktop.widgets import get_kcd_app_icon
    q_icon = get_kcd_app_icon()
    if not q_icon.isNull():
        app.setWindowIcon(q_icon)
    win = InstallerWizard(_bundle_dir())
    if not q_icon.isNull():
        win.setWindowIcon(q_icon)
    win.show()
    return app.exec()
