"""SQLite schema creation and migrations for JournalDatabase."""
from __future__ import annotations

import sqlite3
import time
import uuid

SCHEMA_VERSION = 1


class SchemaMixin:
    """Initializes SQLite tables, indexes, and default profile/playthrough/session rows."""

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
            if "category" not in vocab_cols:
                conn.execute("ALTER TABLE vocabulary ADD COLUMN category TEXT NOT NULL DEFAULT ''")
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

