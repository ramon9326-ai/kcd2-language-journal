"""Event batch ingestion pipeline (SpeakLog, subtitle fallbacks, dialog choices)."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

from capture_trace import TRACE_DIR, emit as trace_capture
from journal_store import JournalStore
from profile_db import JournalDatabase

def _safe_atomic_write_text(target: Path, content: str, *, retries: int = 6) -> bool:
    """Atomically write text using a unique temp file and retry on transient Windows locks."""
    import uuid as _uuid

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{_uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        for attempt in range(retries):
            try:
                os.replace(tmp, target)
                return True
            except OSError as exc:
                if attempt + 1 >= retries:
                    print(f"SUPERVISOR_WRITE_WARN path={target} err={exc}", flush=True)
                    return False
                time.sleep(0.02 * (attempt + 1))
    except OSError as exc:
        print(f"SUPERVISOR_WRITE_WARN path={target} err={exc}", flush=True)
        return False
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return False


def _deterministic_event_uid(prefix: str, profile_id: str, playthrough_id: str, raw_line: str) -> str:
    """Derive a stable event_uid so crashed/retried batches deduplicate cleanly via INSERT OR IGNORE."""
    digest = hashlib.sha1(f"{profile_id}|{playthrough_id}|{raw_line}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def flush_event_batch(
    db,
    events: list[dict],
    ctx: dict,
    *,
    link_choices: bool = False,
    label: str = "sfw",
) -> tuple[list[dict], list[dict]]:
    """Commit a batch of events to SQLite, returning (done_events, remaining_on_transient_error)."""
    import sqlite3 as _sqlite3
    import uuid as _uuid

    done: list[dict] = []
    prefix = "ch" if label == "choice" else "ev"
    for idx, ev in enumerate(events):
        if not ev.get("event_uid"):
            raw = str(ev.get("raw") or "")
            if raw:
                ev["event_uid"] = _deterministic_event_uid(prefix, ctx["profile_id"], ctx["playthrough_id"], raw)
            else:
                ev["event_uid"] = f"{prefix}_{_uuid.uuid4().hex[:12]}"
        try:
            receipt = db.append_event(
                ev,
                profile_id=ctx["profile_id"],
                playthrough_id=ctx["playthrough_id"],
                session_id=ctx["session_id"],
            )
            inserted = not isinstance(receipt, dict) or receipt.get("inserted", True)
            if label == "sfw" and TRACE_DIR:
                trace_capture("supervisor", [{
                    "kind": "sqlite_commit" if inserted else "sqlite_replay",
                    "event_uid": ev["event_uid"], "observed_ns": time.perf_counter_ns(),
                }])
            if inserted and link_choices and ev.get("source_kind") == "conversation":
                db.link_pending_choice_to_event(ev["event_uid"], ctx["profile_id"], ctx["playthrough_id"])
            done.append(ev)
        except _sqlite3.IntegrityError:
            db.quarantine_event(ev, ctx["profile_id"], ctx["playthrough_id"], "target_profile_missing")
            done.append(ev)
        except _sqlite3.Error as exc:
            print(
                f"SUPERVISOR_DB_RETRY_DEFERRED label={label} remaining={len(events) - idx} err={exc}",
                flush=True,
            )
            return done, list(events[idx:])
    return done, []


def ingest_voice_batch(cursor, store, db, context, record_ambient, target_langs):
    """Read/stage one batch, then advance the cursor after its durable commit."""
    batch = cursor.poll(context, record_ambient)
    if batch is None:
        return None
    if TRACE_DIR:
        trace_capture("supervisor", [
            {"kind": "supervisor_read", "event_uid": uid, "observed_ns": batch.read_ns,
             "offset": offset, "raw": raw, "session_id": batch.context["session_id"]}
            for uid, offset, raw in zip(batch.uids, batch.offsets, batch.lines) if "SpeakLog:" in raw
        ])
    parse_started = time.perf_counter()
    added = store.ingest_speaklog_lines(
        batch.lines, record_ambient=batch.record_ambient, persist_history=False,
        target_langs=target_langs(batch.context["profile_id"]), capture_uids=batch.uids,
    )
    parse_ms = (time.perf_counter() - parse_started) * 1000
    db_started = time.perf_counter()
    try:
        done, remaining = flush_event_batch(db, added, batch.context, link_choices=True, label="sfw")
    except Exception:
        store.rollback_ingested(added)
        raise
    # Roll back staged, uncommitted rows before append_history can write a
    # complete mirror during its first write.
    store.rollback_ingested(remaining)
    try:
        store.commit_ingested(done)
    except OSError:
        store.rollback_ingested(done)
        store._partial_history = True
        raise
    if not remaining:
        cursor.acknowledge()
    db_ms = (time.perf_counter() - db_started) * 1000
    return done, batch.context, batch.read_ms, parse_ms, db_ms


def ingest_missed_subtitle_fallbacks(
    pending_subs: list[dict],
    store: JournalStore,
    db: JournalDatabase,
    target_langs_fn,
    *,
    now_mono: float | None = None,
    delay_seconds: float = 1.5,
) -> int:
    """Persist NPC/hero subtitle lines missed by SpeakLog after a short grace window."""
    if not pending_subs or not store.game_dir:
        return 0
    now = time.monotonic() if now_mono is None else now_mono
    loc_dir = store.game_dir / "Localization"
    if not loc_dir.is_dir():
        return 0
    added = 0
    still_pending: list[dict] = []
    for item in pending_subs:
        if (now - float(item["mono"])) < delay_seconds:
            still_pending.append(item)
            continue
        ctx = item["ctx"]
        key = item["key"]
        is_pl = bool(item["is_player"])
        spk_resolved = item["spk_resolved"]
        if is_pl:
            # Hero lines are normally captured by SpeakLog; only fallback if really absent
            pass
        # Check if SpeakLog already captured this same key within 15s (never drop real repeats minutes later)
        recent = db.get_events(ctx["profile_id"], ctx["playthrough_id"])[-20:]
        ts_raw = str(item.get("ts") or "")
        world_dt = ts_raw[:19]
        item_dt = None
        try:
            from datetime import datetime as _dt
            item_dt = _dt.strptime(ts_raw[:19], "%Y-%m-%d %H:%M:%S")
            world_dt = item_dt.strftime("%d.%m.%Y %H:%M:%S")
        except ValueError:
            item_dt = None

        def _parse_ev_dt(ev_row: dict):
            try:
                from datetime import datetime as _dt
                return _dt.strptime(str(ev_row.get("world_datetime") or "")[:19], "%d.%m.%Y %H:%M:%S")
            except ValueError:
                return None

        dup_recent = False
        for e in recent:
            if str(e.get("text_key") or "").strip().lower() != key.lower():
                continue
            edt = _parse_ev_dt(e)
            if item_dt is None or edt is None or abs((item_dt - edt).total_seconds()) <= 15.0:
                dup_recent = True
                break
        if dup_recent:
            continue
        langs = target_langs_fn(ctx["profile_id"]) or ("Russian", "Czech", "English")
        translations: dict[str, list[str]] = {}
        for lang in langs:
            idx = store._get_xml_dialog_index(loc_dir, lang)
            vals = idx.get(key)
            if vals:
                translations[lang] = list(vals[:1])
        if not translations:
            continue
        k_low = key.lower()
        is_callout = (not is_pl) and k_low.startswith(("jimb_", "pozd_jimbo_"))
        is_dialogue = k_low.startswith(("ph_j_", "jind_event_pra_", "rozh_")) or "_pra_" in k_low or "_rozh_" in k_low
        if not is_dialogue and not is_callout:
            # Only fallback-capture when an active dialogue/choice happened recently (<= 20s)
            has_recent_dlg = False
            for e in recent[-6:]:
                if e.get("source_kind") not in ("player_choice", "conversation"):
                    continue
                edt = _parse_ev_dt(e)
                if item_dt is None or edt is None or abs((item_dt - edt).total_seconds()) <= 20.0:
                    has_recent_dlg = True
                    break
            if not has_recent_dlg:
                continue
        if isinstance(spk_resolved, dict):
            ru_n = spk_resolved.get("ru") or "NPC"
            en_n = spk_resolved.get("en") or ru_n
            cs_n = spk_resolved.get("cs") or en_n
            pl_n = spk_resolved.get("pl") or en_n
        else:
            ru_n = en_n = cs_n = pl_n = str(spk_resolved or "NPC")
        import hashlib as _hs
        uid = "sub_" + _hs.sha1(f"{ts_raw}|{key}|{en_n}".encode("utf-8", errors="ignore")).hexdigest()[:24]
        ev = {
            "event_uid": uid,
            "world_datetime": world_dt,
            "game_time": "Субтитры (резерв)",
            "voice_path": "",
            "text_key": key,
            "role": "protagonist" if is_pl else "npc",
            "source_kind": "quick_interaction" if is_callout else "conversation",
            "interaction_type": "quick_interaction" if is_callout else "dialogue_speech",
            "grouping_confidence": "inferred",
            "scene_group": "pranyr" if ("_pra_" in k_low or k_low.startswith("ph_j_")) else "world",
            "speaker_id": "hero:henry" if is_pl else f"npc:{en_n.strip().casefold()}",
            "speaker_ru": "Генри (Герой)" if is_pl else f"NPC ({ru_n})",
            "speaker_en": "Henry (Protagonist)" if is_pl else f"NPC ({en_n})",
            "speaker_cs": "Jindřich (Hrdina)" if is_pl else f"NPC ({cs_n})",
            "speaker_pl": "Henryk (Bohater)" if is_pl else f"NPC ({pl_n})",
            "speaker_confidence": "confirmed",
            "speaker_origin": "subtitle_fallback",
            "translations": translations,
        }
        try:
            if db.append_event(ev, profile_id=ctx["profile_id"], playthrough_id=ctx["playthrough_id"], session_id=ctx.get("session_id")):
                added += 1
        except Exception:
            # Retain on transient DB errors (e.g. sqlite3.OperationalError: locked) for next tick retry
            still_pending.append(item)
    pending_subs[:] = still_pending
    return added


def ingest_choice_batch(cursor, store, db, context, target_langs):
    """Read/stage one dialogue-choice batch with generation+offset UIDs, then acknowledge after durable commit."""
    batch = cursor.poll(context, False)
    if batch is None:
        return None
    parsed_choices: list[dict] = []
    for cl, uid in zip(batch.lines, batch.uids):
        try:
            payload = json.loads(cl)
        except (ValueError, TypeError) as exc:
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=invalid_json err={exc}", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_json")
            continue
        if not isinstance(payload, dict):
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=non_dict_payload", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_payload")
            continue
        opts = payload.get("options")
        if not isinstance(opts, list) or not opts:
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=empty_options", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl, "payload": payload},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_options")
            continue
        raw_idx = payload.get("selected_idx")
        if raw_idx is None:
            sel_idx = 0
        elif isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=non_int_selected_idx val={raw_idx!r}", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl, "payload": payload},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_selected_idx")
            continue
        else:
            sel_idx = raw_idx
        if not (0 <= sel_idx < len(opts)):
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=selected_idx_out_of_range idx={sel_idx} n={len(opts)}", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl, "payload": payload},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_selected_idx")
            continue
        ts_raw = str(payload.get("ts") or "")
        world_dt = ts_raw[:19]
        try:
            from datetime import datetime as _dt
            world_dt = _dt.strptime(ts_raw[:19], "%Y-%m-%d %H:%M:%S").strftime("%d.%m.%Y %H:%M:%S")
        except ValueError:
            pass
        tkey, sel_tr, resolved_opts = store.resolve_choice_options(
            [str(o) for o in opts],
            sel_idx,
            game_lang_xml=None,
            target_langs=target_langs(batch.context["profile_id"]),
        )
        ch_status = str(payload.get("status") or "").strip().lower()
        is_confirmed = payload.get("confirmed") is True or ch_status == "confirmed"
        if ch_status == "cancelled":
            ch_conf = "cancelled"
        elif is_confirmed:
            ch_conf = "confirmed"
        else:
            ch_conf = "uncertain"
        parsed_choices.append({
            "event_uid": uid,
            "world_datetime": world_dt,
            "game_time": "Выбор диалога",
            "voice_path": "",
            "text_key": tkey,
            "role": "protagonist",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "grouping_confidence": ch_conf,
            "scene_group": "world",
            "speaker_ru": "Генри (Выбор)",
            "speaker_en": "Henry (Choice)",
            "speaker_cs": "Jindřich (Volba)",
            "speaker_pl": "Henryk (Wybór)",
            "speaker_id": "hero:henry",
            "speaker_confidence": "confirmed",
            "speaker_origin": "ui_dialog_choice",
            "translations": sel_tr,
            "choice_options": resolved_opts,
            "raw": cl,
        })
    done, remaining = flush_event_batch(db, parsed_choices, batch.context, link_choices=False, label="choice")
    if not remaining:
        cursor.acknowledge()
    return done, remaining, batch.context
