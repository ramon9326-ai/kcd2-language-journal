#!/usr/bin/env python3
"""Unified SQLite storage, profile/playthrough/session isolation, migration, and .kcdlj portability."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
import os
import re
import sqlite3
import time
import uuid
import zipfile
from pathlib import Path

from journal_store import GAME_DEFAULT, VOICE_LANG_FOLDERS, get_voice_pack_status

SCHEMA_VERSION = 1
KCDLJ_FORMAT = "kcdlj-v1"


def get_default_data_dir() -> Path:
    """Return persistent user data directory (%LOCALAPPDATA%/KCD2LanguageJournal on Windows)."""
    env_dir = os.environ.get("KCDLJ_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "KCD2LanguageJournal"
    return Path.home() / ".kcd2_language_journal"


def locate_kcd2_game_dir(explicit_dir: Path | None = None) -> Path | None:
    """Auto-detect Kingdom Come: Deliverance II installation via explicit path, env, settings, Steam VDF, or default."""
    if os.environ.get("KCDLJ_STRICT_TEST_ISOLATION") == "1":
        supplied = explicit_dir if explicit_dir is not None else os.environ.get("KCD2_GAME_DIR", "").strip()
        if not supplied:
            raise ValueError("Strict test isolation requires an explicit game directory")
        game_dir = Path(supplied).resolve()
        if not (game_dir / "Localization").is_dir():
            raise ValueError(f"Invalid test game directory: {game_dir}")
        env_dir = os.environ.get("KCD2_GAME_DIR", "").strip()
        if explicit_dir is not None and env_dir and game_dir != Path(env_dir).resolve():
            raise ValueError(f"Test game directory differs from KCD2_GAME_DIR: {game_dir}")
        return game_dir
    candidates: list[Path] = []
    if explicit_dir is not None:
        candidates.append(Path(explicit_dir))
    env_game = os.environ.get("KCD2_GAME_DIR", "").strip()
    if env_game:
        candidates.append(Path(env_game))
    try:
        saved_gd = str(load_capture_settings().get("game_dir") or "").strip()
        if saved_gd:
            candidates.append(Path(saved_gd))
    except Exception:
        pass

    if os.name == "nt":
        steam_roots: list[Path] = []
        try:
            from steam_launch import find_steam_path
            sp = find_steam_path()
            if sp is not None:
                steam_roots.append(sp)
        except Exception:
            pass
        for fallback_root in (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam",
        ):
            if fallback_root not in steam_roots:
                steam_roots.append(fallback_root)
        for sroot in steam_roots:
            vdf = sroot / "steamapps" / "libraryfolders.vdf"
            if vdf.is_file():
                try:
                    txt = vdf.read_text(encoding="utf-8", errors="replace")
                    for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                        lib = Path(m.group(1).replace("\\\\", "\\"))
                        candidates.append(lib / "steamapps" / "common" / "KingdomComeDeliverance2")
                except OSError:
                    pass
            candidates.append(sroot / "steamapps" / "common" / "KingdomComeDeliverance2")

    candidates.append(GAME_DEFAULT)
    for cand in candidates:
        if (cand / "Localization").is_dir():
            return cand
    return None


def _normalize_rel_voice_path(raw_path: object) -> str:
    """Convert any absolute or backslash game voice path into a portable relative Localization/... path."""
    if raw_path is None or raw_path == "":
        return ""
    if not isinstance(raw_path, str):
        if isinstance(raw_path, (int, float)) and not isinstance(raw_path, bool):
            raw_path = str(raw_path)
        else:
            return ""
    norm = raw_path.replace("\\", "/").strip()
    idx = norm.lower().find("localization/")
    if idx >= 0:
        return norm[idx:]
    # Strip any Windows drive prefix like D:/...
    if len(norm) >= 2 and norm[1] == ":":
        parts = norm.split("/", 2)
        return parts[-1] if parts else ""
    return norm


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class JournalDatabase:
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

    def format_clipboard_card(
        self,
        sequence_in_profile: int,
        primary_lang: str = "ru",
        lane1_lang: str = "cs",
        lane2_lang: str = "en",
        event_uid: str | None = None,
    ) -> str:
        from journal_store import ALL_16_LANGS

        ev = self.get_event_by_uid(event_uid) if event_uid else None
        if ev is None:
            ev = self.get_event_by_seq(sequence_in_profile)
        if not ev:
            return f"[KCD2 Language Journal] Запись #{sequence_in_profile} не найдена в активном профиле."
        code_to_xml = {item[0]: item[2] for item in ALL_16_LANGS}
        tr = ev.get("translations") or {}

        def _txt(code: str) -> str:
            xml_stem = code_to_xml.get(code.lower(), code)
            vals = tr.get(xml_stem) or []
            if isinstance(vals, list):
                return vals[0] if vals else ""
            return str(vals or "")

        lines = [
            f"[KCD2 Language Journal] Запись #{ev.get('sequence_in_profile')}",
            f"Говорящий: {ev.get('speaker_ru') or 'Неизвестно'} | Ключ: {ev.get('text_key', '')}",
        ]
        for label, code in (
            ("Основной язык", primary_lang),
            ("Учебный ряд 1", lane1_lang),
            ("Учебный ряд 2", lane2_lang),
        ):
            c_up = code.upper()
            txt = _txt(code)
            lines.append(f"{label} [{c_up}]: {txt or f'(нет текста для {c_up})'}")
        return "\n".join(lines)

    def upsert_vocabulary_from_game(
        self,
        sequence_in_profile: int,
        status: str = "learning",
        ab_start_s: float = 0.0,
        ab_end_s: float = 0.0,
        selected_text: str = "",
        source_lang: str = "cs",
        note: str = "",
        event_uid: str = "",
    ) -> dict:
        ctx = self.get_active_context()
        ev = self.get_event_by_uid(event_uid) if event_uid else None
        if ev is None:
            ev = self.get_event_by_seq(sequence_in_profile, ctx["profile_id"], ctx["playthrough_id"])
        uid = ev["event_uid"] if ev else event_uid
        text_key = ev.get("text_key", "") if ev else f"seq_{sequence_in_profile}"
        translations = ev.get("translations") or {} if ev else {}
        if not selected_text and ev:
            vals = translations.get("Czech") or translations.get("English") or []
            selected_text = vals[0] if isinstance(vals, list) and vals else str(vals or text_key)
        target_pid = "__shared__" if ctx["shared_vocab"] else ctx["profile_id"]
        norm_status = status if status in ("new", "learning", "learned") else "learning"
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            existing = None
            if uid:
                existing = conn.execute(
                    "SELECT card_id FROM vocabulary WHERE profile_id=? AND event_uid=? LIMIT 1",
                    (target_pid, uid),
                ).fetchone()
            if existing is None:
                existing = conn.execute(
                    "SELECT card_id FROM vocabulary WHERE profile_id=? AND sequence_in_profile=? AND text_key=? LIMIT 1",
                    (target_pid, int(sequence_in_profile), text_key),
                ).fetchone()
            if existing is not None:
                conn.execute(
                    """UPDATE vocabulary
                       SET status=?, ab_start_s=?, ab_end_s=?, updated_at=?,
                           selected_text=COALESCE(NULLIF(?, ''), selected_text),
                           note=COALESCE(NULLIF(?, ''), note)
                       WHERE card_id=?""",
                    (
                        norm_status,
                        round(float(ab_start_s), 2),
                        round(float(ab_end_s), 2),
                        now,
                        selected_text,
                        note,
                        existing["card_id"],
                    ),
                )
                return {"card_id": existing["card_id"], "profile_id": target_pid, "event_uid": uid, "updated": True}
        res = self.save_vocabulary_card(
            profile_id=target_pid,
            event_uid=uid,
            sequence_in_profile=int(sequence_in_profile),
            text_key=text_key,
            selected_text=selected_text,
            source_lang=source_lang,
            note=note,
            status=norm_status,
            ab_start_s=round(float(ab_start_s), 2),
            ab_end_s=round(float(ab_end_s), 2),
            translations=translations,
        )
        res["event_uid"] = uid
        res["updated"] = False
        return res

    def remove_vocabulary_by_event(
        self,
        sequence_in_profile: int,
        event_uid: str = "",
        profile_id: str | None = None,
    ) -> int:
        ctx = self.get_active_context()
        target_pid = profile_id or ("__shared__" if ctx["shared_vocab"] else ctx["profile_id"])
        ev = self.get_event_by_uid(event_uid) if event_uid else self.get_event_by_seq(
            sequence_in_profile, ctx["profile_id"], ctx["playthrough_id"]
        )
        uid = ev["event_uid"] if ev else event_uid
        with self._connect() as conn:
            if uid:
                cur = conn.execute(
                    "DELETE FROM vocabulary WHERE profile_id=? AND event_uid=?",
                    (target_pid, uid),
                )
                if cur.rowcount > 0:
                    return cur.rowcount
            cur = conn.execute(
                "DELETE FROM vocabulary WHERE profile_id=? AND sequence_in_profile=?",
                (target_pid, int(sequence_in_profile)),
            )
            return cur.rowcount

    def export_vocabulary(self, out_dir: Path | None = None, profile_id: str | None = None) -> dict[str, str]:
        from journal_store import atomic_write_text, get_runtime_storage_dir

        target_dir = Path(out_dir) if out_dir is not None else (get_runtime_storage_dir() / "exports")
        target_dir.mkdir(parents=True, exist_ok=True)
        cards = self.get_vocabulary(profile_id=profile_id)
        json_path = target_dir / "vocabulary_export.json"
        txt_path = target_dir / "vocabulary_export.txt"
        payload = {
            "project": "KCD2 Language Journal",
            "exported_at": time.strftime("%d.%m.%Y %H:%M:%S"),
            "count": len(cards),
            "items": cards,
        }
        atomic_write_text(json_path, json.dumps(payload, ensure_ascii=False, indent=2))
        txt_lines = [
            "======================================================================",
            f"KCD2 LANGUAGE JOURNAL — ЛИЧНЫЙ СЛОВАРЬ ФРАЗ (Экспорт: {payload['exported_at']})",
            "======================================================================",
            "",
        ]
        for item in cards:
            txt_lines.append(
                f"Запись #{item.get('sequence_in_profile', 0)} | Слово: {item.get('selected_text', '')} | "
                f"Статус: {item.get('status', 'learning')} | A–B: {item.get('ab_start_s', 0.0)}s..{item.get('ab_end_s', 0.0)}s"
            )
            txt_lines.append(f"Ключ: {item.get('text_key', '')}")
            if item.get("user_translation") or item.get("note"):
                txt_lines.append(f"  Перевод/Заметка: {item.get('user_translation', '')} {item.get('note', '')}".strip())
            tr = item.get("translations") or {}
            for l_name in ("Russian", "Czech", "English", "Polish", "French", "German", "Japanese"):
                vals = tr.get(l_name)
                if vals:
                    txt_lines.append(f"  [{l_name}] {vals[0] if isinstance(vals, list) else vals}")
            txt_lines.append("")
        atomic_write_text(txt_path, "\n".join(txt_lines))
        return {"json": str(json_path), "txt": str(txt_path)}

    def save_vocabulary_card(
        self,
        profile_id: str | None = None,
        event_uid: str = "",
        sequence_in_profile: int = 0,
        text_key: str = "",
        selected_text: str = "",
        source_lang: str = "cs",
        user_translation: str = "",
        note: str = "",
        status: str = "learning",
        ab_start_s: float = 0.0,
        ab_end_s: float = 0.0,
        translations: dict | None = None,
        voice_path: str = "",
    ) -> dict:
        ctx = self.get_active_context()
        pid = profile_id or ("__shared__" if ctx["shared_vocab"] else ctx["profile_id"])
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        cid = f"card_{uuid.uuid4().hex[:12]}"
        with self._connect() as conn:
            vp = str(voice_path or "")
            if not vp and event_uid:
                row = conn.execute("SELECT voice_path FROM events WHERE event_uid=? LIMIT 1", (event_uid,)).fetchone()
                if row and row["voice_path"]:
                    vp = str(row["voice_path"])
            conn.execute(
                """INSERT INTO vocabulary(
                    card_id, profile_id, event_uid, sequence_in_profile, text_key,
                    selected_text, source_lang, user_translation, note, status,
                    ab_start_s, ab_end_s, translations_json, voice_path, created_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    cid, pid, event_uid, sequence_in_profile, text_key,
                    selected_text, source_lang, user_translation, note, status,
                    ab_start_s, ab_end_s, json.dumps(translations or {}, ensure_ascii=False),
                    vp, now, now,
                ),
            )
        return {"card_id": cid, "profile_id": pid}

    def get_vocabulary(self, profile_id: str | None = None, include_shared: bool = True) -> list[dict]:
        pid = profile_id or self.get_active_context()["profile_id"]
        with self._connect() as conn:
            if pid == "__shared__":
                rows = conn.execute(
                    "SELECT * FROM vocabulary WHERE profile_id='__shared__' ORDER BY created_at"
                ).fetchall()
            else:
                prof = conn.execute("SELECT shared_vocab FROM profiles WHERE profile_id=?", (pid,)).fetchone()
                is_shared = bool(prof and prof["shared_vocab"])
                if include_shared and is_shared:
                    rows = conn.execute(
                        "SELECT * FROM vocabulary WHERE profile_id IN (?, '__shared__') ORDER BY created_at",
                        (pid,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM vocabulary WHERE profile_id=? ORDER BY created_at", (pid,)
                    ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["translations"] = json.loads(d.pop("translations_json") or "{}")
                out.append(d)
            return out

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

    def export_profile_kcdlj(self, profile_id: str, output_path: Path) -> Path:
        """Export profile, playthroughs, events, and vocabulary to a portable .kcdlj ZIP (no PAK/OGG)."""
        with self._connect() as conn:
            prof = conn.execute("SELECT * FROM profiles WHERE profile_id=?", (profile_id,)).fetchone()
            if not prof:
                raise KeyError(f"Unknown profile_id: {profile_id}")
            playthroughs = [dict(r) for r in conn.execute("SELECT * FROM playthroughs WHERE profile_id=?", (profile_id,)).fetchall()]
            sessions = [dict(r) for r in conn.execute("SELECT * FROM sessions WHERE profile_id=?", (profile_id,)).fetchall()]
        events = self.get_events(profile_id=profile_id)
        vocab = self.get_vocabulary(profile_id=profile_id)
        overrides = self.list_group_overrides(profile_id=profile_id)

        from conversation_grouping import build_conversation_groups

        events = self.get_events(profile_id=profile_id)
        vocab = self.get_vocabulary(profile_id=profile_id)
        overrides = self.list_group_overrides(profile_id=profile_id)
        pre_groups = build_conversation_groups(events, overrides=[])
        group_anchors = {
            g["conversation_group_id"]: (g["group_kind"], g["event_uids"][0])
            for g in pre_groups
            if g.get("event_uids")
        }

        ev_bytes = json.dumps(events, ensure_ascii=False, indent=2).encode("utf-8")
        voc_bytes = json.dumps(vocab, ensure_ascii=False, indent=2).encode("utf-8")
        manifest = {
            "format": KCDLJ_FORMAT,
            "schema_version": SCHEMA_VERSION,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "profile": dict(prof),
            "playthroughs": playthroughs,
            "sessions": sessions,
            "group_overrides": overrides,
            "group_anchors": group_anchors,
            "counts": {"events": len(events), "vocabulary": len(vocab), "group_overrides": len(overrides)},
            "checksums": {
                "events.json": _sha256_bytes(ev_bytes),
                "vocabulary.json": _sha256_bytes(voc_bytes),
            },
        }
        man_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".tmp")
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", man_bytes)
            zf.writestr("events.json", ev_bytes)
            zf.writestr("vocabulary.json", voc_bytes)
        os.replace(tmp, out)
        return out

    def import_profile_kcdlj(
        self,
        kcdlj_path: Path,
        mode: str = "new",
        target_profile_id: str | None = None,
        game_dir: Path | None = None,
    ) -> dict:
        """Import a portable .kcdlj archive ('new', 'merge', or 'replace'), verifying schema, size, and checksums."""
        max_entry_bytes = 128 * 1024 * 1024
        max_total_bytes = 256 * 1024 * 1024
        if mode not in ("new", "merge", "replace"):
            return {"ok": False, "reason": f"invalid_mode:{mode}"}
        p = Path(kcdlj_path)
        if not p.is_file():
            return {"ok": False, "reason": "file_not_found"}

        try:
            with zipfile.ZipFile(p, "r") as zf:
                raw_names = zf.namelist()
                if len(raw_names) != len(set(raw_names)):
                    return {"ok": False, "reason": "duplicate_zip_entries"}
                names = set(raw_names)
                required = {"manifest.json", "events.json", "vocabulary.json"}
                if not required.issubset(names):
                    return {"ok": False, "reason": "missing_required_entries"}
                unexpected = sorted(names - required)
                if unexpected:
                    return {"ok": False, "reason": f"unexpected_zip_entries:{','.join(unexpected[:5])}"}
                total_uncompressed = 0
                for req_name in ("manifest.json", "events.json", "vocabulary.json"):
                    info = zf.getinfo(req_name)
                    if info.file_size > max_entry_bytes:
                        return {"ok": False, "reason": f"entry_too_large:{req_name}"}
                    total_uncompressed += info.file_size
                if total_uncompressed > max_total_bytes:
                    return {"ok": False, "reason": "archive_uncompressed_too_large"}
                man_raw = zf.read("manifest.json")
                ev_raw = zf.read("events.json")
                voc_raw = zf.read("vocabulary.json")
        except (OSError, zipfile.BadZipFile) as exc:
            return {"ok": False, "reason": f"corrupt_archive:{exc}"}

        try:
            manifest = json.loads(man_raw.decode("utf-8"))
            events = json.loads(ev_raw.decode("utf-8"))
            vocab = json.loads(voc_raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            return {"ok": False, "reason": f"invalid_json:{exc}"}

        if not isinstance(manifest, dict) or not isinstance(events, list) or not isinstance(vocab, list):
            return {"ok": False, "reason": "invalid_schema_types"}
        if any(not isinstance(e, dict) for e in events) or any(not isinstance(c, dict) for c in vocab):
            return {"ok": False, "reason": "invalid_record_type"}

        sv = manifest.get("schema_version")
        if manifest.get("format") != KCDLJ_FORMAT or not isinstance(sv, int) or isinstance(sv, bool) or sv != SCHEMA_VERSION:
            return {"ok": False, "reason": "incompatible_schema_version"}

        cs = manifest.get("checksums")
        if not isinstance(cs, dict):
            return {"ok": False, "reason": "invalid_checksums_type"}
        if cs.get("events.json") != _sha256_bytes(ev_raw) or cs.get("vocabulary.json") != _sha256_bytes(voc_raw):
            return {"ok": False, "reason": "checksum_mismatch"}

        prof_meta = manifest.get("profile")
        if prof_meta is None:
            prof_meta = {}
        if not isinstance(prof_meta, dict):
            return {"ok": False, "reason": "invalid_profile_meta"}
        src_pts = manifest.get("playthroughs")
        src_sessions = manifest.get("sessions")
        if src_pts is None:
            src_pts = []
        if src_sessions is None:
            src_sessions = []
        if not isinstance(src_pts, list) or not isinstance(src_sessions, list):
            return {"ok": False, "reason": "invalid_hierarchy_meta"}
        if any(not isinstance(pt, dict) for pt in src_pts) or any(not isinstance(s, dict) for s in src_sessions):
            return {"ok": False, "reason": "invalid_hierarchy_meta"}

        overrides_in = manifest.get("group_overrides")
        if overrides_in is None:
            overrides_in = []
        if not isinstance(overrides_in, list) or any(not isinstance(ov, dict) for ov in overrides_in):
            return {"ok": False, "reason": "invalid_group_overrides"}

        raw_anchors = manifest.get("group_anchors")
        if raw_anchors is None:
            raw_anchors = {}
        if not isinstance(raw_anchors, dict):
            return {"ok": False, "reason": "invalid_group_anchors"}

        def _parse_int_field(val: object, default: int = 0) -> int:
            if val is None or val == "":
                return default
            if isinstance(val, bool) or not isinstance(val, (int, float, str)):
                raise ValueError("invalid_int")
            if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                raise ValueError("invalid_int")
            parsed = int(val)
            # Reserve headroom for subsequent sequence increments (max_seq += 1) within SQLite 64-bit signed int
            if parsed < 0 or parsed > 4611686018427387904:
                raise ValueError("int_out_of_range")
            return parsed

        def _parse_float_field(val: object, default: float = 0.0) -> float:
            if val is None or val == "":
                return default
            if isinstance(val, bool) or not isinstance(val, (int, float, str)):
                raise ValueError("invalid_float")
            f = float(val)
            if math.isnan(f) or math.isinf(f):
                raise ValueError("invalid_float")
            return f

        try:
            parsed_ev_seqs = [_parse_int_field(ev.get("sequence_in_profile"), 0) for ev in events]
            parsed_vocab_nums = [
                (
                    _parse_int_field(card.get("sequence_in_profile"), 0),
                    _parse_float_field(card.get("ab_start_s"), 0.0),
                    _parse_float_field(card.get("ab_end_s"), 0.0),
                )
                for card in vocab
            ]
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "reason": "invalid_numeric_value"}

        for k in ("name", "ui_lang", "primary_lang", "lane1_lang", "lane2_lang"):
            v = prof_meta.get(k)
            if v is not None and not isinstance(v, str):
                return {"ok": False, "reason": "invalid_profile_meta"}
        if prof_meta.get("shared_vocab") is not None and not isinstance(prof_meta.get("shared_vocab"), (bool, int)):
            return {"ok": False, "reason": "invalid_profile_meta"}
        for pt in src_pts:
            for k in ("playthrough_id", "name", "created_at"):
                v = pt.get(k)
                if v is not None and not isinstance(v, str):
                    return {"ok": False, "reason": "invalid_hierarchy_meta"}
            if pt.get("is_active") is not None and not isinstance(pt.get("is_active"), (bool, int)):
                return {"ok": False, "reason": "invalid_hierarchy_meta"}
        for s in src_sessions:
            for k in ("session_id", "playthrough_id", "started_at", "ended_at"):
                v = s.get(k)
                if v is not None and not isinstance(v, str):
                    return {"ok": False, "reason": "invalid_hierarchy_meta"}
        for ov in overrides_in:
            for k in ("override_type", "target_key", "playthrough_id", "created_at"):
                v = ov.get(k)
                if v is not None and not isinstance(v, str):
                    return {"ok": False, "reason": "invalid_group_overrides"}
            if ov.get("payload") is not None and not isinstance(ov.get("payload"), dict):
                return {"ok": False, "reason": "invalid_group_overrides"}

        _ev_str_keys = (
            "event_uid", "playthrough_id", "session_id", "world_datetime", "game_time",
            "voice_path", "text_key", "role", "source_kind", "grouping_confidence",
            "scene_group", "speaker_ru", "speaker_en", "speaker_cs", "speaker_pl",
            "speaker_address_ephemeral", "raw", "raw_line", "interaction_type",
            "speaker_id", "speaker_confidence", "speaker_origin", "dialogue_session_id",
            "choice_node_id", "linked_event_uid",
        )
        for ev in events:
            if ev.get("translations") is not None and not isinstance(ev.get("translations"), dict):
                return {"ok": False, "reason": "invalid_record_field"}
            for str_k in _ev_str_keys:
                v = ev.get(str_k)
                if v is not None and not isinstance(v, str):
                    return {"ok": False, "reason": "invalid_record_field"}
        _card_str_keys = (
            "card_id", "event_uid", "text_key", "voice_path", "selected_text",
            "source_lang", "user_translation", "note", "status", "created_at", "updated_at",
        )
        for card in vocab:
            if card.get("translations") is not None and not isinstance(card.get("translations"), dict):
                return {"ok": False, "reason": "invalid_record_field"}
            for str_k in _card_str_keys:
                v = card.get(str_k)
                if v is not None and not isinstance(v, str):
                    return {"ok": False, "reason": "invalid_record_field"}

        if mode in ("merge", "replace"):
            if not target_profile_id:
                return {"ok": False, "reason": "target_profile_id_required"}
            with self._connect() as conn:
                exists = conn.execute(
                    "SELECT 1 FROM profiles WHERE profile_id=?", (str(target_profile_id),)
                ).fetchone()
            if not exists:
                return {"ok": False, "reason": "target_profile_not_found"}
            bak = self.backup_dir / f"pre_import_{target_profile_id}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}.kcdlj"
            self.export_profile_kcdlj(target_profile_id, bak)

        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        imported_events = 0
        imported_vocab = 0
        imported_playthroughs = 0

        with self._connect() as conn:
            if mode == "new":
                dest_pid = f"prof_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """INSERT INTO profiles(profile_id, name, created_at, updated_at, shared_vocab,
                       ui_lang, primary_lang, lane1_lang, lane2_lang)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        dest_pid,
                        f"{prof_meta.get('name', 'Imported')} (Imported)",
                        now,
                        now,
                        int(bool(prof_meta.get("shared_vocab", False))),
                        prof_meta.get("ui_lang", "ru"),
                        prof_meta.get("primary_lang", "ru"),
                        prof_meta.get("lane1_lang", "cs"),
                        prof_meta.get("lane2_lang", "en"),
                    ),
                )
            else:
                dest_pid = str(target_profile_id)
                if mode == "replace":
                    conn.execute("DELETE FROM events WHERE profile_id=?", (dest_pid,))
                    conn.execute("DELETE FROM vocabulary WHERE profile_id=?", (dest_pid,))
                    conn.execute("DELETE FROM group_overrides WHERE profile_id=?", (dest_pid,))
                    conn.execute("DELETE FROM sessions WHERE profile_id=?", (dest_pid,))
                    conn.execute("DELETE FROM playthroughs WHERE profile_id=?", (dest_pid,))

            pt_map: dict[str, str] = {}
            existing_pts_by_name: dict[str, str] = {}
            if mode == "merge":
                for r in conn.execute("SELECT playthrough_id, name FROM playthroughs WHERE profile_id=?", (dest_pid,)).fetchall():
                    existing_pts_by_name[r["name"]] = r["playthrough_id"]

            first_new_ptid = None
            active_new_ptid = None
            for pt in src_pts:
                if not isinstance(pt, dict):
                    continue
                old_ptid = str(pt.get("playthrough_id") or "")
                pt_name = str(pt.get("name") or "Прохождение")
                if mode == "merge" and pt_name in existing_pts_by_name:
                    new_ptid = existing_pts_by_name[pt_name]
                else:
                    new_ptid = f"pt_{uuid.uuid4().hex[:10]}"
                    is_act = int(bool(pt.get("is_active", 0)))
                    conn.execute(
                        "INSERT INTO playthroughs(playthrough_id, profile_id, name, created_at, is_active) VALUES(?,?,?,?,?)",
                        (new_ptid, dest_pid, pt_name, str(pt.get("created_at") or now), is_act),
                    )
                    imported_playthroughs += 1
                    if is_act:
                        active_new_ptid = new_ptid
                if first_new_ptid is None:
                    first_new_ptid = new_ptid
                if old_ptid:
                    pt_map[old_ptid] = new_ptid

            if first_new_ptid is None:
                existing_pt = conn.execute(
                    "SELECT playthrough_id FROM playthroughs WHERE profile_id=? ORDER BY created_at LIMIT 1",
                    (dest_pid,),
                ).fetchone()
                if existing_pt:
                    first_new_ptid = existing_pt["playthrough_id"]
                else:
                    first_new_ptid = f"pt_{uuid.uuid4().hex[:10]}"
                    conn.execute(
                        "INSERT INTO playthroughs(playthrough_id, profile_id, name, created_at, is_active) VALUES(?,?,?,?,1)",
                        (first_new_ptid, dest_pid, "Imported", now),
                    )
                    imported_playthroughs += 1
            fallback_ptid = active_new_ptid or first_new_ptid

            sess_map: dict[str, str] = {}
            fallback_sid = None
            for s in src_sessions:
                if not isinstance(s, dict):
                    continue
                old_sid = str(s.get("session_id") or "")
                mapped_ptid = pt_map.get(str(s.get("playthrough_id") or ""), fallback_ptid)
                new_sid = f"sess_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO sessions(session_id, profile_id, playthrough_id, started_at, ended_at) VALUES(?,?,?,?,?)",
                    (new_sid, dest_pid, mapped_ptid, str(s.get("started_at") or now), s.get("ended_at")),
                )
                if fallback_sid is None:
                    fallback_sid = new_sid
                if old_sid:
                    sess_map[old_sid] = new_sid

            if fallback_sid is None:
                fallback_sid = f"sess_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
                    (fallback_sid, dest_pid, fallback_ptid, now),
                )

            existing_profile_uids = {
                r[0] for r in conn.execute("SELECT event_uid FROM events WHERE profile_id=?", (dest_pid,)).fetchall()
            }
            all_global_uids = {
                r[0] for r in conn.execute("SELECT event_uid FROM events").fetchall()
            }
            existing_cids = {
                r[0] for r in conn.execute("SELECT card_id FROM vocabulary").fetchall()
            }
            max_seq = int(
                conn.execute(
                    "SELECT COALESCE(MAX(sequence_in_profile), 0) FROM events WHERE profile_id=?", (dest_pid,)
                ).fetchone()[0]
            )

            uid_map: dict[str, str] = {}
            for ev, ev_seq in zip(events, parsed_ev_seqs):
                old_uid = str(ev.get("event_uid") or "")
                if old_uid and old_uid in existing_profile_uids:
                    uid_map[old_uid] = old_uid
                    continue
                new_uid = old_uid if (old_uid and old_uid not in all_global_uids) else f"ev_{uuid.uuid4().hex[:12]}"
                all_global_uids.add(new_uid)
                existing_profile_uids.add(new_uid)
                if old_uid:
                    uid_map[old_uid] = new_uid

                dest_ptid_ev = pt_map.get(str(ev.get("playthrough_id") or ""), fallback_ptid)
                dest_sid_ev = sess_map.get(str(ev.get("session_id") or ""), fallback_sid)
                max_seq += 1
                seq_val = ev_seq if mode != "merge" else max_seq
                if seq_val <= 0:
                    seq_val = max_seq
                else:
                    max_seq = max(max_seq, seq_val)

                raw_opts = ev.get("choice_options")
                if not isinstance(raw_opts, list):
                    raw_opts_json = ev.get("choice_options_json")
                    if isinstance(raw_opts_json, str) and raw_opts_json.strip():
                        try:
                            parsed_opts = json.loads(raw_opts_json)
                            raw_opts = parsed_opts if isinstance(parsed_opts, list) else []
                        except ValueError:
                            raw_opts = []
                    else:
                        raw_opts = []
                safe_opts = [o for o in raw_opts if isinstance(o, (dict, str))]

                conn.execute(
                    """INSERT INTO events(
                        event_uid, profile_id, playthrough_id, session_id, sequence_in_profile,
                        world_datetime, game_time, voice_path, text_key, role, source_kind,
                        grouping_confidence, scene_group, speaker_ru, speaker_en, speaker_cs,
                        speaker_pl, speaker_address_ephemeral, translations_json, raw_line,
                        interaction_type, speaker_id, speaker_confidence, speaker_origin,
                        dialogue_session_id, choice_node_id, linked_event_uid, choice_options_json
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        new_uid,
                        dest_pid,
                        dest_ptid_ev,
                        dest_sid_ev,
                        seq_val,
                        str(ev.get("world_datetime") or ""),
                        str(ev.get("game_time") or "Игра: н/д"),
                        _normalize_rel_voice_path(ev.get("voice_path")),
                        str(ev.get("text_key") or ""),
                        str(ev.get("role") or "npc"),
                        str(ev.get("source_kind") or "conversation"),
                        str(ev.get("grouping_confidence") or "inferred"),
                        str(ev.get("scene_group") or "world"),
                        str(ev.get("speaker_ru") or ""),
                        str(ev.get("speaker_en") or ""),
                        str(ev.get("speaker_cs") or ""),
                        str(ev.get("speaker_pl") or ""),
                        str(ev.get("speaker_address_ephemeral") or ""),
                        json.dumps(ev.get("translations") or {}, ensure_ascii=False),
                        str(ev.get("raw") or ev.get("raw_line") or ""),
                        str(ev.get("interaction_type") or ""),
                        str(ev.get("speaker_id") or ""),
                        str(ev.get("speaker_confidence") or ""),
                        str(ev.get("speaker_origin") or ""),
                        str(ev.get("dialogue_session_id") or ""),
                        str(ev.get("choice_node_id") or ""),
                        uid_map.get(str(ev.get("linked_event_uid") or ""), str(ev.get("linked_event_uid") or "")),
                        json.dumps(safe_opts, ensure_ascii=False),
                    ),
                )
                imported_events += 1

            from conversation_grouping import _deterministic_group_id

            raw_anchors = manifest.get("group_anchors") if isinstance(manifest.get("group_anchors"), dict) else {}
            gid_map: dict[str, str] = {}
            for old_gid, anc in raw_anchors.items():
                if isinstance(anc, (list, tuple)) and len(anc) == 2:
                    gkind, old_anchor_uid = str(anc[0]), str(anc[1])
                    mapped_anchor_uid = uid_map.get(old_anchor_uid, old_anchor_uid)
                    gid_map[str(old_gid)] = _deterministic_group_id({"event_uid": mapped_anchor_uid}, gkind)

            for ov in (overrides_in if isinstance(overrides_in, list) else []):
                if not isinstance(ov, dict):
                    continue
                oid = f"ov_{uuid.uuid4().hex[:10]}"
                otype = str(ov.get("override_type") or "")
                tkey = str(ov.get("target_key") or "")
                pl = dict(ov.get("payload") if isinstance(ov.get("payload"), dict) else {})
                if otype in ("split", "speaker_fix") and tkey in uid_map:
                    tkey = uid_map[tkey]
                elif otype in ("rename", "merge"):
                    tkey = gid_map.get(tkey, tkey)
                    if otype == "merge" and pl.get("source_group_id"):
                        sgid = str(pl["source_group_id"])
                        pl["source_group_id"] = gid_map.get(sgid, sgid)
                dest_ptid_ov = pt_map.get(str(ov.get("playthrough_id") or ""), fallback_ptid)
                conn.execute(
                    """INSERT INTO group_overrides(
                        override_id, profile_id, playthrough_id, override_type, target_key, payload_json, created_at
                    ) VALUES(?,?,?,?,?,?,?)""",
                    (oid, dest_pid, dest_ptid_ov, otype, tkey, json.dumps(pl, ensure_ascii=False), str(ov.get("created_at") or now)),
                )

            for card, (card_seq, card_ab_start, card_ab_end) in zip(vocab, parsed_vocab_nums):
                raw_cid = str(card.get("card_id") or "")
                cid = raw_cid if (raw_cid and raw_cid not in existing_cids) else f"card_{uuid.uuid4().hex[:12]}"
                existing_cids.add(cid)
                mapped_uid = uid_map.get(str(card.get("event_uid") or ""), str(card.get("event_uid") or ""))
                conn.execute(
                    """INSERT INTO vocabulary(
                        card_id, profile_id, event_uid, sequence_in_profile, text_key,
                        voice_path, selected_text, source_lang, user_translation, note, status,
                        ab_start_s, ab_end_s, translations_json, created_at, updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        cid,
                        dest_pid,
                        mapped_uid,
                        card_seq,
                        str(card.get("text_key") or ""),
                        _normalize_rel_voice_path(card.get("voice_path")),
                        str(card.get("selected_text") or ""),
                        str(card.get("source_lang") or "cs"),
                        str(card.get("user_translation") or ""),
                        str(card.get("note") or ""),
                        str(card.get("status") or "learning"),
                        card_ab_start,
                        card_ab_end,
                        json.dumps(card.get("translations") or {}, ensure_ascii=False),
                        str(card.get("created_at") or now),
                        str(card.get("updated_at") or now),
                    ),
                )
                imported_vocab += 1

            st_row = conn.execute("SELECT active_profile_id FROM app_state WHERE id=1").fetchone()
            if st_row and st_row["active_profile_id"] == dest_pid:
                conn.execute(
                    "UPDATE app_state SET active_playthrough_id=?, active_session_id=? WHERE id=1",
                    (fallback_ptid, fallback_sid),
                )
                self._bump_history_generation(conn)

        # Resolve audio availability on target PC without requiring game process or failing committed import
        detected_game: Path | None = None
        voice_available: list[str] = []
        try:
            detected_game = locate_kcd2_game_dir(game_dir)
            if detected_game is not None:
                st = get_voice_pack_status(detected_game)
                voice_available = [k for k, v in st.items() if v.get("installed")]
        except (ValueError, OSError):
            detected_game = None
            voice_available = []

        return {
            "ok": True,
            "mode": mode,
            "profile_id": dest_pid,
            "imported_playthroughs": imported_playthroughs,
            "imported_events": imported_events,
            "imported_vocab": imported_vocab,
            "detected_game_dir": str(detected_game) if detected_game else None,
            "audio_available_langs": voice_available,
        }


def load_capture_settings(data_dir: Path | None = None) -> dict:
    """Load capture and typography settings with safe defaults."""
    base = data_dir or get_default_data_dir()
    cfg_path = base / "capture_settings.json"
    defaults = {
        "record_ambient": False,
        "subtitle_fallback_enabled": False,
        "audio_preload_on_start": False,
        "audio_pak_index_cache": False,
        "ui_mode": "desktop_overlay",
        "ui_locale": "auto",
        "game_dir": "",
        "list_font_size": 14,
        "conv_newest_first": False,
        "conv_follow_mode": "scroll_top_keep",
        "field_styles": {},
    }
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                defaults["record_ambient"] = bool(raw.get("record_ambient", False))
                defaults["subtitle_fallback_enabled"] = bool(raw.get("subtitle_fallback_enabled", False))
                defaults["audio_preload_on_start"] = bool(raw.get("audio_preload_on_start", False))
                defaults["audio_pak_index_cache"] = bool(raw.get("audio_pak_index_cache", False))
                # Deprecated no-op: preserve only if explicitly present in legacy config.
                if "dedup_ambient" in raw:
                    defaults["dedup_ambient"] = bool(raw["dedup_ambient"])
                defaults["conv_newest_first"] = bool(raw.get("conv_newest_first", False))
                um = str(raw.get("ui_mode") or "desktop_overlay").strip().lower()
                if um in ("classic_scaleform", "desktop_overlay"):
                    defaults["ui_mode"] = um
                defaults["ui_locale"] = str(raw.get("ui_locale") or "auto").strip().lower() or "auto"
                defaults["game_dir"] = str(raw.get("game_dir") or "").strip()
                fm = str(raw.get("conv_follow_mode") or "scroll_top_keep")
                if fm in ("follow_new", "lock_current", "scroll_top_keep"):
                    defaults["conv_follow_mode"] = fm
                if raw.get("list_font_size"):
                    defaults["list_font_size"] = max(12, min(26, int(raw["list_font_size"])))
                if isinstance(raw.get("field_styles"), dict):
                    defaults["field_styles"] = raw["field_styles"]
        except (OSError, ValueError, TypeError):
            pass
    return defaults


def save_capture_settings(settings: dict, data_dir: Path | None = None) -> dict:
    """Atomically save capture and per-field typography settings, preserving unspecified keys."""
    base = data_dir or get_default_data_dir()
    base.mkdir(parents=True, exist_ok=True)
    merged = load_capture_settings(base)
    if "field_styles" in settings and isinstance(settings["field_styles"], dict):
        fs = dict(merged.get("field_styles") or {})
        fs.update(settings["field_styles"])
        merged["field_styles"] = fs
    for k in (
        "record_ambient",
        "subtitle_fallback_enabled",
        "audio_preload_on_start",
        "audio_pak_index_cache",
        "dedup_ambient",
        "list_font_size",
        "conv_newest_first",
        "conv_follow_mode",
        "ui_mode",
        "ui_locale",
        "game_dir",
    ):
        if k in settings:
            merged[k] = settings[k]
    um = str(merged.get("ui_mode") or "desktop_overlay").strip().lower()
    if um not in ("classic_scaleform", "desktop_overlay"):
        um = "desktop_overlay"
    fm = str(merged.get("conv_follow_mode") or "scroll_top_keep")
    if fm not in ("follow_new", "lock_current", "scroll_top_keep"):
        fm = "scroll_top_keep"
    clean = {
        "record_ambient": bool(merged.get("record_ambient", False)),
        "subtitle_fallback_enabled": bool(merged.get("subtitle_fallback_enabled", False)),
        "audio_preload_on_start": bool(merged.get("audio_preload_on_start", False)),
        "audio_pak_index_cache": bool(merged.get("audio_pak_index_cache", False)),
        "ui_mode": um,
        "ui_locale": str(merged.get("ui_locale") or "auto").strip().lower() or "auto",
        "game_dir": str(merged.get("game_dir") or "").strip(),
        "conv_newest_first": bool(merged.get("conv_newest_first", False)),
        "conv_follow_mode": fm,
        "list_font_size": max(12, min(26, int(merged.get("list_font_size") or 14))),
        "field_styles": merged.get("field_styles") if isinstance(merged.get("field_styles"), dict) else {},
    }
    if "dedup_ambient" in merged:
        clean["dedup_ambient"] = bool(merged["dedup_ambient"])
    cfg_path = base / "capture_settings.json"
    tmp = cfg_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, cfg_path)
    return clean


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


def backup_user_database(db_path: Path | None = None, dest_path: Path | None = None) -> dict:
    """Safely back up user SQLite DB (WAL-safe) via sqlite3.Connection.backup() and verify integrity."""
    src_path = Path(db_path) if db_path is not None else (get_default_data_dir() / "journal.db")
    if not src_path.is_file():
        raise FileNotFoundError(f"User database not found: {src_path}")
    if dest_path is None:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        dest_path = src_path.parent / "backups" / f"journal_backup_{stamp}.db"
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(f"{dest_path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        src_conn = sqlite3.connect(str(src_path), timeout=10.0)
        try:
            dst_conn = sqlite3.connect(str(tmp_path), timeout=10.0)
            try:
                src_conn.backup(dst_conn)
                dst_conn.commit()
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
        os.replace(tmp_path, dest_path)

        verify_conn = sqlite3.connect(str(dest_path), timeout=5.0)
        try:
            integrity = verify_conn.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise sqlite3.DatabaseError(f"Backup integrity_check failed: {integrity}")
            prof_cnt = int(verify_conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0])
            ev_cnt = int(verify_conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
        finally:
            verify_conn.close()
        return {
            "backup_path": str(dest_path),
            "integrity": integrity,
            "profiles": prof_cnt,
            "events": ev_cnt,
        }
    finally:
        if tmp_path.is_file():
            try:
                tmp_path.unlink()
            except OSError:
                pass
