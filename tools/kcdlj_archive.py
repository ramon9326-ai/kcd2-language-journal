"""Portable .kcdlj archive export/import mixin for JournalDatabase."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
import uuid
import zipfile
from pathlib import Path

from app_settings import locate_kcd2_game_dir
from journal_constants import VOICE_LANG_FOLDERS
from steam_voice_packs import get_voice_pack_status

KCDLJ_FORMAT = "kcdlj-v1"
SCHEMA_VERSION = 1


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



class KcdljArchiveMixin:
    """Export and import .kcdlj profile bundles with manifest and choice validation."""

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

