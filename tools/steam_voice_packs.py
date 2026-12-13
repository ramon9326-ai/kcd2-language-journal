"""Steam voice depot detection, import, removal, and active game language helpers."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from journal_constants import (
    ALL_16_LANGS,
    GAME_DEFAULT,
    STORAGE_DIR,
    VOICE_DEPOT_IDS,
    VOICE_DLC_APPIDS,
    VOICE_LANG_FOLDERS,
    get_runtime_storage_dir,
)

def find_steam_content_root(game_dir: Path = GAME_DEFAULT) -> Path:
    """Locate Steam's steamapps/content/app_1771300 directory (Windows & Linux steamrt64/linux64)."""
    candidates: list[Path] = []
    try:
        acf_path = Path(game_dir).resolve().parents[1] / "appmanifest_1771300.acf"
        if acf_path.is_file():
            txt = acf_path.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"LauncherPath"\s+"([^"]+)"', txt)
            if m:
                raw_lp = m.group(1)
                steam_exe = Path(raw_lp.replace("\\\\", "\\") if os.name == "nt" else raw_lp)
                if (steam_exe.parent / "steamapps").is_dir():
                    candidates.append(steam_exe.parent / "steamapps" / "content" / "app_1771300")
    except (OSError, IndexError):
        pass
    try:
        from steam_launch import find_steam_path
        sp = find_steam_path()
        if sp is not None:
            for sub in ("steamrt64", "linux64", "ubuntu12_32", ""):
                base = (sp / sub) if sub else sp
                candidates.append(base / "steamapps" / "content" / "app_1771300")
    except Exception:
        pass
    try:
        steamapps_dir = Path(game_dir).resolve().parents[1]
        if steamapps_dir.name.lower() == "steamapps":
            candidates.append(steamapps_dir / "content" / "app_1771300")
    except (OSError, IndexError):
        pass
    for cand in candidates:
        if cand.is_dir():
            return cand
    if candidates:
        return candidates[-1]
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


def _safe_file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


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
        total_bytes = sum(_safe_file_size(p) for p in paks + facial_paks)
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


def _read_content_log_depot_progress(game_dir: Path, root: Path) -> list[dict]:
    """Fallback: parse Steam logs/content_log.txt for active download_depot progress."""
    from datetime import datetime

    candidates: list[Path] = []
    try:
        from steam_launch import find_steam_path
        sp = find_steam_path()
        if sp is not None:
            candidates.append(sp / "logs" / "content_log.txt")
    except Exception:
        pass
    try:
        # root is .../steamapps/content/app_1771300 -> parents[2] is Steam root
        candidates.append(root.parents[2] / "logs" / "content_log.txt")
    except IndexError:
        pass
    log_path = next((p for p in candidates if p.is_file()), None)
    if log_path is None:
        return []
    try:
        with log_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 32768))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    def _parse_ts(line_str: str) -> float | None:
        m_ts = re.match(r"^\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\]", line_str)
        if not m_ts:
            return None
        try:
            return datetime.strptime(m_ts.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            return None

    depot_to_lang = {str(did): lc for lc, did in VOICE_DEPOT_IDS.items()}
    active_depot: str | None = None
    cur_bytes = 0
    total_bytes = 0
    last_ts: float | None = None
    last_rate_bps = 0.0
    for line in tail.splitlines():
        ts = _parse_ts(line)
        if "AppID 1771300" in line and "download " in line:
            m_dl = re.search(r"download\s+(\d+)/(\d+)", line)
            if m_dl:
                cur_bytes = int(m_dl.group(1))
                total_bytes = int(m_dl.group(2))
                last_ts = ts
                last_rate_bps = 0.0
        m_dep = re.search(r"Downloading\s+\d+\s+chunks\s+for\s+depot\s+(\d+)", line)
        if m_dep and m_dep.group(1) in depot_to_lang:
            active_depot = m_dep.group(1)
            if last_ts is None:
                last_ts = ts
        m_rate = re.search(r"Current download rate:\s+([\d.]+)\s+Mbps", line)
        if m_rate and active_depot and ts is not None:
            bps = float(m_rate.group(1)) * 1_000_000.0 / 8.0
            if last_ts is not None and ts > last_ts:
                use_bps = last_rate_bps if last_rate_bps > 0 else bps
                cur_bytes += int((ts - last_ts) * use_bps)
            last_ts = ts
            last_rate_bps = bps
        if active_depot and f"Depot {active_depot} download complete" in line:
            active_depot = None
    if not active_depot or total_bytes <= 0 or cur_bytes <= 0:
        return []
    if last_ts is not None and last_rate_bps > 0:
        now_ts = time.time()
        if now_ts > last_ts:
            cur_bytes += int((now_ts - last_ts) * last_rate_bps)
    cur_bytes = min(cur_bytes, int(total_bytes * 0.995))
    lang_code = depot_to_lang[active_depot]
    loc_dst = Path(game_dir) / "Localization"
    voice_name = VOICE_LANG_FOLDERS[lang_code]
    if (loc_dst / f"IPL_{voice_name}.pak").is_file():
        return []
    pct = min(99.5, round((cur_bytes / total_bytes) * 100.0, 1))
    return [{
        "lang": lang_code,
        "depot_id": int(active_depot),
        "bytes": cur_bytes,
        "gib": round(cur_bytes / (1024 ** 3), 2),
        "expected_gib": round(total_bytes / (1024 ** 3), 2),
        "pct": pct,
    }]


def get_depot_download_progress(
    game_dir: Path = GAME_DEFAULT,
    content_root: Path | None = None,
    expected_bytes: int | None = None,
) -> list[dict]:
    """Return active Steam download_depot byte/percent progress for voice depots."""
    root = Path(content_root) if content_root is not None else find_steam_content_root(game_dir)
    if not root.is_dir():
        return _read_content_log_depot_progress(game_dir, root) if content_root is None else []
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
        try:
            cur_bytes = sum(_safe_file_size(p) for p in depot_dir.rglob("*") if p.is_file())
        except OSError:
            continue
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
    if not out and content_root is None:
        return _read_content_log_depot_progress(game_dir, root)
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

