"""Opt-in stage marks. Each process writes its own diagnostic file."""
import json
import os
from pathlib import Path


TRACE_DIR = os.environ.get("KCDLJ_CAPTURE_TRACE_DIR")


def emit(component, rows):
    if not TRACE_DIR or not rows:
        return
    try:
        path = Path(TRACE_DIR) / f"{component}_{os.getpid()}.jsonl"
        with path.open("a", encoding="utf8") as stream:
            stream.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    except OSError:
        # Diagnostics must not affect SQLite or the checkpoint.
        pass
