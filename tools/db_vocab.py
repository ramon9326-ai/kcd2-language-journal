"""Personal vocabulary and clipboard formatting mixin for JournalDatabase."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path


class VocabularyMixin:
    """Vocabulary card CRUD, game-triggered upsert, export, and clipboard formatting."""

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
        category: str = "",
    ) -> dict:
        ctx = self.get_active_context()
        pid = profile_id or ("__shared__" if ctx["shared_vocab"] else ctx["profile_id"])
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        cid = f"card_{uuid.uuid4().hex[:12]}"
        cat = str(category or "").strip()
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
                    ab_start_s, ab_end_s, translations_json, voice_path, category, created_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    cid, pid, event_uid, sequence_in_profile, text_key,
                    selected_text, source_lang, user_translation, note, status,
                    ab_start_s, ab_end_s, json.dumps(translations or {}, ensure_ascii=False),
                    vp, cat, now, now,
                ),
            )
        return {"card_id": cid, "profile_id": pid}

    def get_vocabulary_categories(self, profile_id: str | None = None) -> list[str]:
        rows = self.get_vocabulary(profile_id=profile_id)
        cats = {str(r.get("category") or "").strip() for r in rows}
        cats.discard("")
        return sorted(cats, key=str.casefold)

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

