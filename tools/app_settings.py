"""Application data paths, KCD2 game directory discovery, and capture_settings.json I/O."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from journal_constants import GAME_DEFAULT

def get_default_data_dir() -> Path:
    """Return persistent user data directory (%LOCALAPPDATA%/KCD2LanguageJournal on Windows, XDG_DATA_HOME on Linux)."""
    env_dir = os.environ.get("KCDLJ_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "KCD2LanguageJournal"
        return Path.home() / ".kcd2_language_journal"
    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    xdg_dir = (Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")) / "KCD2LanguageJournal"
    legacy_dir = Path.home() / ".kcd2_language_journal"
    if legacy_dir.is_dir() and not xdg_dir.exists():
        return legacy_dir
    return xdg_dir


def locate_kcd2_game_dir(explicit_dir: Path | None = None) -> Path | None:
    """Auto-detect Kingdom Come: Deliverance II installation via explicit path, env, settings, Steam VDF, or default."""
    if os.environ.get("KCDLJ_STRICT_TEST_ISOLATION") == "1":
        supplied = explicit_dir if explicit_dir is not None else os.environ.get("KCD2_GAME_DIR", "").strip()
        if not supplied:
            raise ValueError("Strict test isolation requires an explicit game directory")
        game_dir = Path(supplied).resolve()
        if not (game_dir / "Localization").is_dir():
            raise ValueError(f"Invalid test game directory: {game_dir}")
        env_dir = os.environ.get("KCD2_GAME_DIR", "").strip()
        if explicit_dir is not None and env_dir and game_dir != Path(env_dir).resolve():
            raise ValueError(f"Test game directory differs from KCD2_GAME_DIR: {game_dir}")
        return game_dir
    candidates: list[Path] = []
    if explicit_dir is not None:
        candidates.append(Path(explicit_dir))
    env_game = os.environ.get("KCD2_GAME_DIR", "").strip()
    if env_game:
        candidates.append(Path(env_game))
    try:
        saved_gd = str(load_capture_settings().get("game_dir") or "").strip()
        if saved_gd:
            candidates.append(Path(saved_gd))
    except Exception:
        pass

    steam_roots: list[Path] = []
    try:
        from steam_launch import find_steam_path
        sp = find_steam_path()
        if sp is not None:
            steam_roots.append(sp)
    except Exception:
        pass
    if os.name == "nt":
        fallback_roots = (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam",
        )
    else:
        fallback_roots = (
            Path.home() / ".steam" / "steam",
            Path.home() / ".steam" / "root",
            Path.home() / ".local" / "share" / "Steam",
            Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            Path.home() / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
        )
    for fallback_root in fallback_roots:
        if fallback_root not in steam_roots and fallback_root.is_dir():
            steam_roots.append(fallback_root)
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
                        candidates.append(lib / "steamapps" / "common" / "KingdomComeDeliverance2")
                except OSError:
                    pass
        candidates.append(sroot / "steamapps" / "common" / "KingdomComeDeliverance2")

    for cand in candidates:
        loc_dir = cand / "Localization"
        if loc_dir.is_dir() and any(loc_dir.glob("*_xml.pak")):
            return cand
    for cand in candidates:
        if (cand / "Localization").is_dir():
            return cand
    if (GAME_DEFAULT / "Localization").is_dir():
        return GAME_DEFAULT
    return None



def load_capture_settings(data_dir: Path | None = None) -> dict:
    """Load capture and typography settings with safe defaults."""
    base = data_dir or get_default_data_dir()
    cfg_path = base / "capture_settings.json"
    defaults = {
        "record_ambient": False,
        "subtitle_fallback_enabled": False,
        "audio_preload_on_start": False,
        "audio_pak_index_cache": False,
        "ui_mode": "desktop_overlay",
        "ui_locale": "auto",
        "game_dir": "",
        "list_font_size": 14,
        "conv_newest_first": False,
        "conv_follow_mode": "scroll_top_keep",
        "field_styles": {},
    }
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                defaults["record_ambient"] = bool(raw.get("record_ambient", False))
                defaults["subtitle_fallback_enabled"] = bool(raw.get("subtitle_fallback_enabled", False))
                defaults["audio_preload_on_start"] = bool(raw.get("audio_preload_on_start", False))
                defaults["audio_pak_index_cache"] = bool(raw.get("audio_pak_index_cache", False))
                # Deprecated no-op: preserve only if explicitly present in legacy config.
                if "dedup_ambient" in raw:
                    defaults["dedup_ambient"] = bool(raw["dedup_ambient"])
                defaults["conv_newest_first"] = bool(raw.get("conv_newest_first", False))
                um = str(raw.get("ui_mode") or "desktop_overlay").strip().lower()
                if um in ("classic_scaleform", "desktop_overlay"):
                    defaults["ui_mode"] = um
                defaults["ui_locale"] = str(raw.get("ui_locale") or "auto").strip().lower() or "auto"
                defaults["game_dir"] = str(raw.get("game_dir") or "").strip()
                fm = str(raw.get("conv_follow_mode") or "scroll_top_keep")
                if fm in ("follow_new", "lock_current", "scroll_top_keep"):
                    defaults["conv_follow_mode"] = fm
                if raw.get("list_font_size"):
                    defaults["list_font_size"] = max(12, min(26, int(raw["list_font_size"])))
                if isinstance(raw.get("field_styles"), dict):
                    defaults["field_styles"] = raw["field_styles"]
        except (OSError, ValueError, TypeError):
            pass
    return defaults


def save_capture_settings(settings: dict, data_dir: Path | None = None) -> dict:
    """Atomically save capture and per-field typography settings, preserving unspecified keys."""
    base = data_dir or get_default_data_dir()
    base.mkdir(parents=True, exist_ok=True)
    merged = load_capture_settings(base)
    if "field_styles" in settings and isinstance(settings["field_styles"], dict):
        fs = dict(merged.get("field_styles") or {})
        fs.update(settings["field_styles"])
        merged["field_styles"] = fs
    for k in (
        "record_ambient",
        "subtitle_fallback_enabled",
        "audio_preload_on_start",
        "audio_pak_index_cache",
        "dedup_ambient",
        "list_font_size",
        "conv_newest_first",
        "conv_follow_mode",
        "ui_mode",
        "ui_locale",
        "game_dir",
    ):
        if k in settings:
            merged[k] = settings[k]
    um = str(merged.get("ui_mode") or "desktop_overlay").strip().lower()
    if um not in ("classic_scaleform", "desktop_overlay"):
        um = "desktop_overlay"
    fm = str(merged.get("conv_follow_mode") or "scroll_top_keep")
    if fm not in ("follow_new", "lock_current", "scroll_top_keep"):
        fm = "scroll_top_keep"
    clean = {
        "record_ambient": bool(merged.get("record_ambient", False)),
        "subtitle_fallback_enabled": bool(merged.get("subtitle_fallback_enabled", False)),
        "audio_preload_on_start": bool(merged.get("audio_preload_on_start", False)),
        "audio_pak_index_cache": bool(merged.get("audio_pak_index_cache", False)),
        "ui_mode": um,
        "ui_locale": str(merged.get("ui_locale") or "auto").strip().lower() or "auto",
        "game_dir": str(merged.get("game_dir") or "").strip(),
        "conv_newest_first": bool(merged.get("conv_newest_first", False)),
        "conv_follow_mode": fm,
        "list_font_size": max(12, min(26, int(merged.get("list_font_size") or 14))),
        "field_styles": merged.get("field_styles") if isinstance(merged.get("field_styles"), dict) else {},
    }
    if "dedup_ambient" in merged:
        clean["dedup_ambient"] = bool(merged["dedup_ambient"])
    cfg_path = base / "capture_settings.json"
    tmp = cfg_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, cfg_path)
    return clean

