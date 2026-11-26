#!/usr/bin/env python3
"""Unified SQLite storage, profile/playthrough/session isolation, migration, and .kcdlj portability."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path

from app_settings import (
    get_default_data_dir,
    load_capture_settings,
    locate_kcd2_game_dir,
    save_capture_settings,
)
from db_backup import backup_user_database
from db_vocab import VocabularyMixin
from journal_store import GAME_DEFAULT, VOICE_LANG_FOLDERS, get_voice_pack_status
from kcdlj_archive import KCDLJ_FORMAT, KcdljArchiveMixin, _normalize_rel_voice_path, _sha256_bytes

SCHEMA_VERSION = 1


class JournalDatabase(VocabularyMixin, KcdljArchiveMixin):
    """Transactional SQLite store for profiles, playthroughs, sessions, events, vocabulary, and .kcdlj."""

    def __init__(self, db_path: Path, backup_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir = Path(backup_dir) if backup_dir is not None else (self.db_path.parent / "backups")
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                pass
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS profiles (
                    profile_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    archived INTEGER NOT NULL DEFAULT 0,
                    shared_vocab INTEGER NOT NULL DEFAULT 0,
                    ui_lang TEXT NOT NULL DEFAULT 'ru',
                    primary_lang TEXT NOT NULL DEFAULT 'ru',
                    lane1_lang TEXT NOT NULL DEFAULT 'cs',
                    lane2_lang TEXT NOT NULL DEFAULT 'en'
                );
                CREATE TABLE IF NOT EXISTS playthroughs (
                    playthrough_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
                    playthrough_id TEXT NOT NULL REFERENCES playthroughs(playthrough_id) ON DELETE CASCADE,
                    started_at TEXT NOT NULL,
                    ended_at TEXT
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_uid TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
                    playthrough_id TEXT NOT NULL REFERENCES playthroughs(playthrough_id) ON DELETE CASCADE,
                    session_id TEXT NOT NULL,
                    sequence_in_profile INTEGER NOT NULL,
                    world_datetime TEXT NOT NULL,
                    game_time TEXT NOT NULL,
                    voice_path TEXT NOT NULL DEFAULT '',
                    text_key TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'npc',
                    source_kind TEXT NOT NULL DEFAULT 'conversation',
                    grouping_confidence TEXT NOT NULL DEFAULT 'inferred',
                    scene_group TEXT NOT NULL DEFAULT 'world',
                    speaker_ru TEXT NOT NULL DEFAULT '',
                    speaker_en TEXT NOT NULL DEFAULT '',
                    speaker_cs TEXT NOT NULL DEFAULT '',
                    speaker_pl TEXT NOT NULL DEFAULT '',
                    speaker_address_ephemeral TEXT NOT NULL DEFAULT '',
                    translations_json TEXT NOT NULL DEFAULT '{}',
                    raw_line TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_events_profile_seq
                    ON events(profile_id, playthrough_id, sequence_in_profile);
                CREATE TABLE IF NOT EXISTS vocabulary (
                    card_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    event_uid TEXT NOT NULL DEFAULT '',
                    sequence_in_profile INTEGER NOT NULL DEFAULT 0,
                    text_key TEXT NOT NULL DEFAULT '',
                    selected_text TEXT NOT NULL DEFAULT '',
                    source_lang TEXT NOT NULL DEFAULT 'cs',
                    user_translation TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'learning',
                    ab_start_s REAL NOT NULL DEFAULT 0.0,
                    ab_end_s REAL NOT NULL DEFAULT 0.0,
                    translations_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS app_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    active_profile_id TEXT NOT NULL,
                    active_playthrough_id TEXT NOT NULL,
                    active_session_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS group_overrides (
                    override_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
                    playthrough_id TEXT NOT NULL DEFAULT '',
                    override_type TEXT NOT NULL,
                    target_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_group_overrides_profile
                    ON group_overrides(profile_id, playthrough_id);
                CREATE TABLE IF NOT EXISTS quarantine_events (
                    quarantine_id TEXT PRIMARY KEY,
                    intended_profile_id TEXT NOT NULL,
                    intended_playthrough_id TEXT NOT NULL,
                    event_uid TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    event_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)").fetchall()}
            for col_name, col_def in (
                ("interaction_type", "TEXT NOT NULL DEFAULT ''"),
                ("speaker_id", "TEXT NOT NULL DEFAULT ''"),
                ("speaker_confidence", "TEXT NOT NULL DEFAULT ''"),
                ("speaker_origin", "TEXT NOT NULL DEFAULT ''"),
                ("dialogue_session_id", "TEXT NOT NULL DEFAULT ''"),
                ("choice_node_id", "TEXT NOT NULL DEFAULT ''"),
                ("linked_event_uid", "TEXT NOT NULL DEFAULT ''"),
                ("choice_options_json", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE events ADD COLUMN {col_name} {col_def}")
            vocab_cols = {r["name"] for r in conn.execute("PRAGMA table_info(vocabulary)").fetchall()}
            if "voice_path" not in vocab_cols:
                conn.execute("ALTER TABLE vocabulary ADD COLUMN voice_path TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """UPDATE vocabulary
                   SET voice_path = COALESCE(
                       (SELECT e.voice_path FROM events e WHERE e.event_uid = vocabulary.event_uid LIMIT 1),
                       ''
                   )
                   WHERE voice_path = '' AND event_uid != ''"""
            )
            conn.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('history_generation', '1')"
            )
            row = conn.execute("SELECT COUNT(*) AS cnt FROM profiles").fetchone()
            if row["cnt"] == 0:
                now = time.strftime("%Y-%m-%dT%H:%M:%S")
                pid = "default"
                ptid = "pt_default_1"
                sid = f"sess_{uuid.uuid4().hex[:8]}"
                conn.execute(
                    "INSERT INTO profiles(profile_id, name, created_at, updated_at) VALUES(?,?,?,?)",
                    (pid, "Default", now, now),
                )
                conn.execute(
                    "INSERT INTO playthroughs(playthrough_id, profile_id, name, created_at, is_active) VALUES(?,?,?,?,1)",
                    (ptid, pid, "Основное прохождение", now),
                )
                conn.execute(
                    "INSERT INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
                    (sid, pid, ptid, now),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO app_state(id, active_profile_id, active_playthrough_id, active_session_id) VALUES(1,?,?,?)",
                    (pid, ptid, sid),
                )

    def _bump_history_generation(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT value FROM schema_meta WHERE key='history_generation'").fetchone()
        cur_gen = int(row["value"]) if row and str(row["value"]).isdigit() else 1
        new_gen = cur_gen + 1
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('history_generation', ?)",
            (str(new_gen),),
        )
        return new_gen

    def get_sync_signature(self) -> tuple:
        """Fast lightweight signature for UI polling without loading all event/vocab rows."""
        with self._connect() as conn:
            st = conn.execute("SELECT active_profile_id, active_playthrough_id FROM app_state WHERE id=1").fetchone()
            pid = st["active_profile_id"] if st else "default"
            ptid = st["active_playthrough_id"] if st else "pt_default_1"
            gen_row = conn.execute("SELECT value FROM schema_meta WHERE key='history_generation'").fetchone()
            h_gen = int(gen_row["value"]) if gen_row and str(gen_row["value"]).isdigit() else 1
            p_cnt = conn.execute("SELECT COUNT(*) FROM profiles WHERE archived=0").fetchone()[0]
            e_cnt = conn.execute("SELECT COUNT(*) FROM events WHERE profile_id=? AND playthrough_id=?", (pid, ptid)).fetchone()[0]
            v_cnt = conn.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0]
            return (pid, ptid, h_gen, int(p_cnt), int(e_cnt), int(v_cnt))

    def get_active_context(self) -> dict:
        with self._connect() as conn:
            st = conn.execute("SELECT * FROM app_state WHERE id=1").fetchone()
            prof = conn.execute("SELECT * FROM profiles WHERE profile_id=?", (st["active_profile_id"],)).fetchone() if st else None
            if not prof:
                prof = conn.execute("SELECT * FROM profiles WHERE archived=0 ORDER BY created_at LIMIT 1").fetchone()
                if not prof:
                    prof = conn.execute("SELECT * FROM profiles ORDER BY created_at LIMIT 1").fetchone()
                if prof:
                    pt = conn.execute("SELECT * FROM playthroughs WHERE profile_id=? ORDER BY is_active DESC, created_at LIMIT 1", (prof["profile_id"],)).fetchone()
                    sid_row = conn.execute("SELECT session_id FROM sessions WHERE profile_id=? ORDER BY rowid DESC LIMIT 1", (prof["profile_id"],)).fetchone()
                    new_pid = prof["profile_id"]
                    new_ptid = pt["playthrough_id"] if pt else ""
                    new_sid = sid_row["session_id"] if sid_row else f"sess_{uuid.uuid4().hex[:10]}"
                    conn.execute(
                        "INSERT OR REPLACE INTO app_state(id, active_profile_id, active_playthrough_id, active_session_id) VALUES(1,?,?,?)",
                        (new_pid, new_ptid, new_sid),
                    )
                    st = conn.execute("SELECT * FROM app_state WHERE id=1").fetchone()
            pt = conn.execute("SELECT * FROM playthroughs WHERE playthrough_id=?", (st["active_playthrough_id"],)).fetchone()
            if not pt and prof:
                pt = conn.execute("SELECT * FROM playthroughs WHERE profile_id=? ORDER BY is_active DESC, created_at LIMIT 1", (prof["profile_id"],)).fetchone()
                if pt:
                    conn.execute("UPDATE app_state SET active_playthrough_id=? WHERE id=1", (pt["playthrough_id"],))
                    st = conn.execute("SELECT * FROM app_state WHERE id=1").fetchone()
            gen_row = conn.execute("SELECT value FROM schema_meta WHERE key='history_generation'").fetchone()
            h_gen = int(gen_row["value"]) if gen_row and str(gen_row["value"]).isdigit() else 1
            return {
                "profile_id": st["active_profile_id"],
                "profile_name": prof["name"] if prof else "",
                "playthrough_id": st["active_playthrough_id"],
                "playthrough_name": pt["name"] if pt else "",
                "session_id": st["active_session_id"],
                "shared_vocab": bool(prof["shared_vocab"]) if prof else False,
                "history_generation": h_gen,
            }

    def list_profiles(self, include_archived: bool = False) -> list[dict]:
        with self._connect() as conn:
            q = "SELECT * FROM profiles" + ("" if include_archived else " WHERE archived=0") + " ORDER BY created_at"
            rows = conn.execute(q).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["event_count"] = conn.execute(
                    "SELECT COUNT(*) FROM events WHERE profile_id=?", (r["profile_id"],)
                ).fetchone()[0]
                d["vocab_count"] = conn.execute(
                    "SELECT COUNT(*) FROM vocabulary WHERE profile_id=?", (r["profile_id"],)
                ).fetchone()[0]
                out.append(d)
            return out

    def create_profile(
        self,
        name: str,
        shared_vocab: bool = False,
        ui_lang: str = "ru",
        primary_lang: str = "ru",
        lane1_lang: str = "cs",
        lane2_lang: str = "en",
        select: bool = True,
    ) -> dict:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        pid = f"prof_{uuid.uuid4().hex[:10]}"
        ptid = f"pt_{uuid.uuid4().hex[:10]}"
        sid = f"sess_{uuid.uuid4().hex[:10]}"
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO profiles(profile_id, name, created_at, updated_at, shared_vocab,
                   ui_lang, primary_lang, lane1_lang, lane2_lang)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (pid, name.strip() or "New Profile", now, now, int(shared_vocab), ui_lang, primary_lang, lane1_lang, lane2_lang),
            )
            conn.execute(
                "INSERT INTO playthroughs(playthrough_id, profile_id, name, created_at, is_active) VALUES(?,?,?,?,1)",
                (ptid, pid, "Прохождение #1", now),
            )
            conn.execute(
                "INSERT INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
                (sid, pid, ptid, now),
            )
            if select:
                conn.execute(
                    "UPDATE app_state SET active_profile_id=?, active_playthrough_id=?, active_session_id=? WHERE id=1",
                    (pid, ptid, sid),
                )
                self._bump_history_generation(conn)
        return {"profile_id": pid, "playthrough_id": ptid, "session_id": sid, "name": name}

    def rename_profile(self, profile_id: str, new_name: str) -> bool:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE profiles SET name=?, updated_at=? WHERE profile_id=?",
                (new_name.strip(), now, profile_id),
            )
            return cur.rowcount > 0

    def archive_profile(self, profile_id: str, archived: bool = True) -> bool:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE profiles SET archived=?, updated_at=? WHERE profile_id=?",
                (int(archived), now, profile_id),
            )
            return cur.rowcount > 0

    def select_profile(self, profile_id: str, playthrough_id: str | None = None) -> dict:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            prof = conn.execute("SELECT * FROM profiles WHERE profile_id=?", (profile_id,)).fetchone()
            if not prof:
                raise KeyError(f"Unknown profile_id: {profile_id}")
            if playthrough_id:
                pt = conn.execute(
                    "SELECT * FROM playthroughs WHERE playthrough_id=? AND profile_id=?",
                    (playthrough_id, profile_id),
                ).fetchone()
            else:
                pt = conn.execute(
                    "SELECT * FROM playthroughs WHERE profile_id=? ORDER BY is_active DESC, created_at DESC LIMIT 1",
                    (profile_id,),
                ).fetchone()
            if not pt:
                raise KeyError(f"No playthrough found for profile {profile_id}")
            sid = f"sess_{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
                (sid, profile_id, pt["playthrough_id"], now),
            )
            conn.execute(
                "UPDATE app_state SET active_profile_id=?, active_playthrough_id=?, active_session_id=? WHERE id=1",
                (profile_id, pt["playthrough_id"], sid),
            )
            self._bump_history_generation(conn)
            return {"profile_id": profile_id, "playthrough_id": pt["playthrough_id"], "session_id": sid}

    def create_playthrough(self, profile_id: str, name: str, select: bool = True) -> dict:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        ptid = f"pt_{uuid.uuid4().hex[:10]}"
        with self._connect() as conn:
            if select:
                conn.execute("UPDATE playthroughs SET is_active=0 WHERE profile_id=?", (profile_id,))
            conn.execute(
                "INSERT INTO playthroughs(playthrough_id, profile_id, name, created_at, is_active) VALUES(?,?,?,?,?)",
                (ptid, profile_id, name.strip() or "Новое прохождение", now, int(select)),
            )
            sid = f"sess_{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
                (sid, profile_id, ptid, now),
            )
            if select:
                conn.execute(
                    "UPDATE app_state SET active_profile_id=?, active_playthrough_id=?, active_session_id=? WHERE id=1",
                    (profile_id, ptid, sid),
                )
                self._bump_history_generation(conn)
            return {"profile_id": profile_id, "playthrough_id": ptid, "session_id": sid}

    def list_playthroughs(self, profile_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM playthroughs WHERE profile_id=? ORDER BY created_at", (profile_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def quarantine_event(self, ev: dict, profile_id: str, playthrough_id: str, reason: str) -> str:
        """Persist an event that could not be committed to its target profile without silently rerouting it."""
        qid = f"quar_{uuid.uuid4().hex[:10]}"
        uid = str(ev.get("event_uid") or f"ev_{uuid.uuid4().hex[:12]}")
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO quarantine_events(
                    quarantine_id, intended_profile_id, intended_playthrough_id, event_uid, reason, event_json, created_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (qid, profile_id, playthrough_id, uid, reason, json.dumps(ev, ensure_ascii=False), now),
            )
        return qid

    def list_quarantine_events(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM quarantine_events ORDER BY rowid").fetchall()
            return [dict(r) for r in rows]

    def append_event(
        self,
        ev: dict,
        profile_id: str | None = None,
        playthrough_id: str | None = None,
        session_id: str | None = None,
    ) -> dict:
        with self._connect() as conn:
            st = conn.execute(
                "SELECT active_profile_id, active_playthrough_id, active_session_id FROM app_state WHERE id=1"
            ).fetchone()
            pid = profile_id or (st["active_profile_id"] if st else "default")
            ptid = playthrough_id or (st["active_playthrough_id"] if st else "pt_default_1")
            if session_id is not None:
                sid = session_id
                sess_row = conn.execute(
                    "SELECT session_id FROM sessions WHERE session_id=? AND profile_id=? AND playthrough_id=?",
                    (sid, pid, ptid),
                ).fetchone()
                if not sess_row:
                    raise sqlite3.IntegrityError(
                        f"session_id {sid!r} does not belong to profile={pid!r}, playthrough={ptid!r}"
                    )
            else:
                sid = None
                if st and st["active_profile_id"] == pid and st["active_playthrough_id"] == ptid and st["active_session_id"]:
                    cand_sid = st["active_session_id"]
                    sess_row = conn.execute(
                        "SELECT session_id FROM sessions WHERE session_id=? AND profile_id=? AND playthrough_id=?",
                        (cand_sid, pid, ptid),
                    ).fetchone()
                    if sess_row:
                        sid = sess_row["session_id"]
                if sid is None:
                    sess_row = conn.execute(
                        "SELECT session_id FROM sessions WHERE profile_id=? AND playthrough_id=? ORDER BY rowid DESC LIMIT 1",
                        (pid, ptid),
                    ).fetchone()
                    if sess_row:
                        sid = sess_row["session_id"]
                    else:
                        pt_row = conn.execute(
                            "SELECT playthrough_id FROM playthroughs WHERE profile_id=? AND playthrough_id=?",
                            (pid, ptid),
                        ).fetchone()
                        if not pt_row:
                            raise sqlite3.IntegrityError(
                                f"Invalid target profile={pid!r} or playthrough={ptid!r}"
                            )
                        sid = f"sess_{uuid.uuid4().hex[:10]}"
                        conn.execute(
                            "INSERT INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
                            (sid, pid, ptid, time.strftime("%Y-%m-%dT%H:%M:%S")),
                        )
            max_seq = conn.execute(
                "SELECT COALESCE(MAX(sequence_in_profile), 0) FROM events WHERE profile_id=?", (pid,)
            ).fetchone()[0]
            seq = int(max_seq) + 1
            uid = ev.get("event_uid") or f"ev_{uuid.uuid4().hex[:12]}"
            rel_voice = _normalize_rel_voice_path(ev.get("voice_path"))
            choice_node_id = str(ev.get("choice_node_id") or "")
            if ev.get("interaction_type") == "player_choice" and not choice_node_id:
                choice_cnt = conn.execute(
                    "SELECT COUNT(*) FROM events WHERE profile_id=? AND interaction_type='player_choice'",
                    (pid,),
                ).fetchone()[0]
                choice_node_id = f"В{int(choice_cnt) + 1}"
            result = conn.execute(
                """INSERT OR IGNORE INTO events(
                    event_uid, profile_id, playthrough_id, session_id, sequence_in_profile,
                    world_datetime, game_time, voice_path, text_key, role, source_kind,
                    grouping_confidence, scene_group, speaker_ru, speaker_en, speaker_cs,
                    speaker_pl, speaker_address_ephemeral, translations_json, raw_line,
                    interaction_type, speaker_id, speaker_confidence, speaker_origin,
                    dialogue_session_id, choice_node_id, linked_event_uid, choice_options_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    uid, pid, ptid, sid, seq,
                    ev.get("world_datetime", ""),
                    ev.get("game_time", "Игра: н/д"),
                    rel_voice,
                    ev.get("text_key") or "",
                    ev.get("role", "npc"),
                    ev.get("source_kind", "conversation"),
                    ev.get("grouping_confidence", "inferred"),
                    ev.get("scene_group", "world"),
                    ev.get("speaker_ru", ""),
                    ev.get("speaker_en", ""),
                    ev.get("speaker_cs", ""),
                    ev.get("speaker_pl", ""),
                    ev.get("speaker_address_ephemeral") or "",
                    json.dumps(ev.get("translations") or {}, ensure_ascii=False),
                    ev.get("raw", ""),
                    ev.get("interaction_type", ""),
                    ev.get("speaker_id", ""),
                    ev.get("speaker_confidence", ""),
                    ev.get("speaker_origin", ""),
                    ev.get("dialogue_session_id", ""),
                    choice_node_id,
                    ev.get("linked_event_uid", ""),
                    json.dumps(ev.get("choice_options") or [], ensure_ascii=False),
                ),
            )
        return {
            "event_uid": uid,
            "profile_id": pid,
            "playthrough_id": ptid,
            "session_id": sid,
            "sequence_in_profile": seq,
            "choice_node_id": choice_node_id,
            "inserted": result.rowcount == 1,
        }

    def link_pending_choice_to_event(
        self,
        next_event_uid: str,
        profile_id: str | None = None,
        playthrough_id: str | None = None,
        max_gap_seconds: float = 120.0,
    ) -> int:
        """Link the most recent unlinked player_choice in the same session & time window to the following dialogue event."""
        if not next_event_uid:
            return 0
        from datetime import datetime as _dt

        ctx = self.get_active_context()
        pid = profile_id or ctx["profile_id"]
        ptid = playthrough_id if playthrough_id is not None else ctx["playthrough_id"]
        with self._connect() as conn:
            next_row = conn.execute(
                "SELECT session_id, world_datetime FROM events WHERE event_uid=? AND profile_id=? AND playthrough_id=?",
                (next_event_uid, pid, ptid),
            ).fetchone()
            if not next_row:
                return 0
            row = conn.execute(
                """SELECT event_uid, world_datetime FROM events
                   WHERE profile_id=? AND playthrough_id=? AND session_id=?
                     AND interaction_type='player_choice'
                     AND COALESCE(grouping_confidence, '')!='cancelled'
                     AND COALESCE(linked_event_uid, '')='' AND event_uid!=?
                   ORDER BY sequence_in_profile DESC LIMIT 1""",
                (pid, ptid, next_row["session_id"], next_event_uid),
            ).fetchone()
            if not row:
                return 0
            dt_next_raw = str(next_row["world_datetime"] or "").strip()
            dt_ch_raw = str(row["world_datetime"] or "").strip()
            if dt_next_raw and dt_ch_raw:
                try:
                    dt_next = _dt.strptime(dt_next_raw, "%d.%m.%Y %H:%M:%S")
                    dt_ch = _dt.strptime(dt_ch_raw, "%d.%m.%Y %H:%M:%S")
                    gap = (dt_next - dt_ch).total_seconds()
                    if gap < 0 or gap > max_gap_seconds:
                        return 0
                except ValueError:
                    pass
            conn.execute(
                "UPDATE events SET linked_event_uid=? WHERE event_uid=?",
                (next_event_uid, row["event_uid"]),
            )
            self._bump_history_generation(conn)
            return 1

    @staticmethod
    def _norm_sub_txt(s: str) -> str:
        s = re.sub(r"<[^>]+>", " ", str(s or ""))
        return re.sub(r"\s+", " ", s).strip().casefold()

    def apply_subtitle_speaker(
        self,
        speaker_name: str | dict[str, str],
        subtitle_text: str,
        is_player: bool = False,
        profile_id: str | None = None,
        playthrough_id: str | None = None,
    ) -> int:
        """Update recent unresolved/generic NPC events when in-game SetSubtitles reveals the real name."""
        if isinstance(speaker_name, dict):
            spk_ru = str(speaker_name.get("ru") or speaker_name.get("en") or "").strip()
            spk_en = str(speaker_name.get("en") or spk_ru).strip()
            spk_cs = str(speaker_name.get("cs") or spk_en).strip()
            spk_pl = str(speaker_name.get("pl") or spk_en).strip()
        else:
            spk_ru = spk_en = spk_cs = spk_pl = str(speaker_name or "").strip()
        sub_raw = str(subtitle_text or "").strip()
        sub_key = (sub_raw[1:] if sub_raw.startswith("@") else sub_raw) if (sub_raw and " " not in sub_raw) else ""
        norm_sub = self._norm_sub_txt(sub_raw)
        if not spk_ru or (not norm_sub and not sub_key) or is_player:
            return 0
        ctx = self.get_active_context()
        pid = profile_id or ctx["profile_id"]
        ptid = playthrough_id if playthrough_id is not None else ctx["playthrough_id"]

        with self._connect() as conn:
            rows = conn.execute(
                """SELECT event_uid, session_id, text_key, speaker_ru, speaker_origin, speaker_confidence,
                          speaker_address_ephemeral, translations_json
                   FROM events WHERE profile_id=? AND playthrough_id=?
                   ORDER BY sequence_in_profile DESC LIMIT 120""",
                (pid, ptid),
            ).fetchall()
            matched_uids: list[str] = []
            matched_addrs: set[tuple[str, str]] = set()
            for r in rows:
                if r["speaker_origin"] == "user_override" or r["speaker_confidence"] == "confirmed":
                    continue
                hit = bool(sub_key and (r["text_key"] or "") == sub_key)
                if not hit and norm_sub:
                    tr = json.loads(r["translations_json"] or "{}")
                    for vals in tr.values():
                        cand_list = vals if isinstance(vals, list) else [vals]
                        for v in cand_list:
                            nv = self._norm_sub_txt(str(v or ""))
                            if nv and (nv == norm_sub or (len(norm_sub) >= 16 and (norm_sub in nv or nv in norm_sub))):
                                hit = True
                                break
                        if hit:
                            break
                if hit:
                    matched_uids.append(r["event_uid"])
                    addr = str(r["speaker_address_ephemeral"] or "").strip()
                    sid = str(r["session_id"] or "").strip()
                    if addr and sid:
                        matched_addrs.add((sid, addr))

            if not matched_uids:
                return 0
            lbl_ru = f"NPC ({spk_ru})"
            lbl_en = f"NPC ({spk_en})"
            lbl_cs = f"NPC ({spk_cs})"
            lbl_pl = f"NPC ({spk_pl})"
            sid_val = f"npc:{spk_en.casefold()}"
            for uid in matched_uids:
                conn.execute(
                    """UPDATE events SET speaker_ru=?, speaker_en=?, speaker_cs=?, speaker_pl=?,
                       speaker_id=?, speaker_confidence='confirmed', speaker_origin='subtitle_ui'
                       WHERE event_uid=?""",
                    (lbl_ru, lbl_en, lbl_cs, lbl_pl, sid_val, uid),
                )
            for sess_id, addr in matched_addrs:
                conn.execute(
                    """UPDATE events SET speaker_ru=?, speaker_en=?, speaker_cs=?, speaker_pl=?,
                       speaker_id=?, speaker_confidence='inferred', speaker_origin='subtitle_ui_addr'
                       WHERE profile_id=? AND playthrough_id=? AND session_id=? AND speaker_address_ephemeral=?
                         AND speaker_origin!='user_override' AND speaker_confidence!='confirmed'
                         AND role!='protagonist'""",
                    (lbl_ru, lbl_en, lbl_cs, lbl_pl, sid_val, pid, ptid, sess_id, addr),
                )
            self._bump_history_generation(conn)
            return len(matched_uids)

    def list_group_overrides(
        self,
        profile_id: str | None = None,
        playthrough_id: str | None = None,
    ) -> list[dict]:
        pid = profile_id or self.get_active_context()["profile_id"]
        with self._connect() as conn:
            if playthrough_id:
                rows = conn.execute(
                    "SELECT * FROM group_overrides WHERE profile_id=? AND (playthrough_id=? OR playthrough_id='') ORDER BY created_at, rowid",
                    (pid, playthrough_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM group_overrides WHERE profile_id=? ORDER BY created_at, rowid",
                    (pid,),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d.pop("payload_json") or "{}")
                out.append(d)
            return out

    def add_group_override(
        self,
        override_type: str,
        target_key: str,
        payload: dict | None = None,
        profile_id: str | None = None,
        playthrough_id: str | None = None,
    ) -> dict:
        ctx = self.get_active_context()
        pid = profile_id or ctx["profile_id"]
        ptid = playthrough_id if playthrough_id is not None else ctx["playthrough_id"]
        oid = f"ov_{uuid.uuid4().hex[:10]}"
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        pl = payload or {}
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO group_overrides(
                    override_id, profile_id, playthrough_id, override_type, target_key, payload_json, created_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (oid, pid, ptid, override_type, target_key, json.dumps(pl, ensure_ascii=False), now),
            )
            if override_type == "speaker_fix" and target_key:
                sp_ru = str(pl.get("speaker_ru") or "")
                sp_en = str(pl.get("speaker_en") or sp_ru)
                role = str(pl.get("role") or "npc")
                sid = str(pl.get("speaker_id") or f"user:{sp_ru.lower()}")
                if sp_ru:
                    conn.execute(
                        """UPDATE events SET speaker_ru=?, speaker_en=?, speaker_cs=?, speaker_pl=?,
                           role=?, speaker_id=?, speaker_confidence='confirmed', speaker_origin='user_override'
                           WHERE event_uid=? AND profile_id=?""",
                        (sp_ru, sp_en, sp_en, sp_en, role, sid, target_key, pid),
                    )
            self._bump_history_generation(conn)
        return {"override_id": oid, "profile_id": pid, "playthrough_id": ptid, "override_type": override_type, "target_key": target_key, "payload": pl}

    def get_conversation_groups(
        self,
        profile_id: str | None = None,
        playthrough_id: str | None = None,
        max_gap_seconds: float = 1800.0,
    ) -> list[dict]:
        from conversation_grouping import build_conversation_groups

        ctx = self.get_active_context()
        pid = profile_id or ctx["profile_id"]
        ptid = playthrough_id or ctx["playthrough_id"]
        events = self.get_events(profile_id=pid, playthrough_id=ptid)
        overrides = self.list_group_overrides(profile_id=pid, playthrough_id=ptid)
        return build_conversation_groups(events, overrides=overrides, max_gap_seconds=max_gap_seconds)

    def reclassify_events(self, profile_id: str | None = None) -> int:
        """Safely reclassify stored events with updated speaker rules without touching user overrides or raw fields."""
        from journal_store import classify_speech_event, _extract_voice_actor_prefix

        pid = profile_id or self.get_active_context()["profile_id"]
        events = self.get_events(profile_id=pid)
        if not events:
            return 0
        # First pass: classify each event (skipping user_override)
        resolved_by_key: dict[tuple[str, str], dict] = {}
        updates: list[dict] = []
        for ev in events:
            if (
                ev.get("speaker_origin") in {"user_override", "subtitle_ui"}
                or ev.get("source_kind") == "player_choice"
                or ev.get("interaction_type") == "player_choice"
            ):
                continue
            cls = classify_speech_event(
                ev.get("voice_path"),
                ev.get("text_key"),
                speaker_address=ev.get("speaker_address_ephemeral"),
            )
            # Preserve explicit protagonist role when no conflicting voice actor prefix exists
            if ev.get("role") == "protagonist" and not cls.get("voice_actor_prefix"):
                cls["role"] = "protagonist"
                cls["speaker_ru"] = ev.get("speaker_ru") or "Генри (Герой)"
                cls["speaker_en"] = ev.get("speaker_en") or "Henry (Hero)"
                cls["speaker_id"] = "hero:henry"
                cls["speaker_unresolved"] = False
            # Preserve existing non-default scene_group only when new classification falls back to world
            if cls.get("scene_group") == "world" and ev.get("scene_group") and ev.get("scene_group") != "world":
                cls["scene_group"] = ev["scene_group"]
            ev["_cls"] = cls
            addr = str(ev.get("speaker_address_ephemeral") or "")
            sid = str(ev.get("session_id") or "")
            if addr and not cls.get("speaker_unresolved", True):
                resolved_by_key[(sid, addr)] = cls

        with self._connect() as conn:
            for ev in events:
                cls = ev.get("_cls")
                if not cls:
                    continue
                addr = str(ev.get("speaker_address_ephemeral") or "")
                sid = str(ev.get("session_id") or "")
                if addr and cls.get("speaker_unresolved", True) and (sid, addr) in resolved_by_key:
                    src = resolved_by_key[(sid, addr)]
                    src_actor = str(src.get("voice_actor_prefix") or "")
                    ev_actor = str(cls.get("voice_actor_prefix") or _extract_voice_actor_prefix(ev.get("voice_path"), ev.get("text_key")))
                    if not (src_actor and ev_actor and src_actor != ev_actor) and not (
                        src.get("role") == "protagonist" and ev_actor and ev_actor != "tmck"
                    ):
                        for fld in ("speaker_ru", "speaker_en", "speaker_cs", "speaker_pl", "role", "speaker_id"):
                            cls[fld] = src[fld]
                        cls["speaker_origin"] = "address_same_session"
                        cls["speaker_confidence"] = "inferred"
                        cls["grouping_confidence"] = "address_propagated"
                conn.execute(
                    """UPDATE events SET role=?, source_kind=?, interaction_type=?, grouping_confidence=?,
                       scene_group=?, speaker_ru=?, speaker_en=?, speaker_cs=?, speaker_pl=?,
                       speaker_id=?, speaker_confidence=?, speaker_origin=?
                       WHERE event_uid=?""",
                    (
                        cls["role"], cls["source_kind"], cls.get("interaction_type", ""),
                        cls["grouping_confidence"], cls["scene_group"],
                        cls["speaker_ru"], cls["speaker_en"], cls["speaker_cs"], cls["speaker_pl"],
                        cls.get("speaker_id", ""), cls.get("speaker_confidence", ""), cls.get("speaker_origin", ""),
                        ev["event_uid"],
                    ),
                )
                updates.append(ev)
            if updates:
                self._bump_history_generation(conn)
        return len(updates)

    @staticmethod
    def _deserialize_event_row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["translations"] = json.loads(d.pop("translations_json") or "{}")
        raw_opts = d.pop("choice_options_json", "") or ""
        try:
            d["choice_options"] = json.loads(raw_opts) if raw_opts else []
        except ValueError:
            d["choice_options"] = []
        return d

    def get_events(self, profile_id: str | None = None, playthrough_id: str | None = None) -> list[dict]:
        pid = profile_id or self.get_active_context()["profile_id"]
        last_exc: sqlite3.OperationalError | None = None
        for attempt in range(3):
            try:
                with self._connect() as conn:
                    if playthrough_id:
                        rows = conn.execute(
                            "SELECT * FROM events WHERE profile_id=? AND playthrough_id=? ORDER BY sequence_in_profile",
                            (pid, playthrough_id),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT * FROM events WHERE profile_id=? ORDER BY sequence_in_profile", (pid,)
                        ).fetchall()
                    return [self._deserialize_event_row(r) for r in rows]
            except sqlite3.OperationalError as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise
        raise last_exc  # pragma: no cover

    def get_event_by_seq(
        self,
        sequence_in_profile: int,
        profile_id: str | None = None,
        playthrough_id: str | None = None,
    ) -> dict | None:
        ctx = self.get_active_context()
        pid = profile_id or ctx["profile_id"]
        ptid = playthrough_id or ctx["playthrough_id"]
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE profile_id=? AND playthrough_id=? AND sequence_in_profile=? LIMIT 1",
                (pid, ptid, int(sequence_in_profile)),
            ).fetchone()
            return self._deserialize_event_row(row) if row else None

    def get_event_by_uid(self, event_uid: str) -> dict | None:
        if not event_uid:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM events WHERE event_uid=? LIMIT 1", (event_uid,)).fetchone()
            return self._deserialize_event_row(row) if row else None


    def clear_profile_dialogs(self, profile_id: str, confirm: bool = False) -> dict:
        """Clear dialog events for ONE profile after creating a compact pre-clear .kcdlj backup; keeps vocabulary."""
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM events WHERE profile_id=?", (profile_id,)).fetchone()[0]
        if not confirm:
            return {"ok": False, "reason": "confirmation_required", "profile_id": profile_id, "event_count": cnt}
        bak_path = self.backup_dir / f"pre_clear_{profile_id}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}.kcdlj"
        self.export_profile_kcdlj(profile_id, bak_path)
        with self._connect() as conn:
            conn.execute("DELETE FROM events WHERE profile_id=?", (profile_id,))
            self._bump_history_generation(conn)
        return {"ok": True, "profile_id": profile_id, "cleared_events": cnt, "backup_path": str(bak_path)}

    def delete_profile(self, profile_id: str, confirm: bool = False) -> dict:
        """Delete an entire profile (events + vocabulary) after backup; refuses last active profile."""
        with self._connect() as conn:
            active_cnt = conn.execute("SELECT COUNT(*) FROM profiles WHERE archived=0").fetchone()[0]
            exists = conn.execute("SELECT 1 FROM profiles WHERE profile_id=?", (profile_id,)).fetchone()
        if not exists:
            return {"ok": False, "reason": "not_found"}
        if profile_id == "default":
            return {"ok": False, "reason": "cannot_delete_default_profile"}
        if active_cnt <= 1:
            return {"ok": False, "reason": "cannot_delete_last_profile"}
        if not confirm:
            return {"ok": False, "reason": "confirmation_required"}
        bak_path = self.backup_dir / f"pre_delete_{profile_id}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}.kcdlj"
        self.export_profile_kcdlj(profile_id, bak_path)
        with self._connect() as conn:
            conn.execute("DELETE FROM vocabulary WHERE profile_id=?", (profile_id,))
            conn.execute("DELETE FROM profiles WHERE profile_id=?", (profile_id,))
            st = conn.execute("SELECT active_profile_id FROM app_state WHERE id=1").fetchone()
            if st and st["active_profile_id"] == profile_id:
                nxt = conn.execute("SELECT profile_id FROM profiles WHERE archived=0 LIMIT 1").fetchone()
                if nxt:
                    pt = conn.execute("SELECT playthrough_id FROM playthroughs WHERE profile_id=? LIMIT 1", (nxt["profile_id"],)).fetchone()
                    conn.execute(
                        "UPDATE app_state SET active_profile_id=?, active_playthrough_id=? WHERE id=1",
                        (nxt["profile_id"], pt["playthrough_id"]),
                    )
        return {"ok": True, "deleted_profile_id": profile_id, "backup_path": str(bak_path)}

    def migrate_legacy_storage(self, history_path: Path, vocab_path: Path) -> dict:
        """Idempotently migrate legacy journal_history.jsonl and vocabulary.json into 'default' profile."""
        with self._connect() as conn:
            already = conn.execute(
                "SELECT value FROM schema_meta WHERE key='migrated_legacy_v1'"
            ).fetchone()
            if already:
                return {"ok": True, "already_migrated": True, "events_migrated": 0, "vocab_migrated": 0}

        ev_count = 0
        seq_to_uid: dict[int, str] = {}
        if history_path.is_file():
            for line in history_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                ev = json.loads(line)
                res = self.append_event(ev, profile_id="default", playthrough_id="pt_default_1")
                if "sequence_in_log" in ev:
                    seq_to_uid[int(ev["sequence_in_log"])] = res["event_uid"]
                ev_count += 1

        v_count = 0
        if vocab_path.is_file():
            try:
                raw_v = json.loads(vocab_path.read_text(encoding="utf-8"))
                for seq_key, card in raw_v.items():
                    seq_i = int(seq_key) if str(seq_key).isdigit() else 0
                    self.save_vocabulary_card(
                        profile_id="default",
                        event_uid=seq_to_uid.get(seq_i, ""),
                        sequence_in_profile=seq_i,
                        text_key=card.get("text_key", ""),
                        selected_text=card.get("note", ""),
                        source_lang="cs",
                        status=card.get("status", "learning"),
                        ab_start_s=float(card.get("ab_start_s", 0.0)),
                        ab_end_s=float(card.get("ab_end_s", 0.0)),
                        translations=card.get("translations") or {},
                    )
                    v_count += 1
            except (OSError, ValueError):
                pass

        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('migrated_legacy_v1', ?)",
                (time.strftime("%Y-%m-%dT%H:%M:%S"),),
            )
        return {"ok": True, "already_migrated": False, "events_migrated": ev_count, "vocab_migrated": v_count}



def seed_synthetic_demo(db: JournalDatabase) -> dict:
    """Explicit opt-in demonstration mode with purely synthetic lines (never run automatically)."""
    ctx = db.get_active_context()
    pid = ctx["profile_id"]
    ptid = ctx["playthrough_id"]
    sid = ctx["session_id"]
    samples = [
        {
            "event_uid": f"demo_syn_1_{uuid.uuid4().hex[:6]}",
            "world_datetime": time.strftime("%d.%m.%Y %H:%M:%S"),
            "game_time": "Демо",
            "voice_path": "",
            "text_key": "demo_synthetic_greeting_npc",
            "role": "npc",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "grouping_confidence": "inferred",
            "scene_group": "demo_tavern",
            "speaker_id": "npc:demo_innkeeper",
            "speaker_ru": "Корчмарь (Демо)",
            "speaker_en": "Innkeeper (Demo)",
            "speaker_cs": "Hospodský (Demo)",
            "speaker_pl": "Karczmarz (Demo)",
            "translations": {
                "Russian": ["Добро пожаловать в демо-журнал! Новые реплики появятся автоматически во время игры."],
                "Czech": ["Vítejte v ukázkovém deníku! Nové věty se uloží automaticky při hraní."],
                "English": ["Welcome to the demo journal! New lines will appear automatically as you play."],
            },
        },
        {
            "event_uid": f"demo_syn_2_{uuid.uuid4().hex[:6]}",
            "world_datetime": time.strftime("%d.%m.%Y %H:%M:%S"),
            "game_time": "Демо",
            "voice_path": "",
            "text_key": "demo_synthetic_reply_hero",
            "role": "protagonist",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "grouping_confidence": "inferred",
            "scene_group": "demo_tavern",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Демо)",
            "speaker_en": "Henry (Demo)",
            "speaker_cs": "Jindřich (Demo)",
            "speaker_pl": "Henryk (Demo)",
            "translations": {
                "Russian": ["Спасибо, я просто проверяю интерфейс обучения."],
                "Czech": ["Děkuji, jen si zkouším rozhraní pro studium jazyků."],
                "English": ["Thank you, I am just trying out the language study interface."],
            },
        },
    ]
    inserted = 0
    for ev in samples:
        res = db.append_event(ev, profile_id=pid, playthrough_id=ptid, session_id=sid)
        if res.get("inserted"):
            inserted += 1
    return {"ok": True, "events": inserted, "profile_id": pid}

