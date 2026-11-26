#!/usr/bin/env python3
"""Compatibility shim: canonical module lives in tools/audio_probe.py."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_TOOLS = Path(__file__).resolve().parents[2] / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

_TARGET = _TOOLS / "audio_probe.py"
_SPEC = importlib.util.spec_from_file_location("audio_probe", _TARGET)
_MOD = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
sys.modules[__name__] = _MOD
sys.modules["audio_probe"] = _MOD
_SPEC.loader.exec_module(_MOD)

if __name__ == "__main__":
    raise SystemExit(_MOD.main())
