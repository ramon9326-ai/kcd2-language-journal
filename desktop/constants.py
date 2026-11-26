"""Shared desktop constants, paths, and language tables."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
TOOLS_DIR = ROOT / "tools"
WORKER_PATH = TOOLS_DIR / "audio_worker.py"

TEXT_LANGS = [
    ("ru", "RU Русский", "Russian"),
    ("cs", "CS Čeština", "Czech"),
    ("en", "EN English", "English"),
    ("pl", "PL Polski", "Polish"),
    ("fr", "FR Français", "French"),
    ("de", "DE Deutsch", "German"),
    ("ja", "JA 日本語", "Japanese"),
    ("es", "ES Español", "Spanish"),
]
CODE_TO_XML = {c: x for c, _lbl, x in TEXT_LANGS}
