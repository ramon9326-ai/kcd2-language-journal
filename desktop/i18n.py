"""UI localization loader for KCD2 Language Journal Desktop/Overlay (all 16 KCD2 languages)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from journal_store import ALL_16_LANGS, get_active_game_text_lang

_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
_STRINGS_CACHE: dict[str, dict[str, str]] | None = None
SUPPORTED_UI_LOCALES: tuple[str, ...] = tuple(row[0] for row in ALL_16_LANGS)


def load_ui_strings() -> dict[str, dict[str, str]]:
    global _STRINGS_CACHE
    if _STRINGS_CACHE is not None:
        return _STRINGS_CACHE
    path = _ROOT / "locales" / "desktop_strings.json"
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                _STRINGS_CACHE = raw
                return _STRINGS_CACHE
        except (OSError, ValueError, TypeError):
            pass
    _STRINGS_CACHE = {}
    return _STRINGS_CACHE


def resolve_ui_locale(setting_val: str | None, game_dir: Path | None = None) -> str:
    """Resolve effective UI locale from user setting ('auto' or code) and active game language."""
    norm = str(setting_val or "auto").strip().lower()
    if norm and norm != "auto" and norm in SUPPORTED_UI_LOCALES:
        return norm
    if game_dir is not None:
        detected = get_active_game_text_lang(game_dir)
        if detected in SUPPORTED_UI_LOCALES:
            return detected
    return "en"


def tr(locale: str, key_: str, /, **fmt) -> str:
    strings = load_ui_strings()
    loc_map = strings.get(locale) or {}
    val = loc_map.get(key_) or (strings.get("en") or {}).get(key_) or (strings.get("ru") or {}).get(key_) or key_
    if fmt:
        try:
            return val.format(**fmt)
        except Exception:
            return val
    return val
