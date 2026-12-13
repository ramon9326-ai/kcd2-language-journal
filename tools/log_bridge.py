#!/usr/bin/env python3
"""Temporary log-to-worker experiment. Only two fixed diagnostic actions.

Starts at EOF; no historical replay. Stops on game-log rotation/truncation.
Log markers are not authenticated and are unsuitable for production IPC.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / 'tools' / 'audio_worker.py'
_ENV_GAME = os.environ.get('KCD2_GAME_DIR', '').strip()


def _resolve_default_kcd_log() -> Path:
    if os.environ.get('KCDLJ_STRICT_TEST_ISOLATION') == '1':
        from profile_db import locate_kcd2_game_dir
        return locate_kcd2_game_dir() / 'kcd.log'
    if _ENV_GAME:
        return Path(_ENV_GAME) / 'kcd.log'
    try:
        tools_dir = ROOT / 'tools'
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from profile_db import locate_kcd2_game_dir
        gd = locate_kcd2_game_dir()
        if gd is not None:
            return gd / 'kcd.log'
    except Exception:
        pass
    from journal_constants import GAME_DEFAULT
    return GAME_DEFAULT / 'kcd.log'


LOG = _resolve_default_kcd_log()
MARKERS = {'[LJBRIDGE_TEST] PLAY_CZECH': 'czech', '[LJBRIDGE_TEST] PLAY_ENGLISH': 'english'}
PLAY_SEQ_RE = re.compile(r'\[LJBRIDGE_PLAY\]\s+seq=(\d+)\s+lang=(czech|english|french|german|japanese|spanish)(?:\s+uid=([^\s]+))?\s*$')
PLAY_MULTI_RE = re.compile(r'\[LJBRIDGE_PLAY_MULTI\]\s+seqs=([0-9,]+)\s+lang=(czech|english|french|german|japanese|spanish)\s*$')
PRELOAD_RE = re.compile(r'\[LJBRIDGE_PRELOAD\]\s+seq=(\d+)(?:\s+uid=([^\s]+))?\s*$')
INSTALL_VOICE_RE = re.compile(r'\[LJBRIDGE_INSTALL_VOICE\]\s+lang=(fr|de|ja|es)\s*$')
REMOVE_VOICE_RE = re.compile(r'\[LJBRIDGE_REMOVE_VOICE\]\s+lang=(cs|en|fr|de|ja|es)\s*$')
SEEK_RE = re.compile(r'\[LJBRIDGE_SEEK\]\s+ratio=([0-9]*\.?[0-9]+)\s*$')
SPEED_RE = re.compile(r'\[LJBRIDGE_SPEED\]\s+rate=([0-9]*\.?[0-9]+)\s*$')
SAVE_WORD_RE = re.compile(r'\[LJBRIDGE_SAVE_WORD\]\s+seq=(\d+)\s+status=(\w+)\s+a=([0-9]*\.?[0-9]+)\s+b=([0-9]*\.?[0-9]+)\s*$')
COPY_RE = re.compile(r'\[LJBRIDGE_COPY\]\s+payload=([^\r\n]+)\s*$')
EXPORT_MARKER = '[LJBRIDGE_EXPORT_VOCAB]'
OPEN_EXPORT_DIR_MARKER = '[LJBRIDGE_OPEN_EXPORT_DIR]'
RESCAN_PACKS_MARKER = '[LJBRIDGE_RESCAN_PACKS]'
CLEAR_DL_CACHE_MARKER = '[LJBRIDGE_CLEAR_DL_CACHE]'
INSTALL_DESKTOP_MARKER = '[LJBRIDGE_INSTALL_DESKTOP]'
CYCLE_PROFILE_MARKER = '[LJBRIDGE_CYCLE_PROFILE]'
SELECT_PROFILE_PREFIX = '[LJBRIDGE_SELECT_PROFILE] id='
NEW_PROFILE_MARKER = '[LJBRIDGE_NEW_PROFILE]'
DELETE_PROFILE_PREFIX = '[LJBRIDGE_DELETE_PROFILE] id='
CLEAR_DIALOGS_PREFIX = '[LJBRIDGE_CLEAR_DIALOGS] id='
TOGGLE_AMBIENT_MARKER = '[LJBRIDGE_TOGGLE_AMBIENT]'
STOP_MARKER = '[LJBRIDGE_STOP]'
PAUSE_MARKER = '[LJBRIDGE_PAUSE]'
REPEAT_MARKER = '[LJBRIDGE_REPEAT]'


def validate_recording(recording, language):
    archive = Path(recording.get('archive', '')).name
    if recording.get('language') != language:
        raise RuntimeError(f'Expected {language}, worker loaded {recording.get("language")}')
    if language not in archive.casefold():
        raise RuntimeError(f'Expected {language} archive, worker selected {archive!r}')
    return archive


def command(worker, data):
    worker.stdin.write(json.dumps(data) + '\n')
    worker.stdin.flush()
    line = worker.stdout.readline()
    if not line:
        raise RuntimeError('Audio worker exited unexpectedly')
    reply = json.loads(line)
    if not reply.get('ok'):
        raise RuntimeError(f'Audio worker rejected command: {reply.get("error")}')
    return reply


def _auto_paste_steam_console() -> bool:
    """Bring Steam window to foreground, focus its bottom Console input bar, and send Ctrl+V + Enter."""
    if os.name != 'nt':
        return False
    try:
        import ctypes
        from ctypes import wintypes
        import time

        user32 = ctypes.WinDLL('user32', use_last_error=True)
        found_hwnd = None

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lparam):
            nonlocal found_hwnd
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value.strip() == 'Steam':
                found_hwnd = hwnd
                return False
            return True

        time.sleep(1.1)
        user32.EnumWindows(_enum_cb, 0)
        if not found_hwnd:
            return False

        user32.ShowWindow(found_hwnd, 9)  # SW_RESTORE
        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(found_hwnd)
            user32.SetForegroundWindow(found_hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        time.sleep(0.25)

        if user32.GetForegroundWindow() != found_hwnd:
            return False

        rect = wintypes.RECT()
        if not user32.GetWindowRect(found_hwnd, ctypes.byref(rect)):
            return False

        click_x = rect.left + 260
        click_y = rect.bottom - 34
        user32.SetCursorPos(click_x, click_y)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
        time.sleep(0.1)

        VK_CONTROL, VK_V, VK_RETURN = 0x11, 0x56, 0x0D
        KEYEVENTF_KEYUP = 0x0002
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        user32.keybd_event(VK_V, 0, 0, 0)
        user32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.08)
        user32.keybd_event(VK_RETURN, 0, 0, 0)
        user32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


def _resolve_db(records_path=None):
    sys.path.insert(0, str(ROOT / 'tools'))
    from profile_db import JournalDatabase, get_default_data_dir
    if records_path is not None:
        rec_parent = Path(records_path).parent
        if rec_parent.name != 'storage' or (rec_parent / 'journal.db').is_file():
            return JournalDatabase(rec_parent / 'journal.db')
    return JournalDatabase(get_default_data_dir() / 'journal.db')


def _resolve_record_identity(records_path, seq, explicit_uid=None):
    """Resolve event_uid, context_key, and expected text_key from an active records JSONL."""
    if records_path is None:
        return explicit_uid, None, None
    rec_p = Path(records_path)
    if not rec_p.is_file():
        return explicit_uid, None, None
    try:
        rows = [json.loads(ln) for ln in rec_p.read_text(encoding='utf-8', errors='replace').splitlines() if ln.strip()]
    except OSError:
        return explicit_uid, None, None
    matched = None
    if explicit_uid:
        for r in rows:
            if r.get('event_uid') == explicit_uid:
                matched = r
                break
    else:
        for r in rows:
            r_seq = r.get('sequence_in_profile', r.get('sequence_in_log'))
            if r_seq == seq or r.get('sequence_in_log') == seq:
                matched = r
                break
    if not matched:
        return explicit_uid, None, None
    uid = matched.get('event_uid') or explicit_uid
    pid = matched.get('profile_id', '')
    ptid = matched.get('playthrough_id', '')
    ctx_key = f'{pid}:{ptid}' if (pid or ptid) else None
    return uid, ctx_key, matched.get('text_key')


def dispatch_bridge_line(text, worker, request_id, records_path=None):
    """Handle one complete line from kcd.log and return updated request_id."""
    seq_to_play = None
    lang_to_play = None
    uid_to_play = None
    m_seq = PLAY_SEQ_RE.search(text)
    m_multi = PLAY_MULTI_RE.search(text)
    m_preload = PRELOAD_RE.search(text)
    m_install = INSTALL_VOICE_RE.search(text)
    m_remove = REMOVE_VOICE_RE.search(text)
    m_seek = SEEK_RE.search(text)
    m_speed = SPEED_RE.search(text)
    m_save = SAVE_WORD_RE.search(text)
    m_copy = COPY_RE.search(text)

    if m_install:
        vcode = m_install.group(1)
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from journal_store import VOICE_DEPOT_IDS, copy_text_to_windows_clipboard
            depot_id = VOICE_DEPOT_IDS[vcode]
            depot_cmd = f'download_depot 1771300 {depot_id}'
            copied = copy_text_to_windows_clipboard(depot_cmd)
            launched = False
            pasted = False
            if os.name == 'nt' and os.environ.get('LJ_NO_EXPLORER') != '1':
                os.startfile('steam://open/console')
                launched = True
                pasted = _auto_paste_steam_console()
            print(f'BRIDGE_INSTALL_VOICE lang={vcode} depot={depot_id} cmd="{depot_cmd}" clipboard={copied} launched={launched} pasted={pasted}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_INSTALL_VOICE_ERROR lang={vcode} error={exc}', flush=True)
        return request_id

    if m_remove:
        vcode = m_remove.group(1)
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from journal_store import remove_voice_pack
            res = remove_voice_pack(vcode)
            print(f'BRIDGE_REMOVE_VOICE lang={vcode} ok={res.get("ok")} reason={res.get("reason")}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_REMOVE_VOICE_ERROR lang={vcode} error={exc}', flush=True)
        return request_id

    if text.endswith(RESCAN_PACKS_MARKER):
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from journal_store import get_voice_pack_status, import_steam_content_depots
            moved = import_steam_content_depots()
            st = get_voice_pack_status()
            installed = [k for k, v in st.items() if v.get('installed')]
            print(f'BRIDGE_RESCAN_PACKS moved={moved} installed={installed}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_RESCAN_PACKS_ERROR error={exc}', flush=True)
        return request_id

    if text.endswith(CLEAR_DL_CACHE_MARKER):
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from journal_store import clear_app_audio_cache
            res = clear_app_audio_cache()
            print(f'BRIDGE_CLEAR_DL_CACHE removed_files={res.get("removed_files")} freed_bytes={res.get("freed_bytes")}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_CLEAR_DL_CACHE_ERROR error={exc}', flush=True)
        return request_id

    if text.endswith(INSTALL_DESKTOP_MARKER):
        try:
            ps1 = ROOT / 'desktop' / 'installer' / 'install_desktop.ps1'
            launched = False
            if os.name == 'nt' and os.environ.get('LJ_NO_EXPLORER') != '1' and ps1.is_file():
                subprocess.run(
                    ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ps1), '-NoPrompt'],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                launched = True
            print(f'BRIDGE_INSTALL_DESKTOP ok=True launched={launched}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_INSTALL_DESKTOP_ERROR error={exc}', flush=True)
        return request_id

    if SELECT_PROFILE_PREFIX in text:
        try:
            pid = text.split(SELECT_PROFILE_PREFIX, 1)[1].strip().split()[0]
            sys.path.insert(0, str(ROOT / 'tools'))
            from profile_db import JournalDatabase, get_default_data_dir
            db_p = (records_path.parent / 'journal.db') if records_path is not None and records_path.parent.name != 'storage' else (get_default_data_dir() / 'journal.db')
            db = JournalDatabase(db_p)
            db.select_profile(pid)
            ctx = db.get_active_context()
            print(f"BRIDGE_SELECT_PROFILE profile={ctx['profile_id']} name={ctx.get('profile_name', '')}", flush=True)
        except Exception as exc:
            print(f'BRIDGE_SELECT_PROFILE_ERROR error={exc}', flush=True)
        return request_id

    if text.endswith(CYCLE_PROFILE_MARKER):
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from profile_db import JournalDatabase, get_default_data_dir
            db_p = (records_path.parent / 'journal.db') if records_path is not None and records_path.parent.name != 'storage' else (get_default_data_dir() / 'journal.db')
            db = JournalDatabase(db_p)
            profs = db.list_profiles()
            cur = db.get_active_context()['profile_id']
            if profs:
                ids = [p['profile_id'] for p in profs]
                nxt = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else ids[0]
                db.select_profile(nxt)
                ctx = db.get_active_context()
                print(f"BRIDGE_CYCLE_PROFILE profile={ctx['profile_id']} name={ctx.get('profile_name', '')}", flush=True)
        except Exception as exc:
            print(f'BRIDGE_CYCLE_PROFILE_ERROR error={exc}', flush=True)
        return request_id

    if text.endswith(NEW_PROFILE_MARKER):
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from profile_db import JournalDatabase, get_default_data_dir
            db_p = (records_path.parent / 'journal.db') if records_path is not None and records_path.parent.name != 'storage' else (get_default_data_dir() / 'journal.db')
            db = JournalDatabase(db_p)
            profs = db.list_profiles(include_archived=True)
            created = db.create_profile(f'Прохождение {len(profs) + 1}', select=True)
            print(f"BRIDGE_NEW_PROFILE profile={created['profile_id']} name={created['name']}", flush=True)
        except Exception as exc:
            print(f'BRIDGE_NEW_PROFILE_ERROR error={exc}', flush=True)
        return request_id

    if DELETE_PROFILE_PREFIX in text:
        try:
            pid = text.split(DELETE_PROFILE_PREFIX, 1)[1].strip().split()[0]
            sys.path.insert(0, str(ROOT / 'tools'))
            from profile_db import JournalDatabase, get_default_data_dir
            db_p = (records_path.parent / 'journal.db') if records_path is not None and records_path.parent.name != 'storage' else (get_default_data_dir() / 'journal.db')
            db = JournalDatabase(db_p)
            res = db.delete_profile(pid, confirm=True)
            print(f"BRIDGE_DELETE_PROFILE profile={pid} ok={res.get('ok')} reason={res.get('reason', '')}", flush=True)
        except Exception as exc:
            print(f'BRIDGE_DELETE_PROFILE_ERROR error={exc}', flush=True)
        return request_id

    if CLEAR_DIALOGS_PREFIX in text:
        try:
            pid = text.split(CLEAR_DIALOGS_PREFIX, 1)[1].strip().split()[0]
            sys.path.insert(0, str(ROOT / 'tools'))
            from profile_db import JournalDatabase, get_default_data_dir
            db_p = (records_path.parent / 'journal.db') if records_path is not None and records_path.parent.name != 'storage' else (get_default_data_dir() / 'journal.db')
            db = JournalDatabase(db_p)
            res = db.clear_profile_dialogs(pid, confirm=True)
            print(f"BRIDGE_CLEAR_DIALOGS profile={pid} ok={res.get('ok')} cleared={res.get('cleared_events', 0)}", flush=True)
        except Exception as exc:
            print(f'BRIDGE_CLEAR_DIALOGS_ERROR error={exc}', flush=True)
        return request_id

    if text.endswith(TOGGLE_AMBIENT_MARKER):
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from profile_db import get_default_data_dir, load_capture_settings, save_capture_settings
            d_dir = records_path.parent if records_path is not None and records_path.parent.name != 'storage' else get_default_data_dir()
            cfg = load_capture_settings(d_dir)
            cfg['record_ambient'] = not cfg.get('record_ambient', False)
            saved = save_capture_settings(cfg, d_dir)
            print(f"BRIDGE_TOGGLE_AMBIENT record_ambient={saved['record_ambient']}", flush=True)
        except Exception as exc:
            print(f'BRIDGE_TOGGLE_AMBIENT_ERROR error={exc}', flush=True)
        return request_id

    if m_preload:
        seq_pre = int(m_preload.group(1))
        uid_pre_explicit = m_preload.group(2)
        uid_pre, ctx_pre, _ = _resolve_record_identity(records_path, seq_pre, uid_pre_explicit)
        for lang_pre in ('czech', 'english'):
            try:
                cmd_obj = {'command': 'preload', 'sequence': seq_pre, 'language': lang_pre}
                if records_path is not None:
                    cmd_obj['records'] = str(records_path)
                if uid_pre:
                    cmd_obj['event_uid'] = uid_pre
                if ctx_pre:
                    cmd_obj['context_key'] = ctx_pre
                resp = command(worker, cmd_obj)
                print(f'BRIDGE_PRELOAD seq={seq_pre} language={lang_pre} cached={resp.get("cached", False)}', flush=True)
            except (OSError, RuntimeError, ValueError) as exc:
                print(f'BRIDGE_PRELOAD_ERROR seq={seq_pre} language={lang_pre} error={exc}', flush=True)
        return request_id

    if m_speed:
        rate = float(m_speed.group(1))
        try:
            resp = command(worker, {'command': 'set_speed', 'speed': rate})
            print(f'BRIDGE_SPEED rate={rate:.2f}x state={resp.get("state")}', flush=True)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f'BRIDGE_SPEED_ERROR rate={rate:.2f}x error={exc}', flush=True)
        return request_id

    if m_copy:
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from journal_store import copy_text_to_windows_clipboard
            parts = m_copy.group(1).strip().split(':')
            seq_num = int(parts[0]) if parts and parts[0].isdigit() else 1
            p_lang = parts[1] if len(parts) > 1 else 'ru'
            l1_lang = parts[2] if len(parts) > 2 else 'cs'
            l2_lang = parts[3] if len(parts) > 3 else 'en'
            db = _resolve_db(records_path)
            uid_c, _, _ = _resolve_record_identity(records_path, seq_num)
            card_text = db.format_clipboard_card(seq_num, p_lang, l1_lang, l2_lang, event_uid=uid_c)
            ok_clip = copy_text_to_windows_clipboard(card_text)
            print(f'BRIDGE_CLIPBOARD_COPY seq={seq_num} chars={len(card_text)} ok={ok_clip}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_CLIPBOARD_ERROR error={exc}', flush=True)
        return request_id

    if m_save:
        try:
            db = _resolve_db(records_path)
            seq_num = int(m_save.group(1))
            st_str = m_save.group(2)
            a_s = float(m_save.group(3))
            b_s = float(m_save.group(4))
            uid_s, _, _ = _resolve_record_identity(records_path, seq_num)
            if st_str == 'remove':
                removed_cnt = db.remove_vocabulary_by_event(seq_num, event_uid=uid_s or '')
                print(f'BRIDGE_VOCAB_REMOVE seq={seq_num} removed={removed_cnt}', flush=True)
            else:
                res = db.upsert_vocabulary_from_game(
                    seq_num, status=st_str, ab_start_s=a_s, ab_end_s=b_s, event_uid=uid_s or ''
                )
                print(f'BRIDGE_VOCAB_SAVE seq={seq_num} uid={res.get("event_uid", "")} status={st_str} ab={a_s}..{b_s}s', flush=True)
        except Exception as exc:
            print(f'BRIDGE_VOCAB_ERROR error={exc}', flush=True)
        return request_id

    if text.endswith(EXPORT_MARKER):
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from journal_store import EXPORT_DIR
            db = _resolve_db(records_path)
            out_dir = (Path(records_path).parent / 'exports') if (records_path is not None and Path(records_path).parent.name != 'storage') else EXPORT_DIR
            paths = db.export_vocabulary(out_dir=out_dir)
            print(f'BRIDGE_VOCAB_EXPORT json={paths["json"]} txt={paths["txt"]}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_EXPORT_ERROR error={exc}', flush=True)
        return request_id

    if text.endswith(OPEN_EXPORT_DIR_MARKER):
        try:
            sys.path.insert(0, str(ROOT / 'tools'))
            from journal_store import EXPORT_DIR
            out_dir = (Path(records_path).parent / 'exports') if (records_path is not None and Path(records_path).parent.name != 'storage') else EXPORT_DIR
            out_dir.mkdir(parents=True, exist_ok=True)
            if not (out_dir / 'vocabulary_export.txt').exists():
                _resolve_db(records_path).export_vocabulary(out_dir=out_dir)
            opened = False
            if os.name == 'nt' and os.environ.get('LJ_NO_EXPLORER') != '1':
                os.startfile(str(out_dir))
                opened = True
            print(f'BRIDGE_OPEN_EXPORT_DIR path={out_dir} opened={opened}', flush=True)
        except Exception as exc:
            print(f'BRIDGE_OPEN_EXPORT_DIR_ERROR error={exc}', flush=True)
        return request_id

    if m_multi:
        seqs = [int(x) for x in m_multi.group(1).split(',') if x]
        lang_to_play = m_multi.group(2)
        request_id += 1
        started = time.perf_counter()
        try:
            cmd_obj = {'command': 'load_playlist', 'sequences': seqs, 'language': lang_to_play}
            if records_path is not None:
                cmd_obj['records'] = str(records_path)
            loaded = command(worker, cmd_obj)
            response = command(worker, {'command': 'play'})
            elapsed_ms = (time.perf_counter() - started) * 1000
            print(f'BRIDGE_PLAY_MULTI id={request_id} seqs={seqs} requested={lang_to_play} '
                  f'dur={loaded.get("duration_seconds", 0):.2f}s state={response["state"]} '
                  f'load_play_ms={elapsed_ms:.1f}', flush=True)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f'BRIDGE_PLAY_MULTI_ERROR id={request_id} error={exc}', flush=True)
        return request_id

    if m_seq:
        seq_to_play = int(m_seq.group(1))
        lang_to_play = m_seq.group(2)
        uid_to_play = m_seq.group(3)
    elif m_seek:
        ratio = float(m_seek.group(1))
        try:
            resp = command(worker, {'command': 'seek_ratio', 'ratio': ratio})
            print(f'BRIDGE_SEEK ratio={ratio:.3f} state={resp.get("state")} pos={resp.get("position_seconds", 0):.2f}s', flush=True)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f'BRIDGE_SEEK_ERROR ratio={ratio:.3f} error={exc}', flush=True)
        return request_id
    elif text.endswith(PAUSE_MARKER):
        try:
            st = command(worker, {'command': 'status'})
            if st.get('state') == 'playing':
                resp = command(worker, {'command': 'pause'})
            elif st.get('state') == 'paused':
                resp = command(worker, {'command': 'resume'})
            else:
                resp = command(worker, {'command': 'play'})
            print(f'BRIDGE_PAUSE state={resp.get("state")}', flush=True)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f'BRIDGE_PAUSE_ERROR error={exc}', flush=True)
        return request_id
    elif text.endswith(REPEAT_MARKER):
        try:
            resp = command(worker, {'command': 'seek_ratio', 'ratio': 0.0})
            if resp.get('state') != 'playing':
                resp = command(worker, {'command': 'play'})
            print(f'BRIDGE_REPEAT state={resp.get("state")}', flush=True)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f'BRIDGE_REPEAT_ERROR error={exc}', flush=True)
        return request_id
    elif text.endswith(STOP_MARKER):
        try:
            resp = command(worker, {'command': 'stop'})
            print(f'BRIDGE_STOP state={resp.get("state")}', flush=True)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f'BRIDGE_STOP_ERROR error={exc}', flush=True)
        return request_id
    else:
        for marker, language in MARKERS.items():
            if text.endswith(marker):
                seq_to_play = 1
                lang_to_play = language
                break

    if seq_to_play is not None and lang_to_play is not None:
        request_id += 1
        started = time.perf_counter()
        try:
            resolved_uid, ctx_key, expected_text_key = _resolve_record_identity(
                records_path, seq_to_play, uid_to_play
            )
            cmd_obj = {'command': 'load', 'sequence': seq_to_play, 'language': lang_to_play}
            if records_path is not None:
                cmd_obj['records'] = str(records_path)
            if resolved_uid:
                cmd_obj['event_uid'] = resolved_uid
            if ctx_key:
                cmd_obj['context_key'] = ctx_key
            loaded = command(worker, cmd_obj)
            recording = loaded.get('recording') or {}
            loaded_key = recording.get('text_key')
            if expected_text_key and loaded_key not in (None, '', 'synthetic_test_line') and loaded_key != expected_text_key:
                raise RuntimeError(
                    f'Event identity mismatch: expected key={expected_text_key!r}, '
                    f'loaded key={loaded_key!r}'
                )
            if resolved_uid and recording.get('event_uid') and recording.get('event_uid') != resolved_uid:
                raise RuntimeError(
                    f'Event UID mismatch: expected uid={resolved_uid!r}, '
                    f'loaded uid={recording.get("event_uid")!r}'
                )
            if lang_to_play in ('czech', 'english'):
                archive = validate_recording(recording, lang_to_play)
            else:
                archive = Path(recording.get('archive', '')).name
            response = command(worker, {'command': 'play'})
            elapsed_ms = (time.perf_counter() - started) * 1000
            uid_suffix = f' uid={resolved_uid}' if resolved_uid else ''
            print(f'BRIDGE_PLAY id={request_id} seq={seq_to_play} requested={lang_to_play} '
                  f'loaded={recording["language"]} archive={archive} '
                  f'key={recording.get("text_key")} state={response["state"]} '
                  f'load_play_ms={elapsed_ms:.1f}{uid_suffix}', flush=True)
        except (OSError, RuntimeError, ValueError) as play_exc:
            print(f'BRIDGE_PLAY_ERROR id={request_id} seq={seq_to_play} '
                  f'requested={lang_to_play} error={play_exc}', flush=True)
    return request_id


def run(logpath, worker_path=WORKER, poll=0.1):
    with logpath.open('rb') as log:
        initial = logpath.stat()
        log.seek(0, 2)
        # Discard a possibly incomplete pre-existing line.
        position = log.tell()
        if position:
            log.seek(position - 1)
            pending = b'' if log.read(1) == b'\n' else b'\x00'
        else:
            pending = b''
        worker = subprocess.Popen([sys.executable, '-X', 'utf8', str(worker_path)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf8')
        try:
            preload_ms = {}
            for language in ('czech', 'english'):
                started = time.perf_counter()
                loaded = command(worker, {'command': 'load', 'sequence': 1, 'language': language})
                recording = loaded.get('recording') or {}
                archive = validate_recording(recording, language)
                preload_ms[language] = (time.perf_counter() - started) * 1000
                print(f'BRIDGE_PRELOAD language={language} archive={archive} '
                      f'key={recording.get("text_key")} load_ms={preload_ms[language]:.1f}', flush=True)
            print('BRIDGE_READY (preloaded czech and english; only new test markers; Ctrl+C to stop)', flush=True)
            request_id = 0
            while True:
                stat = logpath.stat()
                if stat.st_ino != initial.st_ino or stat.st_size < log.tell():
                    raise RuntimeError('Game log rotated or was truncated; restart bridge explicitly')
                chunk = log.read(65536)
                if not chunk:
                    time.sleep(poll)
                    continue
                pending += chunk
                if len(pending) > 1024 * 1024:
                    raise RuntimeError('Oversized incomplete log line')
                lines = pending.split(b'\n')
                pending = lines.pop()
                for line in lines:
                    # A line begun before startup is never accepted.
                    if line.startswith(b'\x00'):
                        continue
                    text = line.decode('utf8', errors='replace').rstrip('\r')
                    request_id = dispatch_bridge_line(text, worker, request_id)
        finally:
            if worker.poll() is None:
                try:
                    command(worker, {'command': 'quit'})
                    worker.wait(timeout=5)
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                    worker.terminate()
                    worker.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', type=Path, default=LOG)
    args = parser.parse_args()
    try:
        run(args.log)
    except KeyboardInterrupt:
        print('\nBRIDGE_STOPPED', flush=True)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f'BRIDGE_FAILED: {exc}', file=sys.stderr)
        sys.exit(1)
