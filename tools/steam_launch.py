"""Steam LaunchOptions integration for KCD2 Language Journal (AppID 1771300)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from profile_db import get_default_data_dir

KCD2_APP_ID = "1771300"
WRAPPER_FILENAME = "steam_launch_wrapper.cmd" if os.name == "nt" else "steam_launch_wrapper.sh"
STATE_FILENAME = "steam_launch_state.json"
_STEAMID64_BASE = 76561197960265728


def find_steam_path() -> Path | None:
    """Locate the Steam installation directory from Windows Registry or common Linux/Windows paths."""
    if os.name == "nt":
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

    for cand in (
        Path.home() / ".steam" / "steam",
        Path.home() / ".steam" / "root",
        Path.home() / ".local" / "share" / "Steam",
        Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam",
        Path.home() / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
    ):
        if cand.is_dir() and ((cand / "userdata").is_dir() or (cand / "steamapps").is_dir()):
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


def _get_state_path(data_dir: Path | None = None) -> Path:
    base = data_dir or get_default_data_dir()
    return base / STATE_FILENAME


def _load_state(data_dir: Path | None = None) -> dict:
    p = _get_state_path(data_dir)
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("profiles", {})
                return raw
        except (OSError, ValueError):
            pass
    return {"version": 1, "profiles": {}}


def _save_state(data_dir: Path | None, state: dict) -> None:
    p = _get_state_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _is_in_system_temp(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(path)))
    temp_roots: list[Path] = []
    for raw_tmp in (tempfile.gettempdir(), os.environ.get("TEMP", ""), os.environ.get("TMP", "")):
        if raw_tmp and raw_tmp.strip():
            try:
                temp_roots.append(Path(raw_tmp).resolve())
            except OSError:
                pass
    return any(resolved == tr or resolved.is_relative_to(tr) for tr in temp_roots)


def is_temporary_path(path: Path) -> bool:
    """Return True if path resides inside PyInstaller _MEIPASS or an OS temporary directory."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(path)))

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        try:
            mp = Path(meipass).resolve()
            if resolved == mp or resolved.is_relative_to(mp):
                return True
        except OSError:
            pass

    for part in resolved.parts:
        if re.fullmatch(r"_MEI\d+", part, flags=re.IGNORECASE):
            return True

    return _is_in_system_temp(resolved)


def resolve_launch_target(
    repo_root: Path | None = None,
    launch_target: Path | None = None,
    *,
    allow_temp_target: bool = False,
) -> tuple[str | None, Path | None, str]:
    """Resolve and validate the permanent executable or launcher for Steam integration."""
    if launch_target is not None:
        raw = Path(launch_target)
        suf = raw.suffix.lower()
        if suf == ".exe":
            kind = "exe"
        elif suf == ".vbs":
            kind = "vbs"
        elif suf == ".py":
            kind = "py"
        else:
            kind = "app"
    elif getattr(sys, "frozen", False):
        appimage = os.environ.get("APPIMAGE", "").strip()
        if appimage and os.name != "nt":
            raw = Path(appimage)
            kind = "app"
        else:
            raw = Path(sys.executable)
            kind = "exe" if os.name == "nt" else "app"
    else:
        base_root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[1]
        if os.name == "nt":
            raw = base_root / "Start_KCD2_Language_Journal_Hidden.vbs"
            kind = "vbs"
        else:
            raw = base_root / "desktop" / "app.py"
            kind = "py"

    try:
        resolved = raw.resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(raw)))

    if not allow_temp_target and is_temporary_path(resolved):
        return None, resolved, "temporary_launch_target"
    if not resolved.is_file():
        return None, resolved, "launch_target_missing"
    return kind, resolved, "ok"


def build_wrapper_script(
    repo_root: Path,
    data_dir: Path | None = None,
    *,
    launch_target: Path | None = None,
    allow_temp_target: bool = False,
) -> Path:
    """Create/update the Steam launch wrapper (.cmd on Windows, .sh on Linux) pointing to a permanent target."""
    kind, target, reason = resolve_launch_target(
        repo_root,
        launch_target=launch_target,
        allow_temp_target=allow_temp_target,
    )
    if kind is None or target is None:
        if reason == "temporary_launch_target":
            raise ValueError(f"Refusing to point Steam wrapper to temporary path: {target}")
        raise FileNotFoundError(f"Launch target does not exist: {target}")

    wrapper = get_wrapper_path(data_dir)
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        escaped_target = str(target).replace("%", "%%")
        if kind == "exe":
            launch_stmt = '    start "" "%KCDLJ_TARGET%" --steam-launch <nul >nul 2>&1\r\n'
        else:
            launch_stmt = '    start "" wscript.exe "%KCDLJ_TARGET%" <nul >nul 2>&1\r\n'

        content = (
            "@echo off\r\n"
            "setlocal EnableExtensions\r\n"
            "chcp 65001 >nul 2>&1\r\n"
            "echo [KCD2 Language Journal] Starting Language Journal and Kingdom Come: Deliverance II...\r\n"
            f'set "KCDLJ_TARGET={escaped_target}"\r\n'
            'if exist "%KCDLJ_TARGET%" (\r\n'
            f"{launch_stmt}"
            ")\r\n"
            "endlocal\r\n"
            "%*\r\n"
        )
        wrapper.write_bytes(content.encode("utf-8"))
        return wrapper

    escaped_target = str(target).replace('"', '\\"')
    if kind == "py":
        py_exe = str(Path(sys.executable)).replace('"', '\\"')
        launch_line = f'  "{py_exe}" "$KCDLJ_TARGET" --steam-launch >/dev/null 2>&1 &\n'
    elif str(target).lower().endswith(".appimage"):
        launch_line = '  APPIMAGE_EXTRACT_AND_RUN=1 "$KCDLJ_TARGET" --steam-launch >/dev/null 2>&1 &\n'
    else:
        launch_line = '  "$KCDLJ_TARGET" --steam-launch >/dev/null 2>&1 &\n'

    content = (
        "#!/usr/bin/env bash\n"
        "# KCD2 Language Journal Steam Launch Wrapper (Proton)\n"
        'export WINEDLLOVERRIDES="dinput8=n,b${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}"\n'
        f'KCDLJ_TARGET="{escaped_target}"\n'
        'if [ -f "$KCDLJ_TARGET" ]; then\n'
        f"{launch_line}"
        "fi\n"
        'exec "$@"\n'
    )
    wrapper.write_bytes(content.encode("utf-8"))
    wrapper.chmod(0o755)
    return wrapper


def verify_wrapper_script(wrapper_path: Path, *, allow_temp_target: bool = False) -> dict:
    """Verify that wrapper_path exists, parses cleanly, and points to an existing non-temp target."""
    if not wrapper_path.is_file():
        return {"ok": False, "reason": "wrapper_missing", "target": None}
    try:
        txt = wrapper_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "reason": f"wrapper_unreadable:{exc}", "target": None}

    raw_target = None
    m_set = re.search(r'^\s*set\s+"KCDLJ_TARGET=([^"\r\n]+)"', txt, flags=re.IGNORECASE | re.MULTILINE)
    if m_set:
        raw_target = m_set.group(1).replace("%%", "%").strip()
    else:
        m_sh = re.search(r'^\s*KCDLJ_TARGET="((?:\\.|[^"\\])*)"', txt, flags=re.MULTILINE)
        if m_sh:
            raw_target = m_sh.group(1).replace('\\"', '"').strip()
        else:
            m_leg = re.search(r'if\s+exist\s+"([^"\r\n]+)"', txt, flags=re.IGNORECASE)
            if m_leg:
                raw_target = m_leg.group(1).replace("%%", "%").strip()

    if not raw_target:
        return {"ok": False, "reason": "wrapper_target_unparsed", "target": None}

    target = Path(raw_target)
    if not allow_temp_target and is_temporary_path(target):
        return {"ok": False, "reason": "temporary_launch_target", "target": str(target)}
    if not target.is_file():
        return {"ok": False, "reason": "launch_target_missing", "target": str(target)}
    return {"ok": True, "reason": "ok", "target": str(target)}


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


def get_steam_launch_options(vdf_path: Path, app_id: str = KCD2_APP_ID, *, strict: bool = False) -> str | None:
    """Read current LaunchOptions for app_id from localconfig.vdf, or None if unset."""
    try:
        txt = vdf_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        if strict:
            raise
        return None
    span = _find_app_block_span(txt, app_id)
    if not span:
        return None
    block = txt[span[0] : span[1] + 1]
    m = re.search(r'"LaunchOptions"\s+"((?:\\.|[^"\\])*)"', block)
    if not m:
        return None
    return _unescape_vdf_value(m.group(1))


def _read_loginusers_map(steam_path: Path) -> dict[str, dict]:
    """Map Steam3 account_id strings to persona_name / most_recent from config/loginusers.vdf."""
    lu = steam_path / "config" / "loginusers.vdf"
    if not lu.is_file():
        return {}
    try:
        txt = lu.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out: dict[str, dict] = {}
    for m in re.finditer(r'"(7656\d{13})"\s*\{', txt):
        sid64 = int(m.group(1))
        acc_id = str(sid64 - _STEAMID64_BASE)
        span = _find_app_block_span(txt[m.start() :], m.group(1))
        persona = ""
        most_recent = False
        if span:
            blk = txt[m.start() + span[0] : m.start() + span[1] + 1]
            mp = re.search(r'"PersonaName"\s+"((?:\\.|[^"\\])*)"', blk)
            if mp:
                persona = _unescape_vdf_value(mp.group(1))
            mr = re.search(r'"MostRecent"\s+"([^"]*)"', blk)
            if mr:
                most_recent = mr.group(1).strip() == "1"
        out[acc_id] = {"persona_name": persona, "most_recent": most_recent}
    return out


def list_steam_profiles(
    steam_path: Path | None = None,
    app_id: str = KCD2_APP_ID,
    data_dir: Path | None = None,
) -> list[dict]:
    """Enumerate Steam user profiles with localconfig.vdf and their KCD2 LaunchOptions status."""
    sp = steam_path or find_steam_path()
    if not sp:
        return []
    users_meta = _read_loginusers_map(sp)
    profiles: list[dict] = []
    for vdf in find_localconfig_vdfs(sp):
        acc_id = vdf.parent.parent.name
        cur = get_steam_launch_options(vdf, app_id)
        has_wrapper = bool(cur and WRAPPER_FILENAME.lower() in cur.lower())
        has_conflict = bool(cur and "%command%" in cur.lower() and not has_wrapper)
        meta = users_meta.get(acc_id, {})
        profiles.append(
            {
                "account_id": acc_id,
                "vdf_path": str(vdf),
                "persona_name": meta.get("persona_name") or acc_id,
                "most_recent": bool(meta.get("most_recent", False)),
                "launch_options": cur,
                "is_configured": has_wrapper,
                "has_conflict": has_conflict,
            }
        )
    return profiles


def is_steam_launch_configured(
    steam_path: Path | None = None,
    data_dir: Path | None = None,
    app_id: str = KCD2_APP_ID,
    *,
    allow_temp_target: bool = False,
) -> bool:
    """Check whether wrapper script exists, points to a valid non-temp target, and VDF references it."""
    wrapper = get_wrapper_path(data_dir)
    v_res = verify_wrapper_script(wrapper, allow_temp_target=allow_temp_target)
    if not v_res.get("ok"):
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
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq steam.exe", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return "steam.exe" in (res.stdout or "").lower()
        except Exception:
            return False
    try:
        for comm_path in Path("/proc").glob("[0-9]*/comm"):
            try:
                if comm_path.read_text(encoding="utf-8", errors="ignore").strip() == "steam":
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def _find_steam_launcher_cmd(steam_path: Path) -> str | None:
    if os.name == "nt":
        exe = steam_path / "steam.exe"
        return str(exe) if exe.is_file() else None
    for cand in (steam_path / "steam.sh", Path("/usr/bin/steam")):
        if cand.is_file():
            return str(cand)
    return shutil.which("steam")


def _shutdown_steam(
    steam_exe: Path,
    *,
    allow_force_kill: bool = False,
    timeout_s: float = 10.0,
) -> bool:
    """Gracefully ask Steam to exit; never force-kills unless allow_force_kill=True."""
    if os.name == "nt":
        if steam_exe.is_file():
            try:
                subprocess.Popen(
                    [str(steam_exe), "-shutdown"],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError:
                pass
    else:
        launcher = str(steam_exe) if steam_exe.is_file() else shutil.which("steam")
        if launcher:
            try:
                subprocess.Popen([launcher, "-shutdown"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
    deadline = time.monotonic() + max(0.01, float(timeout_s))
    while time.monotonic() < deadline:
        if not is_steam_running():
            return True
        time.sleep(min(0.35, max(0.01, float(timeout_s) / 4.0)))
    if not allow_force_kill:
        return not is_steam_running()
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/IM", "steam.exe"],
                capture_output=True,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            subprocess.run(["pkill", "-x", "steam"], capture_output=True, timeout=4)
    except Exception:
        pass
    return not is_steam_running()


def _strip_our_wrapper_prefix(launch_opts: str) -> str:
    cleaned = re.sub(
        r'"[^"]*steam_launch_wrapper\.(?:cmd|sh)"\s*%command%\s*',
        "",
        launch_opts,
        flags=re.IGNORECASE,
    ).strip()
    return cleaned


def configure_steam_launch(
    repo_root: Path,
    steam_path: Path | None = None,
    data_dir: Path | None = None,
    app_id: str = KCD2_APP_ID,
    restart_steam: bool = False,
    *,
    allow_force_kill: bool = False,
    profile_ids: list[str] | None = None,
    allow_all_profiles: bool = False,
    launch_target: Path | None = None,
    allow_temp_target: bool = False,
) -> dict:
    """Write wrapper script and safely inject it into Steam LaunchOptions for selected KCD2 profiles."""
    kind, target_path, target_reason = resolve_launch_target(
        repo_root,
        launch_target=launch_target,
        allow_temp_target=allow_temp_target,
    )
    if kind is None or target_path is None:
        return {
            "ok": False,
            "reason": target_reason,
            "target": str(target_path) if target_path else None,
        }

    sp = steam_path or find_steam_path()
    if not sp:
        return {"ok": False, "reason": "steam_not_found"}
    profiles = list_steam_profiles(sp, app_id=app_id, data_dir=data_dir)
    if not profiles:
        return {"ok": False, "reason": "localconfig_not_found"}

    if profile_ids is not None:
        wanted = {str(p) for p in profile_ids}
        selected = [p for p in profiles if p["account_id"] in wanted]
        if not selected:
            return {"ok": False, "reason": "selected_profiles_not_found", "profiles": profiles}
    elif len(profiles) > 1 and not allow_all_profiles:
        return {
            "ok": False,
            "reason": "multiple_profiles_require_selection",
            "profiles": profiles,
        }
    else:
        selected = profiles

    wrapper_path = get_wrapper_path(data_dir)
    conflicts: list[dict] = []
    eligible: list[dict] = []
    for p in selected:
        cur = p.get("launch_options")
        if cur and "%command%" in cur.lower() and WRAPPER_FILENAME.lower() not in cur.lower():
            conflicts.append(
                {
                    "account_id": p["account_id"],
                    "persona_name": p["persona_name"],
                    "vdf_path": p["vdf_path"],
                    "existing_launch_options": cur,
                    "manual_instruction": (
                        f'Параметры уже содержат сторонний %command%: {cur}\n'
                        f'При необходимости объедините запуск вручную, вызвав "{wrapper_path}" перед вашей командой.'
                    ),
                }
            )
        else:
            eligible.append(p)

    if not eligible:
        return {
            "ok": False,
            "reason": "third_party_command_conflict",
            "conflicts": conflicts,
            "wrapper": str(wrapper_path),
        }

    wrapper = build_wrapper_script(
        repo_root,
        data_dir=data_dir,
        launch_target=target_path,
        allow_temp_target=allow_temp_target,
    )

    steam_was_running = restart_steam and is_steam_running()
    steam_cmd = _find_steam_launcher_cmd(sp)
    steam_exe = Path(steam_cmd) if steam_cmd else (sp / "steam.exe")
    if steam_was_running:
        if not _shutdown_steam(steam_exe, allow_force_kill=allow_force_kill):
            return {
                "ok": False,
                "reason": "steam_shutdown_timed_out",
                "wrapper": str(wrapper),
                "conflicts": conflicts,
            }

    state = _load_state(data_dir)
    state_profiles = state.setdefault("profiles", {})
    updated_files: list[str] = []
    launch_preview = f'"{wrapper}" %command%'

    for p in eligible:
        vdf = Path(p["vdf_path"])
        acc_id = p["account_id"]
        cur = get_steam_launch_options(vdf, app_id)
        if cur and WRAPPER_FILENAME.lower() in cur.lower():
            trailing = _strip_our_wrapper_prefix(cur)
            if acc_id not in state_profiles:
                state_profiles[acc_id] = {
                    "vdf_path": str(vdf),
                    "original_launch_options": trailing if trailing else None,
                    "injected_launch_options": cur,
                }
        else:
            orig = cur if (cur is not None and cur.strip() != "") else None
            trailing = cur.strip() if cur else ""
            state_profiles[acc_id] = {
                "vdf_path": str(vdf),
                "original_launch_options": orig,
                "injected_launch_options": "",
            }

        new_val = f'"{wrapper}" %command%' + (f" {trailing}" if trailing else "")
        state_profiles[acc_id]["injected_launch_options"] = new_val
        state_profiles[acc_id]["wrapper_path"] = str(wrapper)
        state_profiles[acc_id]["target_path"] = str(target_path)
        if _set_launch_options_in_vdf(vdf, new_val, app_id):
            updated_files.append(str(vdf))

    _save_state(data_dir, state)

    if steam_was_running and steam_exe.is_file():
        try:
            subprocess.Popen([str(steam_exe), "-silent"])
        except OSError:
            pass

    return {
        "ok": True,
        "wrapper": str(wrapper),
        "target": str(target_path),
        "launch_options": launch_preview,
        "updated_files": updated_files,
        "conflicts": conflicts,
        "steam_restarted": steam_was_running,
    }


def unconfigure_steam_launch(
    steam_path: Path | None = None,
    data_dir: Path | None = None,
    app_id: str = KCD2_APP_ID,
    restart_steam: bool = False,
    *,
    allow_force_kill: bool = False,
    profile_ids: list[str] | None = None,
) -> dict:
    """Safely remove KCD2 Language Journal wrapper from Steam LaunchOptions, restoring original args."""
    sp = steam_path or find_steam_path()
    if not sp:
        return {"ok": False, "reason": "steam_not_found"}
    vdfs = find_localconfig_vdfs(sp)
    state = _load_state(data_dir)
    state_profiles = state.setdefault("profiles", {})

    steam_was_running = restart_steam and is_steam_running()
    steam_cmd = _find_steam_launcher_cmd(sp)
    steam_exe = Path(steam_cmd) if steam_cmd else (sp / "steam.exe")
    if steam_was_running:
        if not _shutdown_steam(steam_exe, allow_force_kill=allow_force_kill):
            return {"ok": False, "reason": "steam_shutdown_timed_out"}

    wanted = {str(p) for p in profile_ids} if profile_ids is not None else None
    updated: list[str] = []
    failures: list[dict] = []
    seen_profiles: set[str] = set()
    wrapper_prefix = f'"{get_wrapper_path(data_dir)}" %command%'
    if not vdfs:
        return {"ok": False, "reason": "localconfig_not_found"}
    for vdf in vdfs:
        acc_id = vdf.parent.parent.name
        if wanted is not None and acc_id not in wanted:
            continue
        seen_profiles.add(acc_id)
        saved = state_profiles.get(acc_id)
        try:
            cur = get_steam_launch_options(vdf, app_id, strict=True)
            if not cur or not cur.strip().casefold().startswith(wrapper_prefix.casefold()):
                if cur and str(get_wrapper_path(data_dir)).casefold() in cur.casefold():
                    raise ValueError("Journal wrapper in an unrecognized LaunchOptions expression")
                state_profiles.pop(acc_id, None)
                continue

            if isinstance(saved, dict) and cur.strip() == saved.get("injected_launch_options"):
                next_val = saved.get("original_launch_options") or None
            else:
                # Preserve options the user edited after connecting the Journal.
                next_val = cur.strip()[len(wrapper_prefix):].strip() or None

            changed = _set_launch_options_in_vdf(vdf, next_val, app_id)
            if get_steam_launch_options(vdf, app_id, strict=True) != next_val:
                raise ValueError("LaunchOptions read-back did not match")
            if changed:
                updated.append(str(vdf))
            state_profiles.pop(acc_id, None)
        except (OSError, ValueError) as exc:
            failures.append({"vdf_path": str(vdf), "error": str(exc)})

    for account in state_profiles.keys() - seen_profiles:
        if wanted is None or account in wanted:
            failures.append({"account_id": account, "error": "localconfig_not_found"})

    _save_state(data_dir, state)

    if steam_was_running and steam_exe.is_file():
        try:
            subprocess.Popen([str(steam_exe), "-silent"])
        except OSError:
            pass
    return {
        "ok": not failures,
        "reason": "steam_restore_failed" if failures else None,
        "updated_files": updated,
        "failures": failures,
        "steam_restarted": steam_was_running,
    }
