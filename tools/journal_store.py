#!/usr/bin/env python3
"""Phases P3, P4 & P5: SpeechEvent Store, Live SpeakLog Ingestion, Conversation Grouper,
LanguageRegistry, and Vocabulary / Export Manager for KCD2 Language Journal.

Guarantees:
1. Never loses unclassified events (`source_kind='unknown'` / `speaker_unresolved=True`).
2. Atomic write-then-replace persistence (`os.replace`) with `.bak` backup before overwrite.
3. Honest conversation grouping with explicit `grouping_confidence`: `'confirmed' | 'inferred' | 'unknown'`.
4. LanguageRegistry separating text PAK availability, voice PAK availability, and line-level OGG status.
5. Vocabulary / Dictionary persistence with study statuses (`new`, `learning`, `learned`), A-B loop ranges,
   and local JSON/TXT export without copying copyrighted game `.ogg` resources.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
GAME_DEFAULT = Path(r"D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2")
SFW_LOG_DEFAULT = GAME_DEFAULT / "Bin" / "Win64MasterMasterSteamPGO" / "KCD2_SoundFramework.log"
SEED_ENRICHED = ROOT / "logs" / "capture_first_enriched.jsonl"


def get_runtime_storage_dir() -> Path:
    env_dir = os.environ.get("KCDLJ_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app) / "KCD2LanguageJournal"
    return ROOT / "storage"


STORAGE_DIR = get_runtime_storage_dir()
HISTORY_PATH = STORAGE_DIR / "journal_history.jsonl"
VOCAB_PATH = STORAGE_DIR / "vocabulary.json"
EXPORT_DIR = STORAGE_DIR / "exports"

SPEAKLOG_RE = re.compile(
    r"SpeakLog:\s+(?P<path>.*?)\s+key\s+'(?P<key>[^']*)'\s+volume\s+'(?P<volume>[^']*)'\s+"
    r"\(speaker\s+(?P<address>[^,)]*)(?P<worker>,\s*worker thread)?\)"
)

ALL_16_LANGS = [
    ("ru", "RU", "Russian", "Русский", "none_official"),
    ("cs", "CS", "Czech", "Čeština", "official_voice"),
    ("en", "EN", "English", "English", "official_voice"),
    ("pl", "PL", "Polish", "Polski", "none_official"),
    ("fr", "FR", "French", "Français", "steam_depot_available"),
    ("de", "DE", "German", "Deutsch", "steam_depot_available"),
    ("ja", "JA", "Japanese", "日本語", "steam_depot_available"),
    ("it", "IT", "Italian", "Italiano", "none_official"),
    ("es", "ES", "Spanish", "Español", "steam_depot_available"),
    ("pt", "PT", "Portuguese", "Português", "none_official"),
    ("uk", "UK", "Ukrainian", "Українська", "none_official"),
    ("tr", "TR", "Turkish", "Türkçe", "none_official"),
    ("vi", "VI", "Vietnamese", "Tiếng Việt", "none_official"),
    ("ko", "KO", "Korean", "한국어", "none_official"),
    ("zhs", "ZH-S", "Chineses", "简体中文", "none_official"),
    ("zht", "ZH-T", "Chineset", "繁體中文", "none_official"),
]

VOICE_DLC_APPIDS = {
    "fr": 3372780,
    "de": 3372790,
    "ja": 3372800,
    "es": 3372810,
}

VOICE_DEPOT_IDS = {
    "fr": 1771307,
    "de": 1771308,
    "ja": 1771309,
    "es": 3118101,
}

VOICE_LANG_FOLDERS = {
    "cs": "czech",
    "en": "english",
    "fr": "french",
    "de": "german",
    "ja": "japanese",
    "es": "spanish",
}


def find_steam_content_root(game_dir: Path = GAME_DEFAULT) -> Path:
    """Locate Steam's steamapps/content/app_1771300 directory."""
    try:
        acf_path = Path(game_dir).resolve().parents[1] / "appmanifest_1771300.acf"
        if acf_path.is_file():
            txt = acf_path.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"LauncherPath"\s+"([^"]+)"', txt)
            if m:
                steam_exe = Path(m.group(1).replace("\\\\", "\\"))
                return steam_exe.parent / "steamapps" / "content" / "app_1771300"
    except (OSError, IndexError):
        pass
    try:
        from steam_launch import find_steam_path
        sp = find_steam_path()
        if sp is not None:
            return sp / "steamapps" / "content" / "app_1771300"
    except Exception:
        pass
    return Path(r"C:\Program Files (x86)\Steam\steamapps\content\app_1771300")


def _sorted_attribute_xmls(profiles_dir: Path) -> list[Path]:
    """Return profile attributes.xml paths ordered newest-modified first."""
    seen: set[Path] = set()
    paths: list[Path] = []
    for cand in [profiles_dir / "default" / "attributes.xml", *sorted(profiles_dir.glob("*/attributes.xml"))]:
        try:
            key = cand.resolve()
        except OSError:
            key = cand
        if key not in seen and cand.is_file():
            seen.add(key)
            paths.append(cand)

    def _sort_key(p: Path) -> tuple[float, int]:
        try:
            mt = p.stat().st_mtime
        except OSError:
            mt = 0.0
        return (mt, 1 if p.parent.name.lower() == "default" else 0)

    return sorted(paths, key=_sort_key, reverse=True)


def get_active_game_voice_lang(game_dir: Path = GAME_DEFAULT) -> str:
    """Read active in-game voice language (g_languageAudio in attributes.xml) or Steam appmanifest."""
    reverse_map = {v: k for k, v in VOICE_LANG_FOLDERS.items()}
    is_real_game_dir = (Path(game_dir) / "Bin" / "Win64MasterMasterSteamPGO" / "KingdomCome.exe").is_file()
    if is_real_game_dir:
        profiles_dir = Path.home() / "Saved Games" / "kingdomcome2" / "profiles"
        if profiles_dir.is_dir():
            for attr_path in _sorted_attribute_xmls(profiles_dir):
                try:
                    xml_txt = attr_path.read_text(encoding="utf-8", errors="replace")
                    m = re.search(r'name="g_languageAudio"\s+value="([a-zA-Z]+)"', xml_txt)
                    if m:
                        raw_audio = m.group(1).strip().lower()
                        if raw_audio in reverse_map:
                            return reverse_map[raw_audio]
                except OSError:
                    pass
    try:
        acf_path = Path(game_dir).resolve().parents[1] / "appmanifest_1771300.acf"
        if acf_path.is_file():
            txt = acf_path.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"language"\s+"([a-zA-Z]+)"', txt)
            if m:
                raw_lang = m.group(1).strip().lower()
                if raw_lang in reverse_map:
                    return reverse_map[raw_lang]
    except (OSError, IndexError):
        pass
    return "en"


def get_active_game_text_lang(game_dir: Path = GAME_DEFAULT) -> str:
    """Detect active KCD2 interface/text language from attributes.xml, Steam appmanifest, or user.cfg."""
    name_to_code = {row[2].strip().lower(): row[0] for row in ALL_16_LANGS}
    name_to_code.update({
        "schinese": "zhs",
        "tchinese": "zht",
        "chinese": "zhs",
        "latam": "es",
        "brazilian": "pt",
    })
    profiles_dir = Path.home() / "Saved Games" / "kingdomcome2" / "profiles"
    if profiles_dir.is_dir():
        for attr_path in _sorted_attribute_xmls(profiles_dir):
            try:
                xml_txt = attr_path.read_text(encoding="utf-8", errors="replace")
                m = re.search(r'name="g_language"\s+value="([a-zA-Z_-]+)"', xml_txt)
                if m:
                    code = name_to_code.get(m.group(1).strip().lower())
                    if code:
                        return code
            except OSError:
                pass
    user_cfg = Path(game_dir) / "user.cfg"
    if user_cfg.is_file():
        try:
            cfg_txt = user_cfg.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^\s*g_language\s*=\s*([a-zA-Z_-]+)", cfg_txt, flags=re.M)
            if m:
                code = name_to_code.get(m.group(1).strip().lower())
                if code:
                    return code
        except OSError:
            pass
    try:
        acf_path = Path(game_dir).resolve().parents[1] / "appmanifest_1771300.acf"
        if acf_path.is_file():
            txt = acf_path.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"language"\s+"([a-zA-Z_-]+)"', txt)
            if m:
                code = name_to_code.get(m.group(1).strip().lower())
                if code:
                    return code
    except (OSError, IndexError):
        pass
    return "en"


VOICE_OPS_LOG = STORAGE_DIR / "voice_ops.jsonl"


def _log_voice_op(record: dict) -> None:
    """Append a machine-readable voice operation audit entry to storage/voice_ops.jsonl."""
    try:
        log_path = get_runtime_storage_dir() / "voice_ops.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **record}
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _is_game_process_running() -> bool | None:
    """Return True if KingdomCome.exe is running, False if confirmed absent, None if uncertain (fail-closed)."""
    if os.name != "nt":
        return False
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq KingdomCome.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=False,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode != 0 or res.stdout is None:
            return None
        out_txt = res.stdout.decode("utf-8", errors="replace")
        return "kingdomcome.exe" in out_txt.lower()
    except (OSError, subprocess.SubprocessError):
        return None


def _is_steam_download_active(game_dir: Path, depot_dir: Path | None = None) -> bool:
    """Return True if Steam appears to be actively downloading/staging KCD2 (app 1771300)."""
    try:
        gdir = Path(game_dir).resolve()
        steamapps = gdir.parent.parent
        dl_dir = steamapps / "downloading" / "1771300"
        if dl_dir.is_dir():
            now = time.time()
            for p in dl_dir.rglob("*"):
                if p.is_file() and (now - p.stat().st_mtime) < 120:
                    return True
        if depot_dir is not None and depot_dir.is_dir():
            for p in depot_dir.rglob("*"):
                if p.is_file():
                    try:
                        with p.open("r+b"):
                            pass
                    except OSError:
                        return True
    except OSError:
        return True
    return False


def _collect_voice_targets(lang_code: str, game_dir: Path) -> tuple[list[Path], list[str]]:
    """Build strict allowlisted file paths inside Localization/ and Data/Facials/ for lang_code."""
    voice_name = VOICE_LANG_FOLDERS[lang_code]
    gdir = Path(game_dir).resolve()
    loc_dir = (gdir / "Localization").resolve()
    facials_dir = (gdir / "Data" / "Facials").resolve()
    raw_targets: list[Path] = []
    dirs: list[str] = []
    if loc_dir.is_dir():
        dirs.append(str(loc_dir))
        raw_targets.extend(sorted(loc_dir.glob(f"{voice_name}-part*.pak")))
        ipl = loc_dir / f"IPL_{voice_name}.pak"
        if ipl.is_file():
            raw_targets.append(ipl)
    if facials_dir.is_dir():
        f_paks = sorted(facials_dir.glob(f"Facials_{voice_name}*.pak"))
        if f_paks:
            dirs.append(str(facials_dir))
            raw_targets.extend(f_paks)

    safe_targets: list[Path] = []
    for p in raw_targets:
        rp = p.resolve()
        if rp.is_relative_to(loc_dir) or rp.is_relative_to(facials_dir):
            safe_targets.append(rp)
    return safe_targets, dirs


def remove_voice_pack(
    lang_code: str,
    game_dir: Path = GAME_DEFAULT,
    dry_run: bool = False,
    confirm: bool = True,
    check_game_running: bool = True,
) -> dict:
    """Safely remove an installed non-primary voice pack with allowlist, lock/game checks, dry-run, and audit log."""
    if lang_code not in VOICE_LANG_FOLDERS:
        return {"ok": False, "reason": f"unsupported_language:{lang_code}", "removed": [], "remaining": []}
    active_lang = get_active_game_voice_lang(game_dir)
    if lang_code == active_lang:
        return {"ok": False, "reason": "cannot_remove_active_game_language", "active": active_lang, "removed": [], "remaining": []}
    status = get_voice_pack_status(game_dir)
    lang_st = status.get(lang_code, {})
    installed_langs = [k for k, v in status.items() if v.get("installed")]
    if not lang_st.get("installed") and lang_st.get("pak_count", 0) == 0:
        return {"ok": False, "reason": "not_installed", "removed": [], "remaining": []}
    if lang_code in installed_langs and len(installed_langs) <= 1:
        return {"ok": False, "reason": "cannot_remove_last_voice_pack", "removed": [], "remaining": []}

    targets, dirs = _collect_voice_targets(lang_code, Path(game_dir))
    files_info = [{"name": p.name, "path": str(p), "bytes": p.stat().st_size} for p in targets if p.is_file()]
    total_bytes = sum(f["bytes"] for f in files_info)
    plan = {
        "lang": lang_code,
        "files": files_info,
        "file_count": len(files_info),
        "total_bytes": total_bytes,
        "total_gib": round(total_bytes / (1024 ** 3), 2),
        "dirs": dirs,
        "warning": "Physical deletion permanently frees disk space; restoring requires re-downloading via Steam.",
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "reason": "dry_run_plan", **plan, "removed": [], "remaining": [f["name"] for f in files_info]}

    if not confirm:
        return {"ok": False, "reason": "confirmation_required", **plan, "removed": [], "remaining": [f["name"] for f in files_info]}

    if check_game_running:
        running_state = _is_game_process_running()
        if running_state is not False:
            reason = "game_running_locked" if running_state is True else "game_process_check_uncertain"
            _log_voice_op({"op": "remove_voice_pack", "lang": lang_code, "game_dir": str(game_dir), "ok": False, "reason": reason})
            return {"ok": False, "reason": reason, **plan, "removed": [], "remaining": [f["name"] for f in files_info]}
    if _is_steam_download_active(Path(game_dir)):
        _log_voice_op({"op": "remove_voice_pack", "lang": lang_code, "game_dir": str(game_dir), "ok": False, "reason": "steam_download_active"})
        return {"ok": False, "reason": "steam_download_active", **plan, "removed": [], "remaining": [f["name"] for f in files_info]}

    for p in targets:
        try:
            with p.open("r+b"):
                pass
        except OSError as exc:
            _log_voice_op({"op": "remove_voice_pack", "lang": lang_code, "ok": False, "reason": f"file_in_use:{p.name}"})
            return {"ok": False, "reason": f"file_in_use:{p.name}:{exc}", **plan, "removed": [], "remaining": [f["name"] for f in files_info]}

    removed: list[str] = []
    failed: list[dict] = []
    for p in targets:
        try:
            p.unlink()
            removed.append(p.name)
        except OSError as exc:
            failed.append({"name": p.name, "error": str(exc)})

    remaining = [p.name for p in targets if p.is_file()]
    ok = len(failed) == 0 and len(remaining) == 0
    reason = "removed" if ok else f"partial_unlink_failed:{failed[0]['name']}"
    _log_voice_op({
        "op": "remove_voice_pack",
        "lang": lang_code,
        "ok": ok,
        "reason": reason,
        "removed": removed,
        "failed": failed,
        "remaining": remaining,
        "freed_bytes": total_bytes if ok else 0,
    })
    return {"ok": ok, "reason": reason, **plan, "removed": removed, "failed": failed, "remaining": remaining}


def _all_valid_zips(paks: list[Path]) -> bool:
    """Return True if every .pak in paks is unlocked and a non-empty valid ZIP container."""
    for pak_src in paks:
        if not pak_src.is_file() or pak_src.stat().st_size <= 0:
            return False
        try:
            with pak_src.open("r+b"):
                pass
            with zipfile.ZipFile(pak_src) as zf:
                if not zf.infolist():
                    return False
        except (OSError, zipfile.BadZipFile):
            return False
    return True


def detect_ready_steam_depots(
    game_dir: Path = GAME_DEFAULT,
    content_root: Path | None = None,
) -> list[dict]:
    """Read-only scan for completed Steam download_depot voice folders ready for transactional import."""
    root = Path(content_root) if content_root is not None else find_steam_content_root(game_dir)
    if not root.is_dir():
        return []
    loc_dst = Path(game_dir) / "Localization"
    ready: list[dict] = []
    for lang_code, depot_id in VOICE_DEPOT_IDS.items():
        depot_dir = root / f"depot_{depot_id}"
        if not depot_dir.is_dir():
            continue
        voice_name = VOICE_LANG_FOLDERS[lang_code]
        depot_loc = depot_dir / "Localization"
        depot_facials = depot_dir / "Data" / "Facials"
        paks = sorted(depot_loc.glob("*.pak")) if depot_loc.is_dir() else []
        facial_paks = sorted(depot_facials.glob("*.pak")) if depot_facials.is_dir() else []
        if paks:
            has_ipl = any(p.name.lower() == f"ipl_{voice_name}.pak" for p in paks)
            has_part0 = any(p.name.lower() == f"{voice_name}-part0.pak" for p in paks)
            if not (has_ipl and has_part0):
                continue
            if not _all_valid_zips(paks) or (facial_paks and not _all_valid_zips(facial_paks)):
                continue
        elif facial_paks and (loc_dst / f"IPL_{voice_name}.pak").is_file():
            if not _all_valid_zips(facial_paks):
                continue
        else:
            continue
        total_bytes = sum(p.stat().st_size for p in paks + facial_paks)
        ready.append({
            "lang": lang_code,
            "depot_id": depot_id,
            "pak_count": len(paks) + len(facial_paks),
            "total_gib": round(total_bytes / (1024 ** 3), 2),
        })
    return ready


def import_steam_content_depots(
    game_dir: Path = GAME_DEFAULT,
    content_root: Path | None = None,
    lang_code: str | None = None,
) -> list[str]:
    """Transactionally move completed Steam download_depot Localization & Data/Facials .pak files into game_dir.

    Validates ZIP integrity and rolls back moved files on partial failure; logs to storage/voice_ops.jsonl.
    """
    root = Path(content_root) if content_root is not None else find_steam_content_root(game_dir)
    if not root.is_dir():
        return []
    loc_dst = Path(game_dir) / "Localization"
    loc_dst.mkdir(parents=True, exist_ok=True)
    facials_dst = Path(game_dir) / "Data" / "Facials"
    moved: list[str] = []
    for cur_lang, depot_id in VOICE_DEPOT_IDS.items():
        if lang_code is not None and cur_lang != lang_code:
            continue
        depot_dir = root / f"depot_{depot_id}"
        if not depot_dir.is_dir():
            continue
        voice_name = VOICE_LANG_FOLDERS[cur_lang]
        depot_loc = depot_dir / "Localization"
        depot_facials = depot_dir / "Data" / "Facials"
        paks = sorted(depot_loc.glob("*.pak")) if depot_loc.is_dir() else []
        facial_paks = sorted(depot_facials.glob("*.pak")) if depot_facials.is_dir() else []

        if paks:
            has_ipl = any(p.name.lower() == f"ipl_{voice_name}.pak" for p in paks)
            has_part0 = any(p.name.lower() == f"{voice_name}-part0.pak" for p in paks)
            if not (has_ipl and has_part0):
                continue
            if not _all_valid_zips(paks) or (facial_paks and not _all_valid_zips(facial_paks)):
                continue
        elif facial_paks and (loc_dst / f"IPL_{voice_name}.pak").is_file():
            if not _all_valid_zips(facial_paks):
                continue
        else:
            continue

        tx_pairs: list[tuple[Path, Path]] = [(p, loc_dst / p.name) for p in paks]
        if facial_paks:
            facials_dst.mkdir(parents=True, exist_ok=True)
            tx_pairs.extend((p, facials_dst / p.name) for p in facial_paks)

        completed_pairs: list[tuple[Path, Path]] = []
        try:
            for src_p, dst_p in tx_pairs:
                shutil.move(str(src_p), str(dst_p))
                completed_pairs.append((src_p, dst_p))
            moved.extend(dst_p.name for _, dst_p in completed_pairs)
            _log_voice_op({"op": "import_steam_depot", "lang": cur_lang, "depot_id": depot_id, "ok": True, "moved": [d.name for _, d in completed_pairs]})
        except OSError as exc:
            for src_p, dst_p in reversed(completed_pairs):
                if dst_p.is_file():
                    try:
                        shutil.move(str(dst_p), str(src_p))
                    except OSError:
                        pass
            _log_voice_op({"op": "import_steam_depot", "lang": cur_lang, "depot_id": depot_id, "ok": False, "error": str(exc)})
            continue

        for sub in (depot_facials, depot_dir / "Data", depot_loc, depot_dir):
            try:
                if sub.is_dir() and not any(sub.iterdir()):
                    sub.rmdir()
            except OSError:
                pass
    return moved


VOICE_DEPOT_EXPECTED_GIB: dict[str, float] = {
    "fr": 10.5,
    "de": 11.5,
    "ja": 11.0,
    "es": 11.0,
}


def get_depot_download_progress(
    game_dir: Path = GAME_DEFAULT,
    content_root: Path | None = None,
    expected_bytes: int | None = None,
) -> list[dict]:
    """Return active Steam download_depot byte/percent progress for voice depots."""
    root = Path(content_root) if content_root is not None else find_steam_content_root(game_dir)
    if not root.is_dir():
        return []
    out: list[dict] = []
    loc_dst = Path(game_dir) / "Localization"
    for lang_code, depot_id in VOICE_DEPOT_IDS.items():
        depot_dir = root / f"depot_{depot_id}"
        if not depot_dir.is_dir():
            continue
        voice_name = VOICE_LANG_FOLDERS[lang_code]
        depot_loc = depot_dir / "Localization"
        has_loc_paks = depot_loc.is_dir() and any(depot_loc.glob("*.pak"))
        if not has_loc_paks and (loc_dst / f"IPL_{voice_name}.pak").is_file():
            # Voice localization is already moved; leftover files (e.g. Data/Facials) are not an active download.
            continue
        cur_bytes = sum(p.stat().st_size for p in depot_dir.rglob("*") if p.is_file())
        if cur_bytes <= 0:
            continue
        base_expected = (
            expected_bytes
            if expected_bytes is not None
            else int(VOICE_DEPOT_EXPECTED_GIB.get(lang_code, 11.0) * (1024 ** 3))
        )
        eff_expected = max(1, base_expected)
        if cur_bytes >= eff_expected:
            eff_expected = int(cur_bytes * 1.05)
        pct = min(99.9, round((cur_bytes / eff_expected) * 100.0, 1))
        out.append(
            {
                "lang": lang_code,
                "depot_id": depot_id,
                "bytes": cur_bytes,
                "gib": round(cur_bytes / (1024 ** 3), 2),
                "expected_gib": round(eff_expected / (1024 ** 3), 2),
                "pct": pct,
            }
        )
    return out


APP_AUDIO_CACHE_DIR = STORAGE_DIR / "audio_cache"


def clear_app_audio_cache(
    cache_dir: Path | None = None,
    dry_run: bool = False,
) -> dict:
    """Clear ONLY Language Journal's own temporary audio cache; never touches game PAKs or Steam depots."""
    cdir = Path(cache_dir) if cache_dir is not None else (get_runtime_storage_dir() / "audio_cache")
    if not cdir.is_dir():
        return {"ok": True, "dry_run": dry_run, "removed_files": 0, "freed_bytes": 0, "path": str(cdir)}
    files = [p for p in cdir.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)
    if dry_run:
        return {"ok": True, "dry_run": True, "removed_files": len(files), "freed_bytes": total_bytes, "path": str(cdir)}
    removed = 0
    for p in files:
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    _log_voice_op({"op": "clear_app_audio_cache", "ok": True, "removed_files": removed, "freed_bytes": total_bytes})
    return {"ok": True, "dry_run": False, "removed_files": removed, "freed_bytes": total_bytes, "path": str(cdir)}


def clear_steam_depot_cache(
    lang_code: str | None = None,
    game_dir: Path = GAME_DEFAULT,
    content_root: Path | None = None,
    dry_run: bool = False,
    confirm: bool = False,
) -> dict:
    """Remove partial/cached Steam download_depot folder for ONE explicitly specified language."""
    if not lang_code or lang_code not in VOICE_DEPOT_IDS:
        return {"ok": False, "reason": "single_language_required", "cleared": []}
    root = Path(content_root) if content_root is not None else find_steam_content_root(game_dir)
    depot_id = VOICE_DEPOT_IDS[lang_code]
    depot_dir = (root / f"depot_{depot_id}").resolve()
    if not depot_dir.is_dir() or not depot_dir.is_relative_to(root.resolve()):
        return {"ok": True, "reason": "not_present", "lang": lang_code, "depot_id": depot_id, "cleared": []}
    total_bytes = sum(p.stat().st_size for p in depot_dir.rglob("*") if p.is_file())
    if dry_run:
        return {"ok": True, "dry_run": True, "lang": lang_code, "depot_id": depot_id, "bytes": total_bytes, "path": str(depot_dir)}
    if not confirm:
        return {"ok": False, "reason": "confirmation_required", "lang": lang_code, "depot_id": depot_id, "bytes": total_bytes, "path": str(depot_dir), "cleared": []}
    if _is_steam_download_active(Path(game_dir), depot_dir=depot_dir):
        _log_voice_op({"op": "clear_steam_depot_cache", "lang": lang_code, "depot_id": depot_id, "ok": False, "reason": "steam_download_active"})
        return {"ok": False, "reason": "steam_download_active", "lang": lang_code, "depot_id": depot_id, "cleared": []}
    try:
        shutil.rmtree(depot_dir)
        _log_voice_op({"op": "clear_steam_depot_cache", "lang": lang_code, "depot_id": depot_id, "ok": True, "freed_bytes": total_bytes})
        return {"ok": True, "reason": "cleared", "lang": lang_code, "depot_id": depot_id, "freed_bytes": total_bytes, "cleared": [depot_id]}
    except OSError as exc:
        _log_voice_op({"op": "clear_steam_depot_cache", "lang": lang_code, "depot_id": depot_id, "ok": False, "error": str(exc)})
        return {"ok": False, "reason": f"rmtree_failed:{exc}", "lang": lang_code, "depot_id": depot_id, "cleared": []}


def get_voice_pack_status(game_dir: Path = GAME_DEFAULT) -> dict[str, dict]:
    """Inspect Localization/ and Data/Facials/ for complete/partial/missing official voice PAKs."""
    loc_dir = Path(game_dir) / "Localization"
    facials_dir = Path(game_dir) / "Data" / "Facials"
    status: dict[str, dict] = {}
    for code, lang_name in VOICE_LANG_FOLDERS.items():
        paks: list[Path] = []
        has_part0 = False
        has_ipl = False
        if loc_dir.is_dir():
            paks = sorted(loc_dir.glob(f"{lang_name}-part*.pak"))
            has_part0 = any(p.name.lower() == f"{lang_name}-part0.pak" for p in paks)
            ipl = loc_dir / f"IPL_{lang_name}.pak"
            if ipl.is_file():
                has_ipl = True
                paks.append(ipl)
        facial_paks = sorted(facials_dir.glob(f"Facials_{lang_name}*.pak")) if facials_dir.is_dir() else []
        total_bytes = sum(p.stat().st_size for p in paks if p.is_file())
        facial_bytes = sum(p.stat().st_size for p in facial_paks if p.is_file())
        if has_ipl and has_part0:
            v_status = "installed"
        elif len(paks) > 0:
            v_status = "partial"
        else:
            v_status = "missing"
        status[code] = {
            "code": code,
            "voice_name": lang_name,
            "status": v_status,
            "installed": v_status == "installed",
            "pak_count": len(paks),
            "facials_count": len(facial_paks),
            "total_gib": round(total_bytes / (1024 ** 3), 2),
            "facials_gib": round(facial_bytes / (1024 ** 3), 2),
            "dlc_appid": VOICE_DLC_APPIDS.get(code),
        }
    return status


def copy_text_to_windows_clipboard(text: str) -> bool:
    """Copy Unicode text to the Windows clipboard via Win32 CF_UNICODETEXT."""
    if os.name != "nt":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = ctypes.c_int
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int

    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    encoded = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\x00\x00"
    hglob = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
    if not hglob:
        return False
    ptr = kernel32.GlobalLock(hglob)
    if not ptr:
        kernel32.GlobalFree(hglob)
        return False
    try:
        ctypes.memmove(ptr, encoded, len(encoded))
    finally:
        kernel32.GlobalUnlock(hglob)

    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        kernel32.GlobalFree(hglob)
        return False
    try:
        user32.EmptyClipboard()
        res = user32.SetClipboardData(CF_UNICODETEXT, hglob)
        if not res:
            kernel32.GlobalFree(hglob)
            return False
        # Clipboard owns hglob on success; do not free it.
        return True
    finally:
        user32.CloseClipboard()


def atomic_write_text(target: Path, content: str) -> None:
    """Write content to a temporary file and atomically replace target, preserving a .bak copy."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(target.suffix + ".tmp")
    bak_path = target.with_suffix(target.suffix + ".bak")
    tmp_path.write_text(content, encoding="utf-8", newline="\n")
    if target.is_file():
        shutil.copy2(target, bak_path)
    os.replace(tmp_path, target)


def parse_world_datetime(log_prefix: str) -> str:
    """Extract 'DD.MM.YYYY HH:MM:SS' from '[2026-11-21 04:33:37.187] [INFO   ] ::'."""
    if "[" in log_prefix and "]" in log_prefix:
        inner = log_prefix.split("[", 1)[1].split("]", 1)[0].strip()
        parts = inner.split(" ")
        if len(parts) >= 2:
            ymd = parts[0].split("-")
            hms = parts[1].split(".")[0]
            if len(ymd) == 3:
                return f"{ymd[2]}.{ymd[1]}.{ymd[0]} {hms}"
    return time.strftime("%d.%m.%Y %H:%M:%S")


def _extract_voice_actor_prefix(voice_path: str | None, text_key: str | None) -> str:
    """Extract the 4-char voice actor prefix (e.g. 'tmck', 'amil') from a voice_path."""
    vp = (voice_path or "").strip().replace("\\", "/")
    tk = (text_key or "").strip().lower()
    if not vp or not tk:
        return ""
    fn = vp.rsplit("/", 1)[-1].lower()
    if fn.endswith(".ogg"):
        fn = fn[:-4]
    if fn.endswith("_" + tk) and len(fn) > len(tk) + 1:
        pref = fn[: len(fn) - len(tk) - 1]
        if 3 <= len(pref) <= 6 and pref.isalnum():
            return pref
    return ""


def _key_speaker_tokens(text_key: str | None) -> tuple[str, ...]:
    """Return candidate speaker-slot tokens (first two underscore segments) from text_key."""
    tk = (text_key or "").strip().lower()
    if not tk:
        return ()
    parts = [p for p in tk.split("_") if p]
    return tuple(parts[:2])


SPEAKER_PATTERNS: tuple[tuple[tuple[str, ...], str, tuple[str, str, str, str], str], ...] = (
    (("henry", "jindr", "jindrich"), "protagonist", ("Генри (Герой)", "Henry (Hero)", "Jindřich (Hrdina)", "Henryk (Bohater)"), "hero_self"),
    (("cert",), "npc", ("Сухой Чёрт (NPC)", "Dry Devil (NPC)", "Suchý Čert (NPC)", "Suchy Diabeł (NPC)"), "conversation"),
    (("ptac",), "npc", ("Ян Птачек (NPC)", "Hans Capon (NPC)", "Jan Ptáček (NPC)", "Jan Ptaszek (NPC)"), "conversation"),
    (("musa",), "npc", ("Муса (NPC)", "Musa (NPC)", "Musa (NPC)", "Musa (NPC)"), "conversation"),
    (("zizk",), "npc", ("Ян Жижка (NPC)", "Jan Žižka (NPC)", "Jan Žižka (NPC)", "Jan Žižka (NPC)"), "conversation"),
    (("racek", "radzig"), "npc", ("Радциг Кобыла (NPC)", "Radzig Kobyla (NPC)", "Racek Kobyla (NPC)", "Racek Kobyła (NPC)"), "conversation"),
    (("hanus",), "npc", ("Гануш (NPC)", "Hanush (NPC)", "Hanuš (NPC)", "Hanusz (NPC)"), "conversation"),
    (("kater", "kath"), "npc", ("Катерина (NPC)", "Katherine (NPC)", "Kateřina (NPC)", "Katarzyna (NPC)"), "conversation"),
    (("terez", "theres"), "npc", ("Тереза (NPC)", "Theresa (NPC)", "Tereza (NPC)", "Teresa (NPC)"), "conversation"),
    (("godwin", "bohus"), "npc", ("Отец Богута (NPC)", "Father Godwin (NPC)", "Otec Bohuta (NPC)", "Ojciec Boguta (NPC)"), "conversation"),
    (("bergow",), "npc", ("Отто фон Бергов (NPC)", "Otto von Bergow (NPC)", "Ota z Bergova (NPC)", "Otto von Bergow (NPC)"), "conversation"),
    (("rosa",), "npc", ("Роза (NPC)", "Rosa (NPC)", "Rosa (NPC)", "Rosa (NPC)"), "conversation"),
    (("kubyen", "kubijen"), "npc", ("Кубьенка (NPC)", "Kubyenka (NPC)", "Kuběnka (NPC)", "Kubienka (NPC)"), "conversation"),
    (("menhart", "menh"), "npc", ("Менхард из Франкфурта (NPC)", "Menhard von Frankfurt (NPC)", "Menhart z Frankfurtu (NPC)", "Menhard z Frankfurtu (NPC)"), "conversation"),
    (("hlas", "hlasatel"), "ambient", ("Глашатай (NPC)", "Town crier (NPC)", "Hlasatel (NPC)", "Herold (NPC)"), "ambient_npc"),
    (("sousedsky",), "ambient", ("Сосед (NPC)", "Neighbour (NPC)", "Soused (NPC)", "Sąsiad (NPC)"), "ambient_npc"),
    (("uctivy",), "ambient", ("Горожанин (NPC)", "Townsman (NPC)", "Měšťan (NPC)", "Mieszczanin (NPC)"), "ambient_npc"),
    (("pozdrav",), "ambient", ("Прохожий (NPC)", "Passerby (NPC)", "Kolemjdoucí (NPC)", "Przechzień (NPC)"), "ambient_npc"),
    (("kost",), "ambient", ("Игрок в кости (NPC)", "Dice Player (NPC)", "Hráč v kostky (NPC)", "Gracz w kości (NPC)"), "quick_interaction"),
    (("straz", "guard"), "npc", ("Стражник (NPC)", "Guard (NPC)", "Strážný (NPC)", "Strażnik (NPC)"), "conversation"),
    (("vorech", "mutt"), "npc", ("Барбос (Собака)", "Mutt (Dog)", "Vořech (Pes)", "Orzech (Pies)"), "quick_interaction"),
    (("pra",), "ambient", ("Узник у столба (NPC)", "Pillory Prisoner (NPC)", "Vězeň u pranýře (NPC)", "Więzień przy pręgierzu (NPC)"), "ambient_npc"),
)


def classify_speech_event(
    voice_path: str | None,
    text_key: str | None,
    speaker_address: str | None = None,
) -> dict:
    """Classify a raw SpeakLog event with provenance and without substring-hero misattribution."""
    vp = (voice_path or "").strip()
    tk = (text_key or "").strip()
    vpl = vp.lower()
    tkl = tk.lower()

    if not vp and not tk:
        return {
            "role": "unknown",
            "source_kind": "unknown",
            "interaction_type": "unknown",
            "speaker_id": "unknown",
            "speaker_confidence": "ambiguous",
            "speaker_origin": "unknown",
            "voice_actor_prefix": "",
            "speaker_unresolved": True,
            "grouping_confidence": "unknown",
            "scene_group": "unclassified",
            "speaker_ru": "Неизвестный источник",
            "speaker_en": "Unknown Source",
            "speaker_cs": "Neznámý zdroj",
            "speaker_pl": "Nieznane źródło",
        }

    parts = [p for p in vp.replace("\\", "/").split("/") if p]
    # Last segment is the audio filename; use folder level (parts[3] if >=5, else parts[2] if >=4)
    scene_group = parts[3] if len(parts) >= 5 else (parts[2] if len(parts) >= 4 else "world")
    actor_prefix = _extract_voice_actor_prefix(vp, tk)
    spk_tokens = _key_speaker_tokens(tk)

    is_herald = tkl.startswith(("hlas_", "menh_menhart_z_")) or "hlasatel" in vpl or "pozdravy_a_rozlouceni_mezi_npc" in vpl
    is_pillory_bark = tkl.startswith("ph_k_")
    is_dialogue_greeting = (
        "pozdravy_na_zacatku_dialogu" in vpl
        or "greeting_npc" in vpl
        or tkl.startswith(("gree_", "pozd_henry_"))
    )
    is_rozh_dialogue = (not is_herald) and (not is_pillory_bark) and (
        "_rozh_" in vpl
        or "_rozh_" in tkl
        or tkl.startswith(("rozh_", "jimb_", "ph_j_"))
        or "/pranyr/" in vpl
        or is_dialogue_greeting
    )
    is_dog_command = "/dog/" in vpl and ("ovla_" in tkl or "vorech" in tkl)
    is_quick_ctx = (
        is_dog_command
        or tkl.startswith(("ovla_", "kost_", "merc_", "rozl_obchodnic", "jimb_", "pozd_jimbo_"))
        or any(tok in vpl for tok in ("minihry", "reakce_na_stav_hrace", "/haggle", "/repair", "/bath"))
    )
    is_open_world = is_herald or is_pillory_bark or (not is_rozh_dialogue) and any(
        tok in vpl
        for tok in (
            "open_world", "ambient", "bark", "crime", "combat",
            "random_events", "hlasatel", "crowd", "chatter", "reaction",
        )
    )

    # 1. Protagonist detection: tmck_ voice actor OR speaker-slot token (never arbitrary substring like _jindro_)
    is_protagonist = False
    spk_conf = "inferred"
    spk_origin = "key_hint"
    if actor_prefix == "tmck":
        is_protagonist = True
        spk_conf = "confirmed"
        spk_origin = "voice_actor_hint"
    elif (not actor_prefix) and any(tok in {"henry", "jindr", "jindrich"} for tok in spk_tokens):
        is_protagonist = True
        spk_conf = "inferred"
        spk_origin = "key_hint"

    if is_protagonist:
        if is_quick_ctx:
            src_kind = "quick_interaction"
            itype = "quick_interaction"
        elif "open_world" in vpl or "self" in vpl or "monolog" in vpl or "boj_a_zraneni" in vpl or "lore_dialog" in vpl:
            src_kind = "hero_self"
            itype = "hero_monologue"
        else:
            src_kind = "conversation"
            itype = "dialogue_speech"
        return {
            "role": "protagonist",
            "source_kind": src_kind,
            "interaction_type": itype,
            "speaker_id": "hero:henry",
            "speaker_confidence": spk_conf,
            "speaker_origin": spk_origin,
            "voice_actor_prefix": actor_prefix,
            "speaker_unresolved": False,
            "grouping_confidence": "key_matched",
            "scene_group": scene_group,
            "speaker_ru": "Генри (Герой)",
            "speaker_en": "Henry (Hero)",
            "speaker_cs": "Jindřich (Hrdina)",
            "speaker_pl": "Henryk (Bohater)",
        }

    # 2. Known NPC speaker-slot matching (skip protagonist pattern here!)
    for needles, role, names, default_kind in SPEAKER_PATTERNS[1:]:
        if any(tok.startswith(n) or tok == n for tok in spk_tokens for n in needles) or (
            role == "npc" and default_kind == "quick_interaction" and any(n in tkl for n in needles)
        ):
            if is_quick_ctx or default_kind == "quick_interaction":
                src_kind = "quick_interaction"
                itype = "quick_interaction"
            elif is_dialogue_greeting and default_kind == "ambient_npc":
                src_kind = "conversation"
                itype = "dialogue_speech"
            elif is_open_world and default_kind == "conversation":
                src_kind = "ambient_npc"
                itype = "ambient_speech"
            else:
                src_kind = default_kind
                itype = "dialogue_speech" if src_kind == "conversation" else "ambient_speech"
            return {
                "role": "npc" if (is_dialogue_greeting and role == "ambient") else role,
                "source_kind": src_kind,
                "interaction_type": itype,
                "speaker_id": f"npc:{needles[0]}",
                "speaker_confidence": "inferred",
                "speaker_origin": "key_hint",
                "voice_actor_prefix": actor_prefix,
                "speaker_unresolved": False,
                "grouping_confidence": "key_matched",
                "scene_group": scene_group,
                "speaker_ru": names[0],
                "speaker_en": names[1],
                "speaker_cs": names[2],
                "speaker_pl": names[3],
            }

    # 3. Quick open-world interactions (Ctrl with guard, dog, merchant, dice)
    if is_quick_ctx:
        toks = [p for p in tk.split("_") if len(p) >= 3]
        hint = toks[1] if len(toks) >= 2 and toks[1].isalpha() else ""
        addr_sfx = speaker_address[-4:].upper() if speaker_address and len(speaker_address) >= 4 else ""
        suffix = f" ({hint})" if hint else (f" #{addr_sfx}" if addr_sfx else "")
        return {
            "role": "npc",
            "source_kind": "quick_interaction",
            "interaction_type": "quick_interaction",
            "speaker_id": f"npc:{hint}" if hint else (f"addr:{addr_sfx}" if addr_sfx else "unknown"),
            "speaker_confidence": "inferred" if hint else "ambiguous",
            "speaker_origin": "key_hint" if hint else "unknown",
            "voice_actor_prefix": actor_prefix,
            "speaker_unresolved": not bool(hint),
            "grouping_confidence": "inferred",
            "scene_group": scene_group,
            "speaker_ru": f"NPC{suffix}",
            "speaker_en": f"Speaker{suffix} (NPC)",
            "speaker_cs": f"Mluvčí{suffix} (NPC)",
            "speaker_pl": f"Rozmówca{suffix} (NPC)",
        }

    if is_open_world:
        src_kind = "ambient_npc"
        tag = f" #{speaker_address[-4:].upper()}" if speaker_address and len(speaker_address) >= 4 else ""
        comb_lower = f"{vp} {tk}".lower()
        female_actors = {"sphe", "jand"}
        male_actors = {"aals", "aric", "bmcf", "ccla", "dbro", "dcol", "dzap", "gand", "ggud", "jbea", "jcom", "jpres", "lcar", "mbis", "pdea", "rris", "sbar"}
        # Role/profession tokens matching Russian KCD2 localization (text_ui_soul.xml)
        role_tokens = (
            ("kucharka", ("Кухарка", "Cook", "Kuchařka", "Kucharka")),
            ("hospodska", ("Корчемница", "Innkeeper", "Hospodská", "Karczmarka")),
            ("hospodsky", ("Корчмарь", "Innkeeper", "Hospodský", "Karczmarz")),
            ("obchodnik", ("Торговец", "Merchant", "Obchodník", "Kupiec")),
            ("vyvolavan", ("Зазывала", "Crier", "Vyvolávač", "Wywoływacz")),
            ("hlasatel", ("Глашатай", "Herald", "Hlasatel", "Herold")),
            ("strazny", ("Стражник", "Guard", "Strážný", "Strażnik")),
            ("rychtar", ("Рихтарж", "Bailiff", "Rychtář", "Wójt")),
            ("kovar", ("Кузнец", "Blacksmith", "Kovář", "Kowal")),
            ("mlynarka", ("Мельничиха", "Miller", "Mlynářka", "Młynarka")),
            ("mlynar", ("Мельник", "Miller", "Mlynář", "Młynarz")),
            ("lazebnice", ("Банщица", "Bathmaid", "Lazebnice", "Łaziebna")),
            ("pekar", ("Пекарь", "Baker", "Pekař", "Piekarz")),
            ("zakaznik", ("Посетитель", "Customer", "Zákazník", "Klient")),
            ("sedlak", ("Крестьянин", "Peasant", "Sedlák", "Chłop")),
            ("selka", ("Крестьянка", "Peasant", "Selka", "Chłopka")),
            ("mnich", ("Монах", "Monk", "Mnich", "Mnich")),
            ("knez", ("Священник", "Priest", "Kněz", "Ksiądz")),
        )
        matched_role = None
        for tok, labels in role_tokens:
            if f"_{tok}" in comb_lower or f"{tok}_" in comb_lower:
                matched_role = labels
                break
        if matched_role:
            ru_town, en_town, cs_town, pl_town = matched_role
        else:
            is_female = (actor_prefix in female_actors) or any(
                ft in comb_lower for ft in ("_zena", "zena_", "_baba", "_devka", "_divka", "_holka", "_pani")
            )
            is_male = (not is_female) and (
                (actor_prefix in male_actors) or any(mt in comb_lower for mt in ("_muz", "muz_"))
            )
            ru_town = "Горожанка" if is_female else ("Горожанин" if is_male else "Житель")
            en_town = "Townswoman" if is_female else ("Townsman" if is_male else "Resident")
            cs_town = "Měšťanka" if is_female else ("Měšťan" if is_male else "Obyvatel")
            pl_town = "Mieszczka" if is_female else ("Mieszczanin" if is_male else "Mieszkaniec")
        return {
            "role": "ambient",
            "source_kind": src_kind,
            "interaction_type": "ambient_speech",
            "speaker_id": f"addr:{speaker_address[-4:].upper()}" if speaker_address and len(speaker_address) >= 4 else "unknown",
            "speaker_confidence": "ambiguous",
            "speaker_origin": "unknown",
            "voice_actor_prefix": actor_prefix,
            "speaker_unresolved": True,
            "grouping_confidence": "inferred",
            "scene_group": scene_group,
            "speaker_ru": f"{ru_town}{tag} (Фон)",
            "speaker_en": f"{en_town}{tag} (Ambient)",
            "speaker_cs": f"{cs_town}{tag} (Okolí)",
            "speaker_pl": f"{pl_town}{tag} (Tło)",
        }

    # 4. Conversation fallback: extract speaker token or ephemeral address suffix
    toks = [p for p in tk.split("_") if len(p) >= 3]
    hint = toks[1] if len(toks) >= 2 and toks[1].isalpha() else ""
    addr_sfx = speaker_address[-4:].upper() if speaker_address and len(speaker_address) >= 4 else ""
    suffix = f" ({hint})" if hint else (f" #{addr_sfx}" if addr_sfx else "")
    return {
        "role": "npc",
        "source_kind": "conversation",
        "interaction_type": "dialogue_speech",
        "speaker_id": f"npc:{hint}" if hint else (f"addr:{addr_sfx}" if addr_sfx else "unknown"),
        "speaker_confidence": "inferred",
        "speaker_origin": "key_hint" if hint else "unknown",
        "voice_actor_prefix": actor_prefix,
        "speaker_unresolved": True,
        "grouping_confidence": "inferred",
        "scene_group": scene_group,
        "speaker_ru": f"NPC{suffix}",
        "speaker_en": f"Speaker{suffix} (NPC)",
        "speaker_cs": f"Mluvčí{suffix} (NPC)",
        "speaker_pl": f"Rozmówca{suffix} (NPC)",
    }


class LanguageRegistry:
    """Phase P4: Tracks text PAKs, voice PAKs, and line-level availability without conflating them."""

    def __init__(self, game_dir: Path = GAME_DEFAULT) -> None:
        self.game_dir = game_dir
        self.loc_dir = game_dir / "Localization"

    def inspect_all(self) -> list[dict]:
        out = []
        for code, short, xml_stem, native, voice_policy in ALL_16_LANGS:
            xml_pak = self.loc_dir / f"{xml_stem}_xml.pak"
            text_installed = xml_pak.is_file()
            text_bytes = xml_pak.stat().st_size if text_installed else 0

            voice_paks = sorted(self.loc_dir.glob(f"{xml_stem.lower()}-part*.pak")) + sorted(
                self.loc_dir.glob(f"IPL_{xml_stem.lower()}.pak")
            )
            voice_installed = len(voice_paks) >= 2
            voice_bytes = sum(p.stat().st_size for p in voice_paks)

            if voice_installed:
                voice_status = "installed"
            elif voice_policy == "none_official":
                voice_status = "not_supported_officially"
            else:
                voice_status = "not_installed_available_in_steam"

            out.append(
                {
                    "code": code,
                    "short": short,
                    "xml_stem": xml_stem,
                    "native": native,
                    "text_installed": text_installed,
                    "text_pak": xml_pak.name if text_installed else None,
                    "text_bytes": text_bytes,
                    "voice_installed": voice_installed,
                    "voice_status": voice_status,
                    "voice_pak_count": len(voice_paks),
                    "voice_bytes": voice_bytes,
                }
            )
        return out


class JournalStore:
    """Phases P3 & P5: Persistent SpeechEvent history, Conversation Grouper, and Vocabulary Manager."""

    def __init__(
        self,
        history_path: Path | None = None,
        vocab_path: Path | None = None,
        seed_path: Path | None = None,
        game_dir: Path | None = None,
        *,
        seed_default_vocab: bool = False,
    ) -> None:
        runtime_dir = get_runtime_storage_dir()
        self.history_path = Path(history_path) if history_path is not None else (runtime_dir / "journal_history.jsonl")
        self.vocab_path = Path(vocab_path) if vocab_path is not None else (runtime_dir / "vocabulary.json")
        self.seed_path = Path(seed_path) if seed_path is not None else None
        self.game_dir = Path(game_dir) if game_dir is not None else GAME_DEFAULT
        self.seed_default_vocab = bool(seed_default_vocab)
        self.events: list[dict] = []
        self.by_seq: dict[int, dict] = {}
        self.vocabulary: dict[str, dict] = {}
        self._seen_capture_uids: set[str] = set()
        self._partial_history = False
        self._load_or_seed()

    def _load_or_seed(self) -> None:
        if not self.history_path.is_file() and self.seed_path is not None and self.seed_path.is_file():
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.seed_path, self.history_path)

        if self.history_path.is_file():
            data = self.history_path.read_bytes()
            lines = data.splitlines()
            for index, line in enumerate(lines):
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except (ValueError, UnicodeError):
                    if index == len(lines) - 1 and not data.endswith(b"\n"):
                        self._partial_history = True
                        break
                    raise
                self._enrich_classification_in_place(ev)
                self.events.append(ev)
                seq = int(ev["sequence_in_log"])
                self.by_seq[seq] = ev
                if ev.get("event_uid"):
                    self._seen_capture_uids.add(ev["event_uid"])

        if self.vocab_path.is_file():
            try:
                self.vocabulary = json.loads(self.vocab_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.vocabulary = {}
        if self.seed_default_vocab and not self.vocabulary:
            # Explicit fixture-only vocabulary seeding (disabled by default for clean first run).
            for default_seq in (1, 4):
                if default_seq in self.by_seq:
                    self.save_to_vocabulary(default_seq, status="learning", ab_start_s=0.0, ab_end_s=0.0)

    def _enrich_classification_in_place(self, ev: dict) -> None:
        cls = classify_speech_event(
            ev.get("voice_path"),
            ev.get("text_key"),
            speaker_address=ev.get("speaker_address_ephemeral"),
        )
        for k, v in cls.items():
            ev.setdefault(k, v)
        ev.setdefault("world_datetime", parse_world_datetime(ev.get("log_prefix", "")))
        ev.setdefault("game_time", "Игра: н/д")

    def _propagate_speakers_by_address(self, target_events: list[dict] | None = None) -> None:
        """Propagate resolved speaker names ONLY within the same session and compatible voice actor."""
        resolved_by_key: dict[tuple[str, str], dict] = {}
        for ev in self.events:
            addr = ev.get("speaker_address_ephemeral")
            sid = str(ev.get("session_id") or "")
            if addr and not ev.get("speaker_unresolved", True):
                resolved_by_key[(sid, addr)] = ev
        for ev in (target_events if target_events is not None else self.events):
            addr = ev.get("speaker_address_ephemeral")
            sid = str(ev.get("session_id") or "")
            if not addr or not ev.get("speaker_unresolved", True):
                continue
            src = resolved_by_key.get((sid, addr))
            if not src:
                continue
            src_actor = str(src.get("voice_actor_prefix") or _extract_voice_actor_prefix(src.get("voice_path"), src.get("text_key")))
            ev_actor = str(ev.get("voice_actor_prefix") or _extract_voice_actor_prefix(ev.get("voice_path"), ev.get("text_key")))
            if src_actor and ev_actor and src_actor != ev_actor:
                continue
            if src.get("role") == "protagonist" and ev_actor and ev_actor != "tmck":
                continue
            for field in ("speaker_ru", "speaker_en", "speaker_cs", "speaker_pl", "role", "speaker_id"):
                if field in src:
                    ev[field] = src[field]
            ev["speaker_unresolved"] = False
            ev["speaker_origin"] = "address_same_session"
            ev["speaker_confidence"] = "inferred"
            ev["grouping_confidence"] = "address_propagated"

    def append_history(self, new_events: list[dict]) -> None:
        """Fast incremental append to history_path without rewriting multi-MB JSONL on every line."""
        if not new_events:
            return
        bak = self.history_path.with_name(self.history_path.name + ".bak")
        if self._partial_history or not self.history_path.is_file() or not bak.is_file():
            self.save_history()
            self._partial_history = False
            return
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        chunk = "".join(json.dumps(ev, ensure_ascii=False) + "\n" for ev in new_events)
        with self.history_path.open("a", encoding="utf-8") as fh:
            fh.write(chunk)

    def save_history(self) -> None:
        lines = "\n".join(json.dumps(ev, ensure_ascii=False) for ev in self.events) + ("\n" if self.events else "")
        atomic_write_text(self.history_path, lines)

    def commit_ingested(self, added: list[dict]) -> None:
        """Persist previously staged events to history_path after durable DB commit."""
        self.append_history(added)

    def rollback_ingested(self, added: list[dict]) -> None:
        """Roll back in-memory staged events if durable DB commit failed."""
        if not added:
            return
        seqs = {int(e["sequence_in_log"]) for e in added if "sequence_in_log" in e}
        uids = {str(e["event_uid"]) for e in added if e.get("event_uid")}
        self.events = [e for e in self.events if int(e.get("sequence_in_log") or -1) not in seqs]
        for s in seqs:
            self.by_seq.pop(s, None)
        self._seen_capture_uids.difference_update(uids)

    def ingest_speaklog_lines(
        self,
        lines: list[str],
        game_time_hint: str = "Игра: сессия",
        record_ambient: bool = True,
        dedup_ambient: bool = False,
        existing_ambient_keys: set[str] | None = None,
        persist_history: bool = True,
        target_langs: tuple[str, ...] | None = None,
        capture_uids: list[str] | None = None,
    ) -> list[dict]:
        """Parse and append new SpeakLog lines, enriching translations and audio paths if game PAKs exist."""
        added_raw = []
        # Legacy arguments remain accepted. A localization key identifies
        # a resource, so it must never suppress a captured utterance.
        if capture_uids is not None and len(lines) != len(capture_uids):
            raise ValueError("Each SpeakLog line needs one capture UID")
        next_seq = max(self.by_seq.keys(), default=0) + 1
        batch_seen = set()
        for index, ln in enumerate(lines):
            clean = ln.rstrip("\r\n")
            uid = capture_uids[index] if capture_uids is not None else None
            if not clean or (uid is not None and (uid in self._seen_capture_uids or uid in batch_seen)):
                continue
            m = SPEAKLOG_RE.search(clean)
            if not m:
                continue
            prefix = clean[: m.start()].strip()
            ev = {
                "sequence_in_log": next_seq,
                "source_line": next_seq,
                "log_prefix": prefix,
                "world_datetime": parse_world_datetime(prefix),
                "game_time": game_time_hint,
                "voice_path": m.group("path") or None,
                "text_key": m.group("key") or None,
                "volume": m.group("volume") or None,
                "speaker_address_ephemeral": m.group("address") or None,
                "worker_thread": bool(m.group("worker")),
                "raw": clean,
                "translations": {},
                "voice_candidates": {},
            }
            self._enrich_classification_in_place(ev)
            is_amb = ev.get("role") == "ambient" or ev.get("source_kind") == "ambient_npc"
            if is_amb and not record_ambient:
                continue
            if uid is not None:
                ev["event_uid"] = uid
                batch_seen.add(uid)
            added_raw.append(ev)
            next_seq += 1

        if not added_raw:
            return []

        # Enrich with local PAKs if available
        loc = self.game_dir / "Localization"
        if loc.is_dir():
            self._enrich_from_local_paks(added_raw, loc, target_langs=target_langs)

        for ev in added_raw:
            self.events.append(ev)
            self.by_seq[int(ev["sequence_in_log"])] = ev
        self._seen_capture_uids.update(batch_seen)

        self._propagate_speakers_by_address(added_raw)
        if persist_history:
            self.append_history(added_raw)
        return added_raw

    _XML_DIALOG_CACHE: dict[tuple[str, str], tuple[tuple[int, int], dict[str, list[str]]]] = {}
    _VOICE_PAK_CACHE: dict[tuple[str, str], tuple[tuple[tuple[str, int, int], ...], dict[str, list[dict]]]] = {}

    @classmethod
    def _get_xml_dialog_index(cls, loc: Path, lang_xml: str) -> dict[str, list[str]]:
        pak_p = loc / f"{lang_xml}_xml.pak"
        if not pak_p.is_file():
            return {}
        st = pak_p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        ck = (str(loc), lang_xml)
        cached = cls._XML_DIALOG_CACHE.get(ck)
        if cached is not None and cached[0] == sig:
            return cached[1]
        cache_dir = get_runtime_storage_dir() / "xml_index_cache"
        loc_tag = hashlib.sha1(str(loc).encode("utf-8")).hexdigest()[:10]
        cache_file = cache_dir / f"{lang_xml}_{loc_tag}.json"
        if cache_file.is_file():
            try:
                disk = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(disk, dict) and tuple(disk.get("sig") or ()) == sig and isinstance(disk.get("index"), dict):
                    cls._XML_DIALOG_CACHE[ck] = (sig, disk["index"])
                    return disk["index"]
            except (OSError, ValueError, TypeError):
                pass
        idx_map: dict[str, list[str]] = {}
        with zipfile.ZipFile(pak_p) as zf, zf.open("text_ui_dialog.xml") as src:
            for _, row in ET.iterparse(src, events=("end",)):
                if row.tag == "Row":
                    cells = row.findall("Cell")
                    if len(cells) >= 2:
                        k = "".join(cells[0].itertext())
                        idx_map.setdefault(k, []).append("".join(cells[-1].itertext()))
                    row.clear()
        cls._XML_DIALOG_CACHE[ck] = (sig, idx_map)
        if len(idx_map) > 1000:
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = cache_file.with_suffix(".tmp")
                tmp.write_text(json.dumps({"sig": list(sig), "index": idx_map}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cache_file)
            except OSError:
                pass
        return idx_map

    @classmethod
    def _get_voice_pak_index(cls, loc: Path, vlang: str) -> dict[str, list[dict]]:
        paks = sorted(loc.glob(f"{vlang}-part*.pak")) + sorted(loc.glob(f"IPL_{vlang}.pak"))
        if not paks:
            return {}
        sig = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in paks)
        ck = (str(loc), vlang)
        cached = cls._VOICE_PAK_CACHE.get(ck)
        if cached is not None and cached[0] == sig:
            return cached[1]
        idx_map: dict[str, list[dict]] = {}
        for pak_p in paks:
            with zipfile.ZipFile(pak_p) as zf:
                for info in zf.infolist():
                    cf = info.filename.casefold()
                    idx_map.setdefault(cf, []).append(
                        {"archive": str(pak_p), "path": info.filename, "size_bytes": info.file_size}
                    )
        cls._VOICE_PAK_CACHE[ck] = (sig, idx_map)
        return idx_map

    def _enrich_from_local_paks(
        self,
        new_events: list[dict],
        loc: Path,
        include_voice_index: bool = False,
        target_langs: tuple[str, ...] | None = None,
    ) -> None:
        keys = {e["text_key"] for e in new_events if e.get("text_key")}
        hb_cb = getattr(self, "_heartbeat_cb", None)
        if keys:
            langs = target_langs or ("Russian", "Czech", "English", "Polish", "French", "German", "Japanese", "Spanish")
            for lang_xml in langs:
                if callable(hb_cb):
                    hb_cb()
                idx_map = self._get_xml_dialog_index(loc, lang_xml)
                if callable(hb_cb):
                    hb_cb()
                if not idx_map:
                    continue
                for e in new_events:
                    k = e.get("text_key")
                    if k and k in idx_map:
                        e.setdefault("translations", {})[lang_xml] = idx_map[k]

        if include_voice_index:
            for vlang in ("czech", "english", "french", "german", "japanese", "spanish"):
                idx_map = self._get_voice_pak_index(loc, vlang)
                for e in new_events:
                    vp = e.get("voice_path")
                    if vp:
                        norm = vp.replace("\\", "/").removeprefix("Localization/").removeprefix("localization/")
                        if not norm.lower().endswith(".ogg"):
                            norm += ".ogg"
                        e.setdefault("voice_candidates", {})[vlang] = idx_map.get(norm.casefold(), [])

    @staticmethod
    def _norm_choice_text(text: str) -> str:
        s = re.sub(r"<[^>]+>", " ", str(text or ""))
        s = re.sub(r"\s+", " ", s).strip().casefold()
        return s

    def _get_reverse_xml_index(self, loc: Path, lang_xml: str) -> dict[str, list[str]]:
        rev_cache: dict[tuple[str, str], dict[str, list[str]]] = getattr(self, "_xml_reverse_cache", {})
        self._xml_reverse_cache = rev_cache
        cache_key = (str(loc), lang_xml)
        if cache_key in rev_cache:
            return rev_cache[cache_key]
        idx_map = self._get_xml_dialog_index(loc, lang_xml)
        rev: dict[str, list[str]] = {}
        for k, forms in idx_map.items():
            for raw in forms:
                norm = self._norm_choice_text(raw)
                if norm:
                    rev.setdefault(norm, []).append(k)
        rev_cache[cache_key] = rev
        return rev

    def resolve_choice_options(
        self,
        options: list[str],
        selected_idx: int,
        loc_dir: Path | None = None,
        game_lang_xml: str | None = None,
        target_langs: tuple[str, ...] | None = None,
    ) -> tuple[str, dict[str, list[str]], list[dict]]:
        """Resolve UI dialogue choice strings to localization text_keys and all-language translations."""
        loc = Path(loc_dir) if loc_dir is not None else (self.game_dir / "Localization")
        hb_cb = getattr(self, "_heartbeat_cb", None)
        installed_langs = sorted(
            p.name[:-8] for p in loc.glob("*_xml.pak") if p.name.endswith("_xml.pak")
        ) if loc.is_dir() else []
        if target_langs:
            all_langs = tuple(dict.fromkeys(lx for lx in target_langs if not installed_langs or lx in installed_langs))
        else:
            all_langs = tuple(installed_langs) if installed_langs else (
                "Russian", "Czech", "English", "Polish", "French", "German", "Japanese", "Spanish"
            )

        cleaned_opts: list[str] = []
        for raw_opt in options:
            clean = re.sub(r"<[^>]+>", " ", str(raw_opt or "")).strip()
            cleaned_opts.append(re.sub(r"\s+", " ", clean))

        def _count_hits(rev_tbl: dict[str, list[str]]) -> int:
            hits = 0
            for c in cleaned_opts:
                if not c or (c.startswith("@") and " " not in c):
                    continue
                if rev_tbl.get(self._norm_choice_text(c)):
                    hits += 1
                    continue
                stripped = re.sub(r"^(?:\[[^\]]+\]|\([^)]+\)|\d+[.)])\s*", "", c).strip()
                if stripped and rev_tbl.get(self._norm_choice_text(stripped)):
                    hits += 1
            return hits

        detected_lang = game_lang_xml if (game_lang_xml and game_lang_xml.lower() != "auto") else ""
        rev: dict[str, list[str]] = {}
        if detected_lang:
            rev = self._get_reverse_xml_index(loc, detected_lang)
        if not detected_lang or (cleaned_opts and _count_hits(rev) == 0):
            best_lang = detected_lang or (all_langs[0] if all_langs else "English")
            best_hits = 0
            best_rev: dict[str, list[str]] = rev
            for cand_lang in all_langs:
                if callable(hb_cb):
                    hb_cb()
                cand_rev = self._get_reverse_xml_index(loc, cand_lang)
                if callable(hb_cb):
                    hb_cb()
                h = _count_hits(cand_rev)
                if h > best_hits:
                    best_hits = h
                    best_lang = cand_lang
                    best_rev = cand_rev
            detected_lang = best_lang
            rev = best_rev

        lang_tables = {lx: self._get_xml_dialog_index(loc, lx) for lx in all_langs}

        resolved_options: list[dict] = []
        selected_key = ""
        selected_translations: dict[str, list[str]] = {}

        for idx, clean in enumerate(cleaned_opts):
            tkey = ""
            cand_keys: list[str] = []
            if clean.startswith("@") and len(clean) > 1 and " " not in clean:
                tkey = clean[1:]
            else:
                norm = self._norm_choice_text(clean)
                cand_keys = rev.get(norm, [])
                if not cand_keys and norm:
                    # Try stripping leading skill-check / number prefixes like "[Красноречие] " or "1. "
                    stripped = re.sub(r"^(?:\[[^\]]+\]|\([^)]+\)|\d+[.)])\s*", "", clean).strip()
                    cand_keys = rev.get(self._norm_choice_text(stripped), [])
                tkey = cand_keys[0] if cand_keys else ""

            tr: dict[str, list[str]] = {}
            if tkey:
                for lx, tbl in lang_tables.items():
                    if tkey in tbl:
                        tr[lx] = tbl[tkey]
            if tkey == "ui_end_topic" and not tr:
                tr = {
                    "Russian": ["Закончить разговор"],
                    "Czech": ["Ukončit rozhovor"],
                    "English": ["End conversation"],
                    "Polish": ["Zakończ rozmowę"],
                    "German": ["Gespräch beenden"],
                    "French": ["Terminer la conversation"],
                    "Spanish": ["Terminar conversación"],
                    "Japanese": ["会話を終える"],
                }
            if detected_lang and detected_lang not in tr and clean:
                tr[detected_lang] = [clean]

            is_sel = idx == selected_idx
            opt_entry = {
                "index": idx,
                "raw_text": clean,
                "text_key": tkey,
                "translations": tr,
                "selected": is_sel,
            }
            if len(cand_keys) > 1:
                opt_entry["key_ambiguous"] = True
                opt_entry["candidate_keys"] = cand_keys[:5]
            resolved_options.append(opt_entry)
            if is_sel:
                selected_key = tkey
                selected_translations = tr

        if not selected_translations and resolved_options:
            first = resolved_options[0]
            selected_key = first["text_key"]
            selected_translations = first["translations"]
            first["selected"] = True

        return selected_key, selected_translations, resolved_options

    def resolve_soul_speaker_names(self, raw_speaker: str, loc_dir: Path | None = None) -> dict[str, str]:
        """Resolve @char_*_uiName (or plain name) from text_ui_soul.xml across RU/EN/CS/PL."""
        raw = str(raw_speaker or "").strip()
        if not raw:
            return {}
        is_key_candidate = raw.startswith("@") or (" " not in raw and ("_" in raw or raw.endswith("uiName")))
        if not is_key_candidate:
            return {"ru": raw, "en": raw, "cs": raw, "pl": raw}
        key = raw[1:] if raw.startswith("@") else raw
        loc = Path(loc_dir) if loc_dir is not None else (self.game_dir / "Localization")
        soul_cache: dict[str, dict[str, str]] = getattr(self, "_xml_soul_cache", {})
        self._xml_soul_cache = soul_cache
        out: dict[str, str] = {}
        for code, lang_xml in (("ru", "Russian"), ("en", "English"), ("cs", "Czech"), ("pl", "Polish")):
            if lang_xml not in soul_cache:
                tbl: dict[str, str] = {}
                pak_p = loc / f"{lang_xml}_xml.pak"
                if pak_p.is_file():
                    try:
                        import xml.etree.ElementTree as ET
                        with zipfile.ZipFile(pak_p) as zf:
                            names_set = set(zf.namelist())
                            for xml_name in ("text_ui_soul.xml", "text_ui_menus.xml"):
                                if xml_name not in names_set:
                                    continue
                                with zf.open(xml_name) as src:
                                    for _ev, elem in ET.iterparse(src, events=("end",)):
                                        if elem.tag == "Row":
                                            cells = list(elem)
                                            if len(cells) >= 2:
                                                k = "".join(cells[0].itertext()).strip()
                                                v = "".join(cells[-1].itertext()).strip()
                                                if k and v:
                                                    tbl[k] = v
                                            elem.clear()
                    except Exception:
                        pass
                soul_cache[lang_xml] = tbl
            val = soul_cache[lang_xml].get(key, "")
            if val:
                out[code] = val
        return out

    def group_conversations(
        self,
        max_gap_seconds: float = 1800.0,
        include_kinds: tuple[str, ...] | None = ("dialogue",),
        overrides: list[dict] | None = None,
    ) -> list[dict]:
        """Group events using the shared deterministic conversation_grouping engine."""
        from conversation_grouping import build_conversation_groups

        groups = build_conversation_groups(
            self.events,
            overrides=overrides,
            max_gap_seconds=max_gap_seconds,
        )
        if include_kinds is not None:
            allowed = set(include_kinds)
            groups = [g for g in groups if g.get("group_kind") in allowed]
        return groups

    def save_to_vocabulary(
        self,
        sequence: int,
        status: str = "learning",
        ab_start_s: float = 0.0,
        ab_end_s: float = 0.0,
        note: str = "",
    ) -> dict:
        ev = self.by_seq.get(int(sequence))
        key = ev.get("text_key") if ev else f"seq_{sequence}"
        entry = {
            "sequence": int(sequence),
            "text_key": key,
            "world_datetime": ev.get("world_datetime", "") if ev else "",
            "game_time": ev.get("game_time", "Игра: н/д") if ev else "Игра: н/д",
            "speaker_ru": ev.get("speaker_ru", "") if ev else "",
            "status": status if status in ("new", "learning", "learned") else "learning",
            "ab_start_s": round(float(ab_start_s), 2),
            "ab_end_s": round(float(ab_end_s), 2),
            "note": note,
            "translations": ev.get("translations", {}) if ev else {},
            "updated_at": time.strftime("%d.%m.%Y %H:%M:%S"),
        }
        self.vocabulary[str(sequence)] = entry
        atomic_write_text(self.vocab_path, json.dumps(self.vocabulary, ensure_ascii=False, indent=2))
        return entry

    def _lookup_localization_text(self, ev: dict | None, lang_code: str) -> str:
        code_to_xml = {item[0]: item[2] for item in ALL_16_LANGS}
        xml_stem = code_to_xml.get(lang_code.lower(), lang_code)
        if not ev:
            return ""
        vals = (ev.get("translations") or {}).get(xml_stem)
        if vals:
            return vals[0].replace("<br/>", "\n").replace("<br>", "\n").strip()
        key = ev.get("text_key")
        loc_pak = self.game_dir / "Localization" / f"{xml_stem}_xml.pak"
        if key and loc_pak.is_file():
            try:
                with zipfile.ZipFile(loc_pak) as zf, zf.open("text_ui_dialog.xml") as src:
                    for _, row in ET.iterparse(src, events=("end",)):
                        if row.tag == "Row":
                            cells = row.findall("Cell")
                            if len(cells) >= 2 and "".join(cells[0].itertext()) == key:
                                raw = "".join(cells[-1].itertext()).strip()
                                ev.setdefault("translations", {})[xml_stem] = [raw]
                                return raw.replace("<br/>", "\n").replace("<br>", "\n").strip()
                        row.clear()
            except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError):
                pass
        return ""

    def format_clipboard_card(
        self,
        sequence: int,
        primary_lang: str = "ru",
        lane1_lang: str = "cs",
        lane2_lang: str = "en",
    ) -> str:
        """Format a multi-language dialogue card ready for copying to notes or an AI assistant."""
        ev = self.by_seq.get(int(sequence))
        if not ev:
            return f"[KCD2 Language Journal] Запись #{sequence} не найдена в истории."
        lines = [
            f"[KCD2 Language Journal] Запись #{ev.get('sequence_in_log')}",
            f"Говорящий: {ev.get('speaker_ru', 'Неизвестно')} | Ключ: {ev.get('text_key', '')}",
            f"Мир: {ev.get('world_datetime', '')} | {ev.get('game_time', 'Игра: н/д')}",
            "",
        ]
        seen_langs = []
        for label, code in (
            ("Основной текст", primary_lang),
            ("Учебный ряд 1", lane1_lang),
            ("Учебный ряд 2", lane2_lang),
        ):
            c_up = code.upper()
            txt = self._lookup_localization_text(ev, code)
            lines.append(f"{label} [{c_up}]: {txt or f'(нет текста для {c_up})'}")
            seen_langs.append(code.lower())
        return "\n".join(lines)

    def remove_from_vocabulary(self, sequence: int) -> bool:
        removed = self.vocabulary.pop(str(sequence), None) is not None
        atomic_write_text(self.vocab_path, json.dumps(self.vocabulary, ensure_ascii=False, indent=2))
        return removed

    def export_vocabulary(self, out_dir: Path = EXPORT_DIR) -> dict[str, str]:
        """Export personal vocabulary to local JSON and human-readable TXT (no copyrighted audio copied)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "vocabulary_export.json"
        txt_path = out_dir / "vocabulary_export.txt"

        payload = {
            "project": "KCD2 Language Journal",
            "exported_at": time.strftime("%d.%m.%Y %H:%M:%S"),
            "count": len(self.vocabulary),
            "items": list(self.vocabulary.values()),
        }
        atomic_write_text(json_path, json.dumps(payload, ensure_ascii=False, indent=2))

        txt_lines = [
            "======================================================================",
            f"KCD2 LANGUAGE JOURNAL — ЛИЧНЫЙ СЛОВАРЬ ФРАЗ (Экспорт: {payload['exported_at']})",
            "======================================================================",
            "",
        ]
        for item in payload["items"]:
            txt_lines.append(
                f"Запись #{item['sequence']} | Мир: {item['world_datetime']} | {item['game_time']} | "
                f"Говорящий: {item['speaker_ru']} | Статус: {item['status']} | A–B: {item['ab_start_s']}s..{item['ab_end_s']}s"
            )
            txt_lines.append(f"Ключ: {item['text_key']}")
            tr = item.get("translations", {})
            for l_name in ("Russian", "Czech", "English", "Polish", "French", "German", "Japanese"):
                vals = tr.get(l_name)
                if vals:
                    txt_lines.append(f"  [{l_name}] {vals[0]}")
            txt_lines.append("-" * 70)

        atomic_write_text(txt_path, "\n".join(txt_lines) + "\n")
        return {"json": str(json_path), "txt": str(txt_path)}
