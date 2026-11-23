"""Steam LaunchOptions integration for KCD2 Language Journal (AppID 1771300)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from profile_db import get_default_data_dir

KCD2_APP_ID = "1771300"
WRAPPER_FILENAME = "steam_launch_wrapper.cmd"


def find_steam_path() -> Path | None:
    """Locate the Steam installation directory from Windows Registry or common paths."""
    try:
        import winreg

        for reg_root, subkey in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
        ):
            try:
                with winreg.OpenKey(reg_root, subkey) as key:
                    for val_name in ("SteamPath", "InstallPath"):
                        try:
                            val, _ = winreg.QueryValueEx(key, val_name)
                            p = Path(str(val))
                            if p.is_dir():
                                return p
                        except OSError:
                            continue
            except OSError:
                continue
    except ImportError:
        pass

    for cand in (Path(r"C:\Program Files (x86)\Steam"), Path(r"C:\Steam"), Path(r"D:\Steam")):
        if (cand / "steam.exe").is_file() or (cand / "userdata").is_dir():
            return cand
    return None


def find_localconfig_vdfs(steam_path: Path | None = None) -> list[Path]:
    """Return all userdata/*/config/localconfig.vdf files."""
    sp = steam_path or find_steam_path()
    if not sp:
        return []
    ud = sp / "userdata"
    if not ud.is_dir():
        return []
    return sorted(ud.glob("*/config/localconfig.vdf"))


def get_wrapper_path(data_dir: Path | None = None) -> Path:
    base = data_dir or get_default_data_dir()
    return base / WRAPPER_FILENAME


def build_wrapper_script(repo_root: Path, data_dir: Path | None = None) -> Path:
    """Create/update the Steam launch wrapper .cmd that starts journal_supervisor then runs %command%."""
    wrapper = get_wrapper_path(data_dir)
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    vbs = repo_root / "Start_KCD2_Language_Journal_Hidden.vbs"
    content = (
        "@echo off\r\n"
        f'if exist "{vbs}" wscript.exe "{vbs}"\r\n'
        "%*\r\n"
    )
    wrapper.write_text(content, encoding="utf-8")
    return wrapper


def _find_app_block_span(text: str, app_id: str = KCD2_APP_ID) -> tuple[int, int] | None:
    """Find (open_brace_idx, close_brace_idx) of the VDF section for app_id."""
    pattern = re.compile(rf'"{re.escape(app_id)}"\s*\{{')
    for m in pattern.finditer(text):
        brace_start = m.end() - 1
        depth = 0
        in_quotes = False
        escaped = False
        for i in range(brace_start, len(text)):
            ch = text[i]
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_quotes:
                escaped = True
                continue
            if ch == '"':
                in_quotes = not in_quotes
                continue
            if not in_quotes:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return (brace_start, i)
    return None


def _escape_vdf_value(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"')


def _unescape_vdf_value(val: str) -> str:
    return val.replace('\\"', '"').replace("\\\\", "\\")


def get_steam_launch_options(vdf_path: Path, app_id: str = KCD2_APP_ID) -> str | None:
    """Read current LaunchOptions for app_id from localconfig.vdf, or None if unset."""
    try:
        txt = vdf_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    span = _find_app_block_span(txt, app_id)
    if not span:
        return None
    block = txt[span[0] : span[1] + 1]
    m = re.search(r'"LaunchOptions"\s+"((?:\\.|[^"\\])*)"', block)
    if not m:
        return None
    return _unescape_vdf_value(m.group(1))


def is_steam_launch_configured(
    steam_path: Path | None = None,
    data_dir: Path | None = None,
    app_id: str = KCD2_APP_ID,
) -> bool:
    """Check whether wrapper script exists and at least one localconfig.vdf points LaunchOptions to it."""
    wrapper = get_wrapper_path(data_dir)
    if not wrapper.is_file():
        return False
    vdfs = find_localconfig_vdfs(steam_path)
    if not vdfs:
        return False
    for vdf in vdfs:
        opts = get_steam_launch_options(vdf, app_id)
        if opts and WRAPPER_FILENAME.lower() in opts.lower():
            return True
    return False


def _set_launch_options_in_vdf(vdf_path: Path, launch_value: str | None, app_id: str = KCD2_APP_ID) -> bool:
    """Update or insert LaunchOptions inside app_id section of localconfig.vdf. Returns True if modified."""
    txt = vdf_path.read_text(encoding="utf-8", errors="replace")
    span = _find_app_block_span(txt, app_id)
    if not span:
        # Try inserting a minimal app block inside "apps" { ... }
        apps_span = _find_app_block_span(txt, "apps")
        if not apps_span or launch_value is None:
            return False
        close_idx = apps_span[1]
        esc = _escape_vdf_value(launch_value)
        ins = f'\t\t\t\t\t"{app_id}"\n\t\t\t\t\t{{\n\t\t\t\t\t\t"LaunchOptions"\t\t"{esc}"\n\t\t\t\t\t}}\n'
        new_txt = txt[:close_idx] + ins + txt[close_idx:]
    else:
        b_start, b_end = span
        block = txt[b_start : b_end + 1]
        m = re.search(r'([ \t]*"LaunchOptions"\s+)"((?:\\.|[^"\\])*)"([ \t]*\r?\n?)', block)
        if launch_value is None:
            if not m:
                return False
            new_block = block[: m.start()] + block[m.end() :]
        elif m:
            esc = _escape_vdf_value(launch_value)
            new_block = block[: m.start(2)] + esc + block[m.end(2) :]
        else:
            esc = _escape_vdf_value(launch_value)
            # Detect indentation of child keys in block
            ind_m = re.search(r'\n([ \t]+)"', block)
            ind = ind_m.group(1) if ind_m else "\t\t\t\t\t\t"
            insert_pos = len(block) - 1
            prefix = "" if block[:insert_pos].endswith("\n") else "\n"
            closing_ind = ind[:-1] if ind.endswith("\t") else ind
            new_block = block[:insert_pos] + f'{prefix}{ind}"LaunchOptions"\t\t"{esc}"\n{closing_ind}' + block[insert_pos:]
        new_txt = txt[:b_start] + new_block + txt[b_end + 1 :]

    if new_txt == txt:
        return False
    bak = vdf_path.with_suffix(".vdf.lj_bak")
    if not bak.exists():
        shutil.copy2(vdf_path, bak)
    tmp = vdf_path.with_suffix(".vdf.tmp")
    tmp.write_text(new_txt, encoding="utf-8")
    os.replace(tmp, vdf_path)
    return True


def is_steam_running() -> bool:
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq steam.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "steam.exe" in (res.stdout or "").lower()
    except Exception:
        return False


def _shutdown_steam(steam_exe: Path) -> None:
    if steam_exe.is_file():
        try:
            subprocess.Popen(
                [str(steam_exe), "-shutdown"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            pass
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if not is_steam_running():
            return
        time.sleep(0.35)
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "steam.exe"],
            capture_output=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def configure_steam_launch(
    repo_root: Path,
    steam_path: Path | None = None,
    data_dir: Path | None = None,
    app_id: str = KCD2_APP_ID,
    restart_steam: bool = True,
) -> dict:
    """Write wrapper script and inject it into Steam LaunchOptions for KCD2."""
    sp = steam_path or find_steam_path()
    if not sp:
        return {"ok": False, "reason": "steam_not_found"}
    vdfs = find_localconfig_vdfs(sp)
    if not vdfs:
        return {"ok": False, "reason": "localconfig_not_found"}

    wrapper = build_wrapper_script(repo_root, data_dir)
    steam_was_running = restart_steam and is_steam_running()
    steam_exe = sp / "steam.exe"
    if steam_was_running:
        _shutdown_steam(steam_exe)

    updated_files = []
    launch_preview = f'"{wrapper}" %command%'
    for vdf in vdfs:
        cur = get_steam_launch_options(vdf, app_id) or ""
        if WRAPPER_FILENAME.lower() in cur.lower():
            continue
        extra = cur.replace("%command%", "").strip()
        new_val = f'"{wrapper}" %command%' + (f" {extra}" if extra else "")
        if _set_launch_options_in_vdf(vdf, new_val, app_id):
            updated_files.append(str(vdf))

    if steam_was_running and steam_exe.is_file():
        try:
            subprocess.Popen([str(steam_exe), "-silent"])
        except OSError:
            pass

    return {
        "ok": True,
        "wrapper": str(wrapper),
        "launch_options": launch_preview,
        "updated_files": updated_files,
        "steam_restarted": steam_was_running,
    }


def unconfigure_steam_launch(
    steam_path: Path | None = None,
    data_dir: Path | None = None,
    app_id: str = KCD2_APP_ID,
    restart_steam: bool = True,
) -> dict:
    """Remove KCD2 Language Journal wrapper from Steam LaunchOptions."""
    sp = steam_path or find_steam_path()
    if not sp:
        return {"ok": False, "reason": "steam_not_found"}
    vdfs = find_localconfig_vdfs(sp)
    wrapper = get_wrapper_path(data_dir)
    steam_was_running = restart_steam and is_steam_running()
    steam_exe = sp / "steam.exe"
    if steam_was_running:
        _shutdown_steam(steam_exe)

    updated = []
    for vdf in vdfs:
        cur = get_steam_launch_options(vdf, app_id)
        if not cur or WRAPPER_FILENAME.lower() not in cur.lower():
            continue
        cleaned = re.sub(r'"[^"]*steam_launch_wrapper\.cmd"\s*%command%\s*', "", cur, flags=re.I).strip()
        if _set_launch_options_in_vdf(vdf, cleaned or None, app_id):
            updated.append(str(vdf))

    if steam_was_running and steam_exe.is_file():
        try:
            subprocess.Popen([str(steam_exe), "-silent"])
        except OSError:
            pass
    return {"ok": True, "updated_files": updated, "steam_restarted": steam_was_running}
