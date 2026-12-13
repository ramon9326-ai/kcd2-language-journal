"""Installation validation, third-party dependency diagnostics, and safe own-component deployment."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from journal_store import GAME_DEFAULT
from profile_db import get_default_data_dir, load_capture_settings, locate_kcd2_game_dir
from steam_launch import (
    configure_steam_launch,
    find_steam_path,
    is_steam_launch_configured,
    list_steam_profiles,
    unconfigure_steam_launch,
)

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))

KNOWN_THIRD_PARTY = {
    "dinput8_dll": {
        "name": "Ultimate ASI Loader (dinput8.dll)",
        "license": "MIT",
        "url": "https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases",
        "tested_version": "v10.0.4 (x64)",
        "known_sha256": {
            "aefcb1f8f74bf998c3f0ccf1576174da31bdb07ee37fb332aca184842bb97ffb",
            "0cdd02c8e02e8f79a036dc0ec36adb040c5011a1030a0cf956188f9111d9199d",
        },
    },
    "sound_framework_asi": {
        "name": "KCD2 Sound Framework (KCD2_SoundFramework.asi)",
        "license": "MIT",
        "url": "https://github.com/tkhquang/KCD2Tools/releases",
        "tested_version": "SoundFramework-v1.4.0",
        "known_sha256": {
            "f7ba7f2533165e556f6d03d2ff496cf041b4214c56ec41dc7595d41737aeff54",
        },
    },
}

_OWN_GAME_ALLOWLIST_SUFFIXES = (
    "bin/win64mastermastersteampgo/lj_sfw_flush.asi",
    "bin/win64mastermastersteampgo/kcd2_journalbridge.asi",
    "mods/lj_uiprobe/mod.manifest",
    "mods/lj_uiprobe/data/lj_uiprobe.pak",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def validate_kcd2_game_dir(game_dir: Path | str | None) -> dict:
    """Verify KingdomCome.exe, Localization/*_xml.pak, and optional Steam appmanifest buildid."""
    if game_dir and os.environ.get("KCDLJ_STRICT_TEST_ISOLATION") == "1":
        locate_kcd2_game_dir(Path(game_dir))
    if not game_dir:
        return {
            "valid": False,
            "game_dir": "",
            "exe_exists": False,
            "localization_exists": False,
            "xml_pak_count": 0,
            "buildid": None,
            "errors": ["game_dir_not_specified"],
        }
    gdir = Path(game_dir)
    if not gdir.is_dir():
        return {
            "valid": False,
            "game_dir": str(gdir),
            "exe_exists": False,
            "localization_exists": False,
            "xml_pak_count": 0,
            "buildid": None,
            "errors": ["game_dir_missing"],
        }

    exe_path = gdir / "Bin" / "Win64MasterMasterSteamPGO" / "KingdomCome.exe"
    loc_dir = gdir / "Localization"
    xml_paks = sorted(loc_dir.glob("*_xml.pak")) if loc_dir.is_dir() else []
    errors: list[str] = []
    if not exe_path.is_file():
        errors.append("KingdomCome.exe_missing")
    if not loc_dir.is_dir():
        errors.append("Localization_dir_missing")
    elif not xml_paks:
        errors.append("xml_localization_paks_missing")

    buildid = None
    try:
        acf = gdir.resolve().parents[1] / "appmanifest_1771300.acf"
        if acf.is_file():
            txt = acf.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"buildid"\s+"([^"]+)"', txt)
            if m:
                buildid = m.group(1).strip()
    except (OSError, IndexError):
        pass

    return {
        "valid": len(errors) == 0,
        "game_dir": str(gdir),
        "exe_exists": exe_path.is_file(),
        "localization_exists": loc_dir.is_dir(),
        "xml_pak_count": len(xml_paks),
        "buildid": buildid,
        "errors": errors,
    }


def detect_kcd2_installations() -> list[dict]:
    """Scan env, saved settings, Steam Registry + libraryfolders.vdf, and common defaults for KCD2."""
    if os.environ.get("KCDLJ_STRICT_TEST_ISOLATION") == "1":
        return [validate_kcd2_game_dir(locate_kcd2_game_dir())]
    raw_candidates: list[Path] = []
    env_game = os.environ.get("KCD2_GAME_DIR", "").strip()
    if env_game:
        raw_candidates.append(Path(env_game))
    try:
        saved = str(load_capture_settings().get("game_dir") or "").strip()
        if saved:
            raw_candidates.append(Path(saved))
    except Exception:
        pass

    steam_roots: list[Path] = []
    sp = find_steam_path()
    if sp is not None:
        steam_roots.append(sp)
    if os.name == "nt":
        for cand in (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam",
        ):
            if cand not in steam_roots:
                steam_roots.append(cand)
    else:
        for cand in (
            Path.home() / ".steam" / "steam",
            Path.home() / ".steam" / "root",
            Path.home() / ".local" / "share" / "Steam",
            Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            Path.home() / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
        ):
            if cand not in steam_roots and cand.is_dir():
                steam_roots.append(cand)
    for sroot in steam_roots:
        for vdf in (
            sroot / "steamapps" / "libraryfolders.vdf",
            sroot / "config" / "libraryfolders.vdf",
        ):
            if vdf.is_file():
                try:
                    txt = vdf.read_text(encoding="utf-8", errors="replace")
                    for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                        raw_lib = m.group(1)
                        lib = Path(raw_lib.replace("\\\\", "\\") if os.name == "nt" else raw_lib)
                        raw_candidates.append(lib / "steamapps" / "common" / "KingdomComeDeliverance2")
                except OSError:
                    pass
        raw_candidates.append(sroot / "steamapps" / "common" / "KingdomComeDeliverance2")

    raw_candidates.append(GAME_DEFAULT)

    seen: set[str] = set()
    results: list[dict] = []
    for cand in raw_candidates:
        try:
            key = str(cand.resolve()).casefold()
        except OSError:
            key = str(cand).casefold()
        if key in seen:
            continue
        seen.add(key)
        if cand.is_dir():
            info = validate_kcd2_game_dir(cand)
            results.append(info)
    results.sort(key=lambda d: (0 if d["valid"] else 1))
    return results


def _resolve_source_component(name: str, dev_rel: Path, bundle_dir: Path | None = None) -> Path | None:
    search_bases: list[Path] = []
    if bundle_dir is not None:
        search_bases.append(Path(bundle_dir))
    if getattr(sys, "frozen", False):
        search_bases.append(Path(sys.executable).resolve().parent)
    search_bases.append(ROOT)
    for base in search_bases:
        for cand in (base / "game_components" / name, base / dev_rel):
            if cand.is_file():
                return cand
    return None


def _parse_speaklog_setting(ini_path: Path) -> str:
    """Return SpeakLog= value from KCD2_SoundFramework.ini, or '' if missing/disabled."""
    try:
        for raw in ini_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith((";", "#")):
                continue
            m = re.match(r"^SpeakLog\s*=\s*(.*)$", line, flags=re.IGNORECASE)
            if m:
                return m.group(1).strip()
    except OSError:
        pass
    return ""


def check_dependencies(game_dir: Path | str | None, bundle_dir: Path | None = None) -> dict:
    """Inspect mandatory & optional dependencies in game_dir without modifying any files."""
    gval = validate_kcd2_game_dir(game_dir)
    if not game_dir or not Path(game_dir).is_dir():
        return {
            "game": gval,
            "ready_for_capture": False,
            "dinput8_dll": {"status": "missing", "mandatory": True, **KNOWN_THIRD_PARTY["dinput8_dll"], "known_sha256": sorted(KNOWN_THIRD_PARTY["dinput8_dll"]["known_sha256"])},
            "sound_framework_asi": {"status": "missing", "mandatory": True, **KNOWN_THIRD_PARTY["sound_framework_asi"], "known_sha256": sorted(KNOWN_THIRD_PARTY["sound_framework_asi"]["known_sha256"])},
            "sound_framework_ini": {"status": "missing", "mandatory": True},
            "journal_bridge_asi": {"status": "missing", "mandatory": False},
            "sfw_flush_asi": {"status": "missing", "mandatory": True},
            "scaleform_mod": {"status": "not_installed", "optional": True},
            "missing_third_party": [KNOWN_THIRD_PARTY["dinput8_dll"]["name"], KNOWN_THIRD_PARTY["sound_framework_asi"]["name"]],
        }

    gdir = Path(game_dir)
    bin_dir = gdir / "Bin" / "Win64MasterMasterSteamPGO"

    # 1. Ultimate ASI Loader (dinput8.dll)
    dinput_p = bin_dir / "dinput8.dll"
    if dinput_p.is_file():
        d_sha = _sha256_file(dinput_p)
        d_status = "present_known" if d_sha in KNOWN_THIRD_PARTY["dinput8_dll"]["known_sha256"] else "present_third_party"
    else:
        d_sha = ""
        d_status = "missing"

    # 2. KCD2 Sound Framework (.asi + .ini)
    sfw_p = bin_dir / "KCD2_SoundFramework.asi"
    if sfw_p.is_file():
        s_sha = _sha256_file(sfw_p)
        s_status = "present_known" if s_sha in KNOWN_THIRD_PARTY["sound_framework_asi"]["known_sha256"] else "present_other_version"
    else:
        s_sha = ""
        s_status = "missing"

    ini_p = bin_dir / "KCD2_SoundFramework.ini"
    if not ini_p.is_file():
        ini_status = "missing"
        speak_val = ""
    else:
        speak_val = _parse_speaklog_setting(ini_p)
        ini_status = "speaklog_enabled" if speak_val else "speaklog_disabled"

    # 3. Own ASI components
    def _check_own_asi(name: str, dev_rel: Path, mandatory: bool) -> dict:
        dst = bin_dir / name
        src = _resolve_source_component(name, dev_rel, bundle_dir=bundle_dir)
        if not dst.is_file():
            return {"status": "missing", "mandatory": mandatory, "path": str(dst), "source_available": src is not None}
        dst_sha = _sha256_file(dst)
        if src is not None:
            src_sha = _sha256_file(src)
            st = "up_to_date" if dst_sha == src_sha else "outdated"
        else:
            st = "installed"
        return {"status": st, "mandatory": mandatory, "path": str(dst), "sha256": dst_sha}

    jb_info = _check_own_asi("KCD2_JournalBridge.asi", Path("tools") / "native_bridge" / "KCD2_JournalBridge.asi", mandatory=False)
    flush_info = _check_own_asi("lj_sfw_flush.asi", Path("native_sfw_flush") / "lj_sfw_flush.asi", mandatory=True)

    # 4. Optional Scaleform mod
    sf_pak = gdir / "Mods" / "lj_uiprobe" / "Data" / "lj_uiprobe.pak"
    sf_status = "installed" if scaleform_installed(gdir) else "not_installed"

    missing_tp: list[str] = []
    if d_status == "missing":
        missing_tp.append(KNOWN_THIRD_PARTY["dinput8_dll"]["name"])
    if s_status == "missing":
        missing_tp.append(KNOWN_THIRD_PARTY["sound_framework_asi"]["name"])

    ready = (
        gval["valid"]
        and d_status != "missing"
        and s_status != "missing"
        and ini_status == "speaklog_enabled"
        and flush_info["status"] != "missing"
    )

    return {
        "game": gval,
        "ready_for_capture": ready,
        "dinput8_dll": {
            "status": d_status,
            "mandatory": True,
            "path": str(dinput_p),
            "sha256": d_sha,
            "name": KNOWN_THIRD_PARTY["dinput8_dll"]["name"],
            "license": KNOWN_THIRD_PARTY["dinput8_dll"]["license"],
            "url": KNOWN_THIRD_PARTY["dinput8_dll"]["url"],
            "tested_version": KNOWN_THIRD_PARTY["dinput8_dll"]["tested_version"],
        },
        "sound_framework_asi": {
            "status": s_status,
            "mandatory": True,
            "path": str(sfw_p),
            "sha256": s_sha,
            "name": KNOWN_THIRD_PARTY["sound_framework_asi"]["name"],
            "license": KNOWN_THIRD_PARTY["sound_framework_asi"]["license"],
            "url": KNOWN_THIRD_PARTY["sound_framework_asi"]["url"],
            "tested_version": KNOWN_THIRD_PARTY["sound_framework_asi"]["tested_version"],
        },
        "sound_framework_ini": {
            "status": ini_status,
            "mandatory": True,
            "path": str(ini_p),
            "speaklog_value": speak_val,
        },
        "journal_bridge_asi": jb_info,
        "sfw_flush_asi": flush_info,
        "scaleform_mod": {
            "status": sf_status,
            "optional": True,
            "pak_path": str(sf_pak),
        },
        "missing_third_party": missing_tp,
    }


def ensure_soundframework_speaklog(game_dir: Path | str) -> dict:
    """Safely enable SpeakLog=* in KCD2_SoundFramework.ini (creating it if ASI is present)."""
    bin_dir = Path(game_dir) / "Bin" / "Win64MasterMasterSteamPGO"
    ini_path = bin_dir / "KCD2_SoundFramework.ini"
    if not ini_path.is_file():
        asi_path = bin_dir / "KCD2_SoundFramework.asi"
        if not asi_path.is_file():
            return {"ok": False, "reason": "ini_missing", "path": str(ini_path)}
        ini_path.write_text("[Debug]\nSpeakLog=*\n", encoding="utf-8")
        return {"ok": True, "changed": True, "created": True, "speaklog": "*", "path": str(ini_path)}

    cur_val = _parse_speaklog_setting(ini_path)
    if cur_val:
        return {"ok": True, "changed": False, "speaklog": cur_val, "path": str(ini_path)}

    bak = ini_path.with_suffix(".ini.lj_bak")
    if not bak.exists():
        shutil.copy2(ini_path, bak)

    lines = ini_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    replaced = False
    out_lines: list[str] = []
    in_debug = False
    inserted_in_debug = False

    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_debug and not replaced and not inserted_in_debug:
                out_lines.append("SpeakLog=*\n")
                inserted_in_debug = True
            in_debug = stripped.lower() == "[debug]"
        if re.match(r"^\s*SpeakLog\s*=", ln, flags=re.IGNORECASE):
            eol = "\r\n" if ln.endswith("\r\n") else "\n"
            out_lines.append(f"SpeakLog=*{eol}")
            replaced = True
        else:
            out_lines.append(ln)

    if not replaced and not inserted_in_debug:
        if in_debug:
            out_lines.append("SpeakLog=*\n")
        else:
            out_lines.append("\n[Debug]\nSpeakLog=*\n")

    tmp = ini_path.with_suffix(".ini.tmp")
    tmp.write_text("".join(out_lines), encoding="utf-8")
    os.replace(tmp, ini_path)
    return {"ok": True, "changed": True, "speaklog": "*", "path": str(ini_path)}


def scaleform_installed(game_dir: Path | None) -> bool:
    if game_dir is None:
        return False
    mod = game_dir / "Mods" / "lj_uiprobe"
    return (mod / "mod.manifest").is_file() and (mod / "Data" / "lj_uiprobe.pak").is_file()


def _game_running() -> bool:
    if os.name == "nt":
        tasklist = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
        result = subprocess.run(
            [str(tasklist), "/FI", "IMAGENAME eq KingdomCome.exe", "/FO", "CSV", "/NH"],
            stdout=subprocess.PIPE, check=True, text=True, errors="replace", timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return any(row and row[0].casefold() == "kingdomcome.exe" for row in csv.reader(result.stdout.splitlines()))
    try:
        for cmd_path in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                raw = cmd_path.read_bytes()
                if b"kingdomcome.exe" in raw.lower():
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def _owned_destination(game_dir: Path, rel: str, raw_path: str | None = None) -> Path:
    rel = rel.replace("\\", "/")
    if rel.casefold() not in _OWN_GAME_ALLOWLIST_SUFFIXES:
        raise ValueError("component_path_not_allowed")
    path = game_dir / rel
    if path.resolve() != path or (raw_path is not None and Path(raw_path) != path):
        raise ValueError("component_path_mismatch")
    return path


def _entry_path(game_dir: Path, entry: dict) -> Path:
    if not isinstance(entry, dict) or entry.get("owned_by_us") is not True:
        raise ValueError("component_not_owned")
    return _owned_destination(game_dir, str(entry.get("rel", "")), str(entry.get("path", "")))


def _stage_file(source: Path, destination: Path) -> Path:
    with tempfile.NamedTemporaryFile(prefix=".kcdlj-", dir=destination.parent, delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        shutil.copy2(source, staged)
    except OSError:
        staged.unlink(missing_ok=True)
        raise
    return staged


def deploy_own_game_components(
    game_dir: Path | str,
    source_root: Path | str | None = None,
    *,
    install_scaleform: bool = False,
    previous_entries: list[dict] | None = None,
    manifest_path: Path | None = None,
) -> dict:
    """Validate ownership and stage every component before updating the game."""
    gdir = Path(game_dir).resolve()
    bdir = Path(source_root) if source_root is not None else ROOT
    result = {"ok": False, "game_dir": str(gdir), "installed_files": []}
    gval = validate_kcd2_game_dir(gdir)
    if not gval["valid"]:
        return {**result, "reason": "invalid_game_dir", "validation": gval}

    sources = {
        f"Bin/Win64MasterMasterSteamPGO/{name}": _resolve_source_component(name, dev_rel, bundle_dir=bdir)
        for name, dev_rel in (
            ("lj_sfw_flush.asi", Path("native_sfw_flush/lj_sfw_flush.asi")),
            ("KCD2_JournalBridge.asi", Path("tools/native_bridge/KCD2_JournalBridge.asi")),
        )
    }
    if install_scaleform:
        dev = bdir / "experiments" / "08-core-dialogue-slice"
        for rel, dev_name in (
            ("Mods/lj_uiprobe/Data/lj_uiprobe.pak", "lj_uiprobe_p1_journal.pak"),
            ("Mods/lj_uiprobe/mod.manifest", "mod.manifest"),
        ):
            packaged = bdir / "game_components" / Path(rel).name
            source = dev / dev_name if (dev / dev_name).is_file() else packaged
            if not source.is_file():
                return {**result, "reason": "scaleform_components_missing"}
            sources[rel] = source

    staged: dict[Path, tuple[Path, Path | None]] = {}
    temp_paths: list[Path] = []
    changed: list[Path] = []
    try:
        manifest = None
        if manifest_path is not None:
            manifest_path = Path(manifest_path)
            if not manifest_path.is_file():
                return {**result, "reason": "installation_manifest_missing"}
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            if (manifest.get("app") != "KCD2 Language Journal Desktop"
                    or Path(manifest.get("install_dir", "")).resolve() != manifest_path.parent.resolve()):
                return {**result, "reason": "invalid_installation_manifest"}
            old_game = manifest.get("game_dir")
            if old_game and Path(old_game).resolve() != gdir:
                return {**result, "reason": "different_game_directory"}
            previous_entries = manifest.get("game_files") or []
        if _game_running():
            return {**result, "reason": "game_running"}
        previous = {_entry_path(gdir, entry): entry for entry in previous_entries or []}
        planned: list[tuple[str, Path, Path, str, str | None]] = []
        for rel, src in sources.items():
            if src is None:
                return {**result, "reason": f"source_component_missing:{Path(rel).name}"}
            dst = _owned_destination(gdir, rel)
            source_hash = _sha256_file(src)
            current = _sha256_file(dst) if dst.exists() else None
            recorded = previous.get(dst)
            if current is not None and (recorded is None or current != recorded.get("sha256")):
                if current == source_hash and recorded is None:
                    # An identical file from a manual installation remains externally owned.
                    continue
                return {**result, "reason": "component_modified_or_unowned", "path": str(dst)}
            planned.append((rel, src, dst, source_hash, current))

        entries = []
        for rel, src, dst, source_hash, current in planned:
            entries.append({"path": str(dst), "rel": rel, "sha256": source_hash, "owned_by_us": True})
            if current == source_hash:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            incoming = _stage_file(src, dst)
            temp_paths.append(incoming)
            backup = None
            if current is not None:
                backup = _stage_file(dst, dst)
                temp_paths.append(backup)
            staged[dst] = (incoming, backup)

        if staged and _game_running():
            return {**result, "reason": "game_running"}
        for _, _, dst, _, current in planned:
            if (_sha256_file(dst) if dst.exists() else None) != current:
                raise ValueError(f"component_changed_during_deploy: {dst}")
        for dst, (incoming, _) in staged.items():
            os.replace(incoming, dst)
            changed.append(dst)
        if manifest is not None:
            merged = {entry["rel"].casefold(): entry for entry in previous_entries}
            merged.update({entry["rel"].casefold(): entry for entry in entries})
            manifest["game_files"] = list(merged.values())
            manifest["game_dir"] = str(gdir)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=manifest_path.parent,
                prefix=".kcdlj-manifest-", delete=False,
            ) as stream:
                temp_manifest = Path(stream.name)
                temp_paths.append(temp_manifest)
                json.dump(manifest, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_manifest, manifest_path)
        return {**result, "ok": True, "installed_files": entries}
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        rollback_errors = []
        for dst in reversed(changed):
            _, backup = staged[dst]
            try:
                if backup is None:
                    dst.unlink()
                else:
                    os.replace(backup, dst)
            except OSError as error:
                rollback_errors.append(str(error))
                if backup is not None:
                    temp_paths.remove(backup)
                    rollback_errors.append(f"Recovery copy: {backup}")
        return {**result, "reason": "deploy_failed", "error": str(exc), "rollback_errors": rollback_errors}
    finally:
        for path in temp_paths:
            path.unlink(missing_ok=True)


def remove_deployed_components(manifest_entries: list[dict], game_dir: Path | str | None) -> dict:
    removed: list[str] = []
    preserved: list[dict] = []
    errors: list[dict] = []
    if not manifest_entries:
        return {"ok": True, "removed": removed, "preserved": preserved}
    if not validate_kcd2_game_dir(game_dir)["valid"]:
        return {"ok": False, "reason": "invalid_game_dir"}
    gdir = Path(game_dir).resolve()
    try:
        if _game_running():
            return {"ok": False, "reason": "game_running"}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": "game_status_unavailable", "error": str(exc)}
    for entry in manifest_entries:
        raw_path = entry.get("path", "") if isinstance(entry, dict) else ""
        try:
            path = _entry_path(gdir, entry)
            if not path.exists():
                continue
            if _sha256_file(path) != entry.get("sha256"):
                preserved.append({"path": raw_path, "reason": "sha256_mismatch"})
                continue
            path.unlink()
            removed.append(str(path))
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append({"path": raw_path, "reason": str(exc)})
    return {"ok": not errors, "removed": removed, "preserved": preserved, "errors": errors}


def cli_main(argv: list[str] | None = None) -> int:
    """JSON CLI helper invoked by installers/uninstallers via the frozen EXE (--install-helper)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detect-game", action="store_true")
    parser.add_argument("--check-deps", action="store_true")
    parser.add_argument("--deploy-game", action="store_true")
    parser.add_argument("--remove-game", action="store_true")
    parser.add_argument("--fix-speaklog", action="store_true")
    parser.add_argument("--steam-status", action="store_true")
    parser.add_argument("--steam-configure", action="store_true")
    parser.add_argument("--steam-unconfigure", action="store_true")
    parser.add_argument("--game-dir", type=Path, default=None)
    parser.add_argument("--source-root", type=Path, default=None)
    parser.add_argument("--install-scaleform", action="store_true")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--target", type=Path, default=None)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--steam-path", type=Path, default=None)
    parser.add_argument("--profile-ids", type=str, default=None)
    parser.add_argument("--allow-all-profiles", action="store_true")
    parser.add_argument("--restart-steam", action="store_true")
    args = parser.parse_args(argv)

    data_dir = args.data_dir or get_default_data_dir()
    if args.data_dir is not None:
        os.environ["KCDLJ_DATA_DIR"] = str(args.data_dir)

    manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig")) if args.manifest else {}

    if args.detect_game:
        res = {"ok": True, "installations": detect_kcd2_installations()}
    elif args.check_deps:
        res = check_dependencies(args.game_dir, bundle_dir=args.source_root)
    elif args.deploy_game:
        if not args.game_dir:
            res = {"ok": False, "reason": "game_dir_required"}
        else:
            res = deploy_own_game_components(
                args.game_dir,
                args.source_root,
                install_scaleform=args.install_scaleform,
                previous_entries=manifest.get("game_files"),
            )
    elif args.remove_game:
        if not args.manifest:
            res = {"ok": False, "reason": "manifest_required"}
        else:
            res = remove_deployed_components(manifest.get("game_files") or [], manifest.get("game_dir"))
    elif args.fix_speaklog:
        if not args.game_dir:
            res = {"ok": False, "reason": "game_dir_required"}
        else:
            res = ensure_soundframework_speaklog(args.game_dir)
    elif args.steam_status:
        res = {
            "ok": True,
            "configured": is_steam_launch_configured(steam_path=args.steam_path, data_dir=data_dir),
            "profiles": list_steam_profiles(steam_path=args.steam_path, data_dir=data_dir),
        }
    elif args.steam_configure:
        pids = [x.strip() for x in args.profile_ids.split(",") if x.strip()] if args.profile_ids else None
        res = configure_steam_launch(
            args.source_root or ROOT,
            steam_path=args.steam_path,
            data_dir=data_dir,
            restart_steam=args.restart_steam,
            allow_force_kill=False,
            profile_ids=pids,
            allow_all_profiles=args.allow_all_profiles,
            launch_target=args.target,
        )
    elif args.steam_unconfigure:
        pids = [x.strip() for x in args.profile_ids.split(",") if x.strip()] if args.profile_ids else None
        res = unconfigure_steam_launch(
            steam_path=args.steam_path,
            data_dir=data_dir,
            restart_steam=args.restart_steam,
            allow_force_kill=False,
            profile_ids=pids,
        )
    else:
        res = {"ok": False, "reason": "no_action_specified"}

    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok", True) else 1
