"""Sanitized user diagnostic bundle exporter (excludes DBs, secrets, and personal paths)."""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

_WIN_USER_RE = re.compile(
    r"([A-Za-z]:(?:\\\\|\\|/)Users(?:\\\\|\\|/))([^\\\\/:\"*?<>|\r\n]+)",
    re.IGNORECASE,
)
_STEAM_USERDATA_RE = re.compile(
    r"(userdata(?:\\\\|\\|/))(\d+)",
    re.IGNORECASE,
)
_QUOTED_WIN_PATH_RE = re.compile(
    r"(['\"])(?:[A-Za-z]:(?:\\\\|\\|/)|(?:\\\\|//)[A-Za-z0-9_.\- ]+(?:\\\\|\\|/))[^'\"\r\n]+\1",
)
_WIN_DRIVE_PATH_RE = re.compile(
    r"[A-Za-z]:(?:\\\\|\\|/)(?:[^\r\n\"'<>|;)}\]:]*(?:\\\\|\\|/))?"
    r"(?:[^\r\n\"'<>|;)}\]:\s]+(?:\s+[^\r\n\"'<>|;)}\]:\s]+)*\.[A-Za-z0-9]{1,32}|[^\s\"'<>|\r\n,;)}\]]+)",
)
_UNC_PATH_RE = re.compile(
    r"(?:\\\\|//)[A-Za-z0-9_.\- ]+(?:\\\\|\\|/)(?:[^\r\n\"'<>|;)}\]:]*(?:\\\\|\\|/))?"
    r"(?:[^\r\n\"'<>|;)}\]:\s]+(?:\s+[^\r\n\"'<>|;)}\]:\s]+)*\.[A-Za-z0-9]{1,32}|[^\s\"'<>|\r\n,;)}\]]+)",
)
_SENSITIVE_KV_LINE_RE = re.compile(
    r"^(\s*(?:game_dir|data_dir|install_dir|kcd_log|log_path|steam_path|LaunchOptions)\s*[=:]\s*)(.+)$",
    re.IGNORECASE | re.MULTILINE,
)

SAFE_CAPTURE_KEYS = frozenset({
    "ui_mode",
    "ui_locale",
    "primary_lang",
    "subtitle_fallback_enabled",
    "hotkey_mode",
    "playback_speed",
})


def sanitize_text(text: str, extra_paths: tuple[str, ...] = ()) -> str:
    """Redact Windows usernames (including spaces/Unicode), Steam userdata IDs, and explicit paths."""
    out = text
    for raw in extra_paths:
        if raw and len(raw) >= 4:
            variants = {
                raw,
                raw.replace("\\", "/"),
                raw.replace("\\", "\\\\"),
                json.dumps(raw)[1:-1],
            }
            for variant in sorted(variants, key=len, reverse=True):
                if variant:
                    out = out.replace(variant, "<REDACTED_PATH>")
    out = _SENSITIVE_KV_LINE_RE.sub(r"\1<REDACTED_VALUE>", out)
    out = _QUOTED_WIN_PATH_RE.sub(r"\1<REDACTED_PATH>\1", out)
    out = _WIN_USER_RE.sub(r"\1<REDACTED_USER>", out)
    out = _STEAM_USERDATA_RE.sub(r"\1<REDACTED_STEAM_ID>", out)
    out = _WIN_DRIVE_PATH_RE.sub("<REDACTED_PATH>", out)
    out = _UNC_PATH_RE.sub("<REDACTED_PATH>", out)
    return out


def _sanitize_capture_settings(raw_text: str) -> str:
    try:
        data = json.loads(raw_text)
    except Exception:
        return json.dumps({"parse_error": True}, indent=2) + "\n"
    if not isinstance(data, dict):
        return json.dumps({"invalid_type": True}, indent=2) + "\n"
    filtered = {k: data[k] for k in sorted(SAFE_CAPTURE_KEYS) if k in data}
    return json.dumps(filtered, indent=2, ensure_ascii=False) + "\n"


def _sanitize_steam_launch_state(raw_text: str) -> str:
    try:
        data = json.loads(raw_text)
    except Exception:
        return json.dumps({"parse_error": True}, indent=2) + "\n"
    if not isinstance(data, dict):
        return json.dumps({"invalid_type": True}, indent=2) + "\n"
    profiles = data.get("profiles")
    profile_count = len(profiles) if isinstance(profiles, dict) else 0
    has_saved = False
    if isinstance(profiles, dict):
        for val in profiles.values():
            if isinstance(val, dict) and val.get("original_launch_options") is not None:
                has_saved = True
                break
    safe = {
        "version": data.get("version"),
        "configured_profile_count": profile_count,
        "has_saved_launch_options": has_saved,
    }
    return json.dumps(safe, indent=2, ensure_ascii=False) + "\n"


def _sanitize_install_manifest(raw_text: str) -> str:
    try:
        data = json.loads(raw_text)
    except Exception:
        return json.dumps({"parse_error": True}, indent=2) + "\n"
    if not isinstance(data, dict):
        return json.dumps({"invalid_type": True}, indent=2) + "\n"
    safe = {
        "app": data.get("app"),
        "version": data.get("version"),
        "file_count": len(data.get("files") or []),
        "game_files_count": len(data.get("game_files") or []),
        "preserved_lgpl_count": len(data.get("preserved_lgpl") or []),
    }
    return json.dumps(safe, indent=2, ensure_ascii=False) + "\n"


def _sanitize_exe_inventory(raw_text: str) -> str:
    try:
        data = json.loads(raw_text)
    except Exception:
        return json.dumps({"parse_error": True}, indent=2) + "\n"
    if not isinstance(data, dict):
        return json.dumps({"invalid_type": True}, indent=2) + "\n"
    safe = {
        "python": data.get("python"),
        "distributions": data.get("distributions"),
        "custom_libsndfile": data.get("custom_libsndfile"),
        "authenticode_table_present": data.get("authenticode_table_present"),
        "archive_entry_count": len(data.get("archive_entries") or []),
        "python_module_count": len(data.get("python_modules") or []),
    }
    return json.dumps(safe, indent=2, ensure_ascii=False) + "\n"


def preview_diagnostics(
    data_dir: Path,
    install_dir: Path | None = None,
) -> dict[str, str]:
    """Build the exact sanitized diagnostic entries in memory for user preview."""
    data_dir = Path(data_dir)
    redact_candidates = tuple(
        p for p in (
            os.environ.get("USERPROFILE", ""),
            os.environ.get("LOCALAPPDATA", ""),
            str(data_dir),
            str(install_dir) if install_dir else "",
        )
        if p
    )

    entries: dict[str, str] = {}
    for name in ("crash.log", "supervisor.log", "overlay_focus.log"):
        src = data_dir / name
        if src.is_file():
            raw = src.read_text(encoding="utf-8", errors="replace")
            entries[f"data/{name}"] = sanitize_text(raw, redact_candidates)

    cs_path = data_dir / "capture_settings.json"
    if cs_path.is_file():
        entries["data/capture_settings.json"] = _sanitize_capture_settings(
            cs_path.read_text(encoding="utf-8", errors="replace")
        )

    sl_path = data_dir / "steam_launch_state.json"
    if sl_path.is_file():
        entries["data/steam_launch_state.json"] = _sanitize_steam_launch_state(
            sl_path.read_text(encoding="utf-8", errors="replace")
        )

    if install_dir:
        inst = Path(install_dir)
        man_path = inst / "install_manifest.json"
        if man_path.is_file():
            entries["install/install_manifest.json"] = _sanitize_install_manifest(
                man_path.read_text(encoding="utf-8", errors="replace")
            )
        inv_path = inst / "_internal" / "licenses" / "EXE_INVENTORY.json"
        if inv_path.is_file():
            entries["install/EXE_INVENTORY.json"] = _sanitize_exe_inventory(
                inv_path.read_text(encoding="utf-8", errors="replace")
            )

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "included_files": sorted(entries.keys()),
        "excluded_note": "journal.db, *.sqlite, *.kcdlj, *.pak, *.ogg, Steam IDs, LaunchOptions, and personal paths are excluded/redacted.",
    }
    entries["diagnostic_summary.json"] = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    return entries


def export_diagnostics(
    data_dir: Path,
    output_zip: Path,
    install_dir: Path | None = None,
) -> Path:
    """Create a sanitized ZIP archive of logs and allowlisted config for bug reports."""
    output_zip = Path(output_zip)
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    entries = preview_diagnostics(data_dir, install_dir=install_dir)
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in sorted(entries.items()):
            zf.writestr(arcname, content)
    return output_zip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export sanitized KCD2 Language Journal diagnostics.")
    parser.add_argument("--data-dir", default="", help="Path to KCD2LanguageJournal data directory.")
    parser.add_argument("--install-dir", default="", help="Optional path to installed application directory.")
    parser.add_argument("--output", default="", help="Output ZIP path.")
    parser.add_argument("--preview", action="store_true", help="Print sanitized preview to stdout without writing ZIP unless --output is set.")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir) if args.data_dir else Path(
        os.environ.get("KCDLJ_DATA_DIR") or (Path(os.environ.get("LOCALAPPDATA", ".")) / "KCD2LanguageJournal")
    )
    if args.install_dir:
        install_dir: Path | None = Path(args.install_dir)
    elif getattr(sys, "frozen", False):
        install_dir = Path(sys.executable).resolve().parent
    else:
        cand = Path(os.environ.get("LOCALAPPDATA", ".")) / "Programs" / "KCD2LanguageJournal"
        install_dir = cand if cand.is_dir() else None

    if args.preview:
        entries = preview_diagnostics(data_dir, install_dir=install_dir)
        print(json.dumps({"ok": True, "preview": entries}, indent=2, ensure_ascii=False))
        if not args.output:
            return 0

    out = Path(args.output) if args.output else (Path.cwd() / f"kcdlj_diagnostics_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip")
    export_diagnostics(data_dir, out, install_dir=install_dir)
    print(f"Created sanitized diagnostic bundle: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
