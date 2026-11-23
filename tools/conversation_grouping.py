"""Shared, deterministic event grouping and speaker-identity helpers for KCD2 Language Journal.

Computes conversation groups across Desktop, JournalStore, SQLite, and in-game UI.
Supports confirmed dialogue IDs when available, conservative session-scoped fallback,
quick interactions (Ctrl), multi-NPC ambient scenes, and persistent GroupOverride edits.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import re


def event_datetime(ev: dict) -> datetime | None:
    try:
        return datetime.strptime(str(ev.get("world_datetime") or "").strip(), "%d.%m.%Y %H:%M:%S")
    except (ValueError, TypeError):
        return None


def _voice_subfolder(voice_path: str | None) -> str:
    vp = str(voice_path or "").strip().replace("\\", "/")
    if not vp:
        return ""
    parts = [p for p in vp.split("/") if p]
    # e.g. Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/<file> -> len >= 6
    if len(parts) >= 6:
        return "/".join(parts[:-1]).casefold()
    return ""


def _short_label(speaker: str) -> str:
    s = str(speaker or "").strip()
    if not s:
        return ""
    for pfx in ("Собеседник (", "NPC (", "Speaker ("):
        if s.startswith(pfx) and s.endswith(")"):
            s = s[len(pfx):-1].strip()
    s = re.sub(r"\s*\((?:NPC|Герой|Hero)\)\s*$", "", s, flags=re.I).strip()
    return s


def npc_identity(ev: dict) -> str:
    """Best-effort NPC identity; never use protagonist names or anonymous handles."""
    if ev.get("role") == "protagonist":
        return ""
    sid = str(ev.get("speaker_id") or "").strip()
    if sid.startswith("npc:") and len(sid) > 4:
        return sid[4:].casefold()
    speaker = str(ev.get("speaker_ru") or ev.get("speaker_en") or "").strip()
    if not speaker or speaker.casefold().startswith(("мир /", "world /", "генри", "henry", "неизвестный", "unknown")):
        return ""
    if re.fullmatch(r"(?:NPC|Speaker|Собеседник)\s*(?:#[0-9a-f]+|\((?:event|unknown|0x[0-9a-f]+)\))?", speaker, re.I):
        return ""
    names = re.findall(r"\(([^()]+)\)", speaker)
    for name in names:
        nm = name.strip().casefold()
        if nm not in {"npc", "герой", "hero", "фон", "ambient", "event", "unknown"} and not nm.startswith("0x"):
            return nm
    stripped = re.sub(r"\s*\((?:NPC|Герой|Hero)\)\s*$", "", speaker, flags=re.I).strip().casefold()
    if stripped in {"", "npc", "собеседник", "speaker", "unknown", "неизвестный"}:
        return ""
    return stripped


def _event_group_kind(ev: dict) -> str:
    vp = str(ev.get("voice_path") or "").lower()
    tk = str(ev.get("text_key") or "").lower()
    is_rozh = "_rozh_" in vp or "_rozh_" in tk or tk.startswith("rozh_")
    if not is_rozh and any(tok in vp for tok in ("random_events", "hlasatel", "/crowd/", "/chatter/")):
        return "ambient"
    itype = str(ev.get("interaction_type") or "").strip()
    sk = str(ev.get("source_kind") or "").strip()
    if itype == "quick_interaction" or sk == "quick_interaction":
        return "quick_interaction"
    if itype in {"ambient_speech", "ambient_scene"} or sk == "ambient_npc":
        return "ambient"
    if itype in {"dialogue_speech", "player_choice"} or sk in {"conversation", "player_choice"}:
        return "dialogue"
    if is_rozh:
        return "dialogue"
    return "other"


def can_join(group: dict, ev: dict, when: datetime | None, max_gap_seconds: float = 1800.0) -> bool:
    """Same session, compatible kind/scene/NPC (or confirmed shared scene/address), within idle window."""
    cur_pid = str(ev.get("profile_id") or "")
    old_pid = str(group.get("_profile_id") or "")
    if cur_pid and old_pid and cur_pid != old_pid:
        return False

    cur_ptid = str(ev.get("playthrough_id") or "")
    old_ptid = str(group.get("_playthrough_id") or "")
    if cur_ptid and old_ptid and cur_ptid != old_ptid:
        return False

    cur_sid = str(ev.get("session_id") or "")
    old_sid = str(group.get("_session_id") or "")
    if cur_sid and old_sid and cur_sid != old_sid:
        return False

    last_dt = group.get("_last_dt")
    delta: float | None = None
    if when is not None and last_dt is not None:
        delta = (when - last_dt).total_seconds()
        if delta < 0 or delta > max_gap_seconds:
            return False

    cur_dsid = str(ev.get("dialogue_session_id") or "").strip()
    old_dsid = str(group.get("_dialogue_session_id") or "").strip()
    if cur_dsid and old_dsid:
        return cur_dsid == old_dsid

    # Linked player_choice -> spoken_line always belong in the same conversation
    linked = str(ev.get("linked_event_uid") or "").strip()
    if linked and linked in (group.get("_uids") or set()):
        return True

    sc = str(ev.get("scene_group") or "world")
    g_sc = str(group.get("scene_group") or "world")
    if sc != g_sc:
        last_ev = group["events"][-1] if group.get("events") else None
        is_choice_pair = bool(last_ev and (last_ev.get("source_kind") == "player_choice" or ev.get("source_kind") == "player_choice"))
        prefix_ok = (len(g_sc) >= 4 and sc.startswith(g_sc)) or (len(sc) >= 4 and g_sc.startswith(sc))
        if not (prefix_ok or (is_choice_pair and (sc == "world" or g_sc == "world"))):
            return False

    npc = npc_identity(ev)
    known_npcs = group.get("_npc_keys") or set()
    if npc and known_npcs and npc not in known_npcs:
        # Allow multi-NPC dialogue in the same confirmed entity address or tight deep-subfolder scene
        addr = str(ev.get("speaker_address_ephemeral") or "").strip()
        same_addr = bool(addr and addr in (group.get("_npc_addrs") or set()))
        subf = _voice_subfolder(ev.get("voice_path"))
        same_deep_subf = bool(subf and subf in (group.get("_subfolders") or set()) and (delta is None or delta <= 120.0))
        if not (same_addr or same_deep_subf):
            return False
    return True


def update_group(group: dict, ev: dict, when: datetime | None) -> None:
    if when is not None:
        group["_last_dt"] = when
    for k, gk in (("profile_id", "_profile_id"), ("playthrough_id", "_playthrough_id"), ("session_id", "_session_id"), ("dialogue_session_id", "_dialogue_session_id")):
        if ev.get(k) and not group.get(gk):
            group[gk] = ev[k]
    npc = npc_identity(ev)
    if npc:
        group.setdefault("_npc_keys", set()).add(npc)
    addr = str(ev.get("speaker_address_ephemeral") or "").strip()
    if addr and ev.get("role") != "protagonist":
        group.setdefault("_npc_addrs", set()).add(addr)
    subf = _voice_subfolder(ev.get("voice_path"))
    if subf:
        group.setdefault("_subfolders", set()).add(subf)
    uid = str(ev.get("event_uid") or "").strip()
    if uid:
        group.setdefault("_uids", set()).add(uid)


def _deterministic_group_id(ev: dict, kind: str) -> str:
    """Stable group ID anchored on kind + first event_uid so it survives profile/session remapping."""
    uid = str(ev.get("event_uid") or "")
    if uid:
        raw = f"{kind}|{uid}".encode("utf-8", errors="ignore")
    else:
        pid = str(ev.get("profile_id") or "default")
        ptid = str(ev.get("playthrough_id") or "pt")
        sid = str(ev.get("session_id") or "sess")
        seq = str(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or "0")
        raw = f"{pid}|{ptid}|{sid}|{kind}|{seq}".encode("utf-8", errors="ignore")
    return f"grp_{hashlib.sha1(raw).hexdigest()[:12]}"


def _format_group_title(group: dict, kind: str, custom_title: str = "") -> str:
    if custom_title:
        return custom_title
    npcs: list[str] = []
    seen: set[str] = set()
    for p in group.get("participants", []):
        if not p or p.startswith(("Генри", "Henry", "Мир /", "World /")):
            continue
        short = _short_label(p)
        if short and short.casefold() not in seen:
            seen.add(short.casefold())
            npcs.append(short)
    sc = str(group.get("scene_group") or "world")
    if kind == "quick_interaction":
        if npcs:
            return f"Быстрое взаимодействие: {', '.join(npcs[:2])}"
        return f"Быстрое взаимодействие ({sc})"
    if kind == "ambient_scene":
        if npcs:
            return f"Фоновая сценка: {', '.join(npcs[:3])}"
        return f"Фоновая сценка ({sc})"
    if len(npcs) >= 2:
        return f"Диалог: {', '.join(npcs[:3])}"
    if len(npcs) == 1:
        return f"Диалог с {npcs[0]}"
    return f"Диалог ({sc})"


def build_conversation_groups(
    events: list[dict],
    overrides: list[dict] | None = None,
    max_gap_seconds: float = 1800.0,
) -> list[dict]:
    """Build deterministic conversation, quick-interaction, and ambient-scene groups.

    Applies persistent GroupOverride records (split, merge, rename) without mutating raw events.
    """
    ordered = sorted(
        events,
        key=lambda e: int(e.get("sequence_in_profile") or e.get("sequence_in_log") or 0),
    )

    split_at_uids: set[str] = set()
    merge_pairs: list[tuple[str, str]] = []
    rename_map: dict[str, str] = {}
    for ov in overrides or []:
        otype = str(ov.get("override_type") or "")
        tkey = str(ov.get("target_key") or "")
        payload = ov.get("payload") if isinstance(ov.get("payload"), dict) else {}
        if otype == "split" and tkey:
            split_at_uids.add(tkey)
        elif otype == "merge" and tkey and payload.get("source_group_id"):
            merge_pairs.append((tkey, str(payload["source_group_id"])))
        elif otype == "rename" and tkey and payload.get("title"):
            rename_map[tkey] = str(payload["title"])

    def _group_stream(stream: list[dict], kind: str, gap: float) -> list[dict]:
        out: list[dict] = []
        for ev in stream:
            when = event_datetime(ev)
            ev_uid = str(ev.get("event_uid") or "")
            force_split = bool(ev_uid and ev_uid in split_at_uids)
            target_g: dict | None = None
            if not force_split:
                for g in reversed(out):
                    if can_join(g, ev, when, max_gap_seconds=gap):
                        target_g = g
                        break
            if target_g is None:
                gid = _deterministic_group_id(ev, kind)
                seq_val = int(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or 0)
                target_g = {
                    "conversation_id": gid,
                    "conversation_group_id": gid,
                    "group_kind": kind,
                    "interaction_type": "dialogue_speech" if kind == "dialogue" else kind,
                    "scene_group": ev.get("scene_group") or "world",
                    "grouping_confidence": "confirmed" if ev.get("dialogue_session_id") else "inferred",
                    "started_at": ev.get("world_datetime", ""),
                    "events": [ev],
                    "event_sequences": [seq_val],
                    "event_uids": [ev_uid] if ev_uid else [],
                    "participants": [ev.get("speaker_ru", "")] if ev.get("speaker_ru") else [],
                    "participants_ephemeral": [ev["speaker_address_ephemeral"]] if ev.get("speaker_address_ephemeral") else [],
                    "has_hero": ev.get("role") == "protagonist",
                }
                update_group(target_g, ev, when)
                out.append(target_g)
            else:
                target_g["events"].append(ev)
                seq_val = int(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or 0)
                target_g["event_sequences"].append(seq_val)
                if ev_uid:
                    target_g["event_uids"].append(ev_uid)
                if ev.get("role") == "protagonist":
                    target_g["has_hero"] = True
                spk = ev.get("speaker_ru", "")
                if spk and spk not in target_g["participants"]:
                    target_g["participants"].append(spk)
                addr = ev.get("speaker_address_ephemeral")
                if addr and addr not in target_g["participants_ephemeral"]:
                    target_g["participants_ephemeral"].append(addr)
                update_group(target_g, ev, when)
        return out

    dialogue_evs: list[dict] = []
    quick_evs: list[dict] = []
    ambient_evs: list[dict] = []
    for ev in ordered:
        k = _event_group_kind(ev)
        if k == "dialogue":
            dialogue_evs.append(ev)
        elif k == "quick_interaction":
            quick_evs.append(ev)
        elif k == "ambient":
            ambient_evs.append(ev)

    groups = _group_stream(dialogue_evs, "dialogue", max_gap_seconds)
    groups.extend(_group_stream(quick_evs, "quick_interaction", min(max_gap_seconds, 180.0)))

    # Ambient scenes: only keep groups with >= 2 distinct NPC speakers within 45s
    raw_amb = _group_stream(ambient_evs, "ambient_scene", 45.0)
    for ag in raw_amb:
        distinct_speakers = {
            (str(e.get("speaker_address_ephemeral") or "").strip() or npc_identity(e))
            for e in ag["events"]
        } - {""}
        if len(distinct_speakers) >= 2 and len(ag["events"]) >= 2:
            groups.append(ag)

    # Apply manual merges
    by_id = {g["conversation_group_id"]: g for g in groups}
    for target_id, source_id in merge_pairs:
        tg = by_id.get(target_id)
        sg = by_id.get(source_id)
        if tg and sg and tg is not sg:
            tg["events"].extend(sg["events"])
            tg["events"].sort(key=lambda e: int(e.get("sequence_in_profile") or e.get("sequence_in_log") or 0))
            tg["event_sequences"] = [int(e.get("sequence_in_profile") or e.get("sequence_in_log") or 0) for e in tg["events"]]
            tg["event_uids"] = [str(e.get("event_uid") or "") for e in tg["events"] if e.get("event_uid")]
            tg["has_hero"] = tg["has_hero"] or sg["has_hero"]
            for spk in sg["participants"]:
                if spk not in tg["participants"]:
                    tg["participants"].append(spk)
            for addr in sg["participants_ephemeral"]:
                if addr not in tg["participants_ephemeral"]:
                    tg["participants_ephemeral"].append(addr)
            tg["grouping_confidence"] = "confirmed"
            groups.remove(sg)
            by_id.pop(source_id, None)

    groups.sort(key=lambda g: g["event_sequences"][0] if g["event_sequences"] else 0)
    for g in groups:
        for priv in ("_last_dt", "_profile_id", "_playthrough_id", "_session_id", "_dialogue_session_id", "_npc_keys", "_npc_addrs", "_subfolders", "_uids"):
            g.pop(priv, None)
        gid = g["conversation_group_id"]
        g["title"] = _format_group_title(g, g["group_kind"], custom_title=rename_map.get(gid, ""))
    return groups
