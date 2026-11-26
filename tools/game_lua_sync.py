"""Game Lua/TXT state publishing and Scaleform/ASI component synchronization."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path

from ingest_pipeline import _safe_atomic_write_text
from journal_constants import ROOT
from journal_store import get_voice_pack_status
from profile_db import JournalDatabase, load_capture_settings

_VP_CACHE: dict[str, tuple[float, dict]] = {}


def _cached_voice_pack_status(game_dir: Path, ttl: float = 30.0) -> dict:
    key = str(game_dir)
    now = time.monotonic()
    hit = _VP_CACHE.get(key)
    if hit and (now - hit[0]) < ttl:
        return hit[1]
    vp = get_voice_pack_status(game_dir)
    _VP_CACHE[key] = (now, vp)
    return vp


def _resolve_component_file(name: str, dev_rel: Path) -> Path | None:
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
    for cand in (
        exe_dir / "game_components" / name,
        ROOT / "game_components" / name,
        ROOT / dev_rel,
    ):
        if cand.is_file():
            return cand
    return None


def _ensure_sfw_flush_asi(game_dir: Path | None) -> None:
    """Ensure lj_sfw_flush.asi is deployed next to KCD2_SoundFramework.asi when ASI loader is present."""
    if not game_dir:
        return
    src = _resolve_component_file("lj_sfw_flush.asi", Path("native_sfw_flush") / "lj_sfw_flush.asi")
    if src is None:
        return
    bin_dir = game_dir / "Bin" / "Win64MasterMasterSteamPGO"
    if not (bin_dir / "KCD2_SoundFramework.asi").is_file():
        return
    dst = bin_dir / "lj_sfw_flush.asi"
    try:
        src_bytes = src.read_bytes()
        if not dst.is_file() or dst.read_bytes() != src_bytes:
            import shutil
            shutil.copy2(src, dst)
    except OSError:
        pass


def sync_ui_mode_marker(game_dir: Path | None, ui_mode: str) -> None:
    """Publish LJ_UI_MODE Lua marker so Scaleform Home binding yields cleanly to Desktop Overlay."""
    if not game_dir or not (Path(game_dir) / "Localization").is_dir():
        return
    norm = "classic_scaleform" if str(ui_mode).strip().lower() == "classic_scaleform" else "desktop_overlay"
    body = f'LJ_UI_MODE = "{norm}"\n'
    for rel in ("Data/Scripts/lj_ui_mode.lua", "Mods/lj_uiprobe/Data/Scripts/lj_ui_mode.lua"):
        _write_if_changed(Path(game_dir) / rel, body)


_GAME_SYNC_WRITE_LOCK = threading.Lock()
_GAME_SYNC_HASHES: dict[str, tuple[str, int, int]] = {}


def _write_if_changed(target: Path, content: str) -> bool:
    """Atomically write target when content or on-disk metadata changed; returns False on write failure."""
    target = Path(target)
    key = str(target)
    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()
    with _GAME_SYNC_WRITE_LOCK:
        cached = _GAME_SYNC_HASHES.get(key)
        if cached is not None and cached[0] == digest:
            try:
                st = target.stat()
                if (st.st_mtime_ns, st.st_size) == (cached[1], cached[2]):
                    return True
            except OSError:
                pass
        if not _safe_atomic_write_text(target, content):
            _GAME_SYNC_HASHES.pop(key, None)
            return False
        try:
            st = target.stat()
            _GAME_SYNC_HASHES[key] = (digest, st.st_mtime_ns, st.st_size)
        except OSError:
            _GAME_SYNC_HASHES.pop(key, None)
        return True


class GameSyncScheduler:
    """Coalescing background publisher with bounded exponential backoff retry on failure."""

    def __init__(self, sync_fn, *, initial_backoff: float = 0.1, max_backoff: float = 2.0) -> None:
        self._sync_fn = sync_fn
        self._initial_backoff = initial_backoff
        self._max_backoff = max_backoff
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = threading.Event()
        self._pending = False
        self.failures = 0
        self.consecutive_failures = 0
        self.successes = 0
        self.last_error: str | None = None
        self._thread = threading.Thread(target=self._run, name="kcdlj-game-sync", daemon=True)
        self._thread.start()

    def schedule(self) -> None:
        with self._lock:
            self._pending = True
        self._event.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._event.wait(timeout=0.5)
            self._event.clear()
            while not self._stop.is_set():
                with self._lock:
                    if not self._pending:
                        break
                    self._pending = False
                ok = False
                err_msg: str | None = None
                try:
                    ok = bool(self._sync_fn())
                except Exception as exc:
                    err_msg = str(exc)
                    ok = False
                if ok:
                    self.successes += 1
                    self.consecutive_failures = 0
                    self.last_error = None
                else:
                    self.failures += 1
                    self.consecutive_failures += 1
                    self.last_error = err_msg or "sync_game_lua_state_returned_false"
                    print(
                        f"SUPERVISOR_GAME_SYNC_RETRY attempt={self.consecutive_failures} err={self.last_error}",
                        flush=True,
                    )
                    with self._lock:
                        self._pending = True
                    delay = min(
                        self._max_backoff,
                        self._initial_backoff * (2 ** min(self.consecutive_failures - 1, 5)),
                    )
                    self._stop.wait(delay)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._event.set()
        self._thread.join(timeout=timeout)


def sync_game_lua_state(
    db: JournalDatabase,
    game_dir: Path | None,
    dl_lang: str = "none",
    pct: float = 0.0,
    gib_txt: str = "",
    *,
    ev_list: list[dict] | None = None,
    ctx: dict | None = None,
    groups: list[dict] | None = None,
    profiles: list[dict] | None = None,
) -> bool:
    """Write lj_dl_status.lua and lj_live_events.lua directly from SQLite state for instant Desktop <-> Game sync."""
    if not game_dir or not (game_dir / "Localization").is_dir():
        return False
    try:
        cap_cfg = load_capture_settings(db.db_path.parent)
        if str(cap_cfg.get("ui_mode") or "desktop_overlay").strip().lower() == "desktop_overlay":
            return True
        from journal_store import get_active_game_voice_lang

        def _lua_q(val: object) -> str:
            s = str(val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")
            return f'"{s}"'

        vp = _cached_voice_pack_status(game_dir)
        inst_csv = ",".join(sorted(k for k, v in vp.items() if v.get("installed")))
        active_voice = get_active_game_voice_lang(game_dir)
        c = ctx if ctx is not None else db.get_active_context()
        p_id = str(c.get("profile_id") or "default")
        pt_id = str(c.get("playthrough_id") or "pt_default_1")
        h_gen = int(c.get("history_generation") or 1)
        p_name = str(c.get("profile_name") or "Default").replace("\\", "\\\\").replace('"', '\\"')
        ev_list = ev_list if ev_list is not None else db.get_events(p_id, pt_id)
        p_cnt = len(ev_list)
        amb_on = 1 if load_capture_settings(db.db_path.parent).get("record_ambient") else 0
        seq_to_group: dict[int, dict] = {}
        try:
            grp_list = groups if groups is not None else db.get_conversation_groups(p_id, pt_id)
            for g in grp_list:
                for s in g.get("event_sequences") or []:
                    seq_to_group[int(s)] = g
        except Exception:
            seq_to_group = {}

        status_body = (
            f'LJ_DL_STATUS = {{ lang = "{dl_lang}", pct = {pct:.1f}, '
            f'gib = "{gib_txt}", installed = "{inst_csv}", active = "{active_voice}", '
            f'profile_id = "{p_id}", playthrough_id = "{pt_id}", history_generation = {h_gen}, '
            f'profile_name = "{p_name}", profile_count = {p_cnt}, ambient_on = {amb_on} }}\n'
        )
        ok = True
        for rel in ("Data/Scripts/lj_dl_status.lua", "Mods/lj_uiprobe/Data/Scripts/lj_dl_status.lua"):
            ok = _write_if_changed(game_dir / rel, status_body) and ok

        from urllib.parse import quote as _url_quote
        prof_list = profiles if profiles is not None else db.list_profiles()
        profs_str = "\x1e".join(
            f"{p['profile_id']}\x1f{p['name']}\x1f{p.get('event_count', 0)}\x1f{p.get('vocab_count', 0)}"
            for p in prof_list
        )
        lv_body = (
            f"lang={_url_quote(dl_lang)}&pct={pct:.1f}&gib={_url_quote(gib_txt)}"
            f"&installed={_url_quote(inst_csv)}&active={_url_quote(active_voice)}"
            f"&profile_id={_url_quote(p_id)}&playthrough_id={_url_quote(pt_id)}"
            f"&history_generation={h_gen}&profile_name={_url_quote(str(c.get('profile_name') or 'Default'))}"
            f"&profile_count={p_cnt}&ambient_on={amb_on}&profiles={_url_quote(profs_str)}"
        )
        for rel in (
            "Data/lj_dl_status.txt",
            "Data/Libs/UI/lj_dl_status.txt",
            "Mods/lj_uiprobe/Data/lj_dl_status.txt",
            "Mods/lj_uiprobe/Data/Libs/UI/lj_dl_status.txt",
        ):
            ok = _write_if_changed(game_dir / rel, lv_body) and ok

        convs = [e for e in ev_list if e.get("source_kind") in ("conversation", "quick_interaction", "player_choice")][ -125:]
        recent = ev_list[-250:]
        by_uid: dict[int, dict] = {}
        for ev in convs + recent:
            seq = int(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or 0)
            if seq > 0:
                by_uid[seq] = ev
        rows = []
        for seq in sorted(by_uid):
            ev = by_uid[seq]
            grp = seq_to_group.get(seq) or {}
            tr = ev.get("translations") or {}
            def _t(xml_name: str) -> str:
                vals = tr.get(xml_name) or []
                return vals[0] if isinstance(vals, list) and vals else str(vals or "")
            rows.append(
                "  { "
                f"seq = {seq}, "
                f"time = {_lua_q(ev.get('world_datetime', ''))}, "
                f"game_time = {_lua_q(ev.get('game_time', 'Игра: сессия'))}, "
                f"speaker_ru = {_lua_q(ev.get('speaker_ru', ''))}, "
                f"speaker_en = {_lua_q(ev.get('speaker_en', ''))}, "
                f"speaker_cs = {_lua_q(ev.get('speaker_cs', ''))}, "
                f"speaker_pl = {_lua_q(ev.get('speaker_pl', ''))}, "
                f"role = {_lua_q(ev.get('role', 'npc'))}, "
                f"source_kind = {_lua_q(ev.get('source_kind', 'conversation'))}, "
                f"interaction_type = {_lua_q(ev.get('interaction_type', ''))}, "
                f"conv_gid = {_lua_q(grp.get('conversation_group_id', ''))}, "
                f"conv_title = {_lua_q(grp.get('title', ''))}, "
                f"conv_kind = {_lua_q(grp.get('group_kind', ''))}, "
                f"confidence = {_lua_q(ev.get('grouping_confidence', 'inferred'))}, "
                f"key = {_lua_q(ev.get('text_key', ''))}, "
                f"cs_dur_ms = {int(ev.get('cs_dur_ms') or 0)}, "
                f"en_dur_ms = {int(ev.get('en_dur_ms') or 0)}, "
                f"ru = {_lua_q(_t('Russian'))}, "
                f"cs = {_lua_q(_t('Czech'))}, "
                f"en = {_lua_q(_t('English'))}, "
                f"pl = {_lua_q(_t('Polish'))}, "
                f"fr = {_lua_q(_t('French'))}, "
                f"de = {_lua_q(_t('German'))}, "
                f"ja = {_lua_q(_t('Japanese'))}, "
                f"es = {_lua_q(_t('Spanish'))}"
                " }"
            )
        events_body = "LJ_LIVE_EVENTS = {\n" + ",\n".join(rows) + "\n}\n"
        for rel in ("Data/Scripts/lj_live_events.lua", "Mods/lj_uiprobe/Data/Scripts/lj_live_events.lua"):
            ok = _write_if_changed(game_dir / rel, events_body) and ok

        from xml.sax.saxutils import quoteattr as _xml_qa
        xml_rows = []
        for seq in sorted(by_uid):
            ev = by_uid[seq]
            grp = seq_to_group.get(seq) or {}
            tr = ev.get("translations") or {}
            def _tx(xml_name: str) -> str:
                vals = tr.get(xml_name) or []
                return vals[0] if isinstance(vals, list) and vals else str(vals or "")
            xml_rows.append(
                f"  <ev seq={_xml_qa(str(seq))} "
                f"time={_xml_qa(str(ev.get('world_datetime', '')))} "
                f"game_time={_xml_qa(str(ev.get('game_time', 'Игра: сессия')))} "
                f"spk_ru={_xml_qa(str(ev.get('speaker_ru', '')))} "
                f"spk_en={_xml_qa(str(ev.get('speaker_en', '')))} "
                f"spk_cs={_xml_qa(str(ev.get('speaker_cs', '')))} "
                f"spk_pl={_xml_qa(str(ev.get('speaker_pl', '')))} "
                f"role={_xml_qa(str(ev.get('role', 'npc')))} "
                f"src={_xml_qa(str(ev.get('source_kind', 'conversation')))} "
                f"itype={_xml_qa(str(ev.get('interaction_type', '')))} "
                f"conv_gid={_xml_qa(str(grp.get('conversation_group_id', '')))} "
                f"conv_title={_xml_qa(str(grp.get('title', '')))} "
                f"conv_kind={_xml_qa(str(grp.get('group_kind', '')))} "
                f"conf={_xml_qa(str(ev.get('grouping_confidence', 'inferred')))} "
                f"key={_xml_qa(str(ev.get('text_key', '')))} "
                f"cs_dur={_xml_qa(str(int(ev.get('cs_dur_ms') or 0)))} "
                f"en_dur={_xml_qa(str(int(ev.get('en_dur_ms') or 0)))} "
                f"ru={_xml_qa(_tx('Russian'))} "
                f"cs={_xml_qa(_tx('Czech'))} "
                f"en={_xml_qa(_tx('English'))} "
                f"pl={_xml_qa(_tx('Polish'))} "
                f"fr={_xml_qa(_tx('French'))} "
                f"de={_xml_qa(_tx('German'))} "
                f"ja={_xml_qa(_tx('Japanese'))} "
                f"es={_xml_qa(_tx('Spanish'))} />"
            )
        xml_body = (
            f'<?xml version="1.0" encoding="utf-8"?>\n'
            f'<events profile_id={_xml_qa(p_id)} playthrough_id={_xml_qa(pt_id)} history_generation={_xml_qa(str(h_gen))}>\n'
            + "\n".join(xml_rows)
            + "\n</events>\n"
        )
        for rel in (
            "Data/lj_live_events.xml",
            "Data/Libs/UI/lj_live_events.xml",
            "Mods/lj_uiprobe/Data/lj_live_events.xml",
            "Mods/lj_uiprobe/Data/Libs/UI/lj_live_events.xml",
        ):
            ok = _write_if_changed(game_dir / rel, xml_body) and ok
        return ok
    except OSError:
        return False
