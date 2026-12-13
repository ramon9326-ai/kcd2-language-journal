"""Shared constants, language tables, and runtime storage paths for KCD2 Language Journal."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
GAME_DEFAULT = (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
                / "Steam" / "steamapps" / "common" / "KingdomComeDeliverance2")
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
    "cs": 1771305,
    "en": 1771306,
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

