"""WAL-safe SQLite database backup with integrity verification."""
from __future__ import annotations

import os
import sqlite3
import time
import uuid
from pathlib import Path

from app_settings import get_default_data_dir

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
