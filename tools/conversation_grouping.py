"""Shared, deterministic event grouping and speaker-identity helpers for KCD2 Language Journal.

Computes conversation groups across Desktop, JournalStore, SQLite, and in-game UI.
Supports confirmed dialogue IDs when available, conservative session-scoped fallback,
quick interactions (Ctrl), multi-NPC ambient scenes, and persistent GroupOverride edits.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import re

_RE_ROLE_SUFFIX = re.compile(r"\s*\((?:NPC|Герой|Hero)\)\s*$", re.I)
_RE_ANON_SPEAKER = re.compile(
    r"(?:NPC|Speaker|Собеседник)\s*(?:#[0-9a-f]+|\((?:event|unknown|0x[0-9a-f]+)\))?",
    re.I,
)
_RE_PARENS = re.compile(r"\(([^()]+)\)")
_RE_CYRILLIC = re.compile(r"[А-Яа-яЁё]")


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
    s = _RE_ROLE_SUFFIX.sub("", s).strip()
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
    if _RE_ANON_SPEAKER.fullmatch(speaker):
        return ""
    names = _RE_PARENS.findall(speaker)
    for name in names:
        nm = name.strip().casefold()
        if nm not in {"npc", "герой", "hero", "фон", "ambient", "event", "unknown"} and not nm.startswith("0x"):
            return nm
    stripped = _RE_ROLE_SUFFIX.sub("", speaker).strip().casefold()
    if stripped in {"", "npc", "собеседник", "speaker", "unknown", "неизвестный"}:
        return ""
    return stripped


def character_id(ev: dict) -> str:
    """Character key for UI buckets, independent of localized display names."""
    if ev.get("role") in {"protagonist", "ambient"}:
        return ""
    speaker_id = str(ev.get("speaker_id") or "").strip().casefold()
    kind, _, identity = speaker_id.partition(":")
    return speaker_id if kind in {"npc", "user"} and identity else ""


def localized_character_names(events) -> dict[str, str]:
    """Recover an unambiguous Russian label for a known character in this history."""
    names: dict[str, str] = {}
    conflicts = set()
    for ev in events:
        key = character_id(ev)
        label = _short_label(ev.get("speaker_ru"))
        if not key or not _RE_CYRILLIC.search(label) or label.casefold().startswith(("мир /", "неизвестный")):
            continue
        old = names.setdefault(key, label)
        if old.casefold() != label.casefold():
            conflicts.add(key)
    return {key: name for key, name in names.items() if key not in conflicts}


def conversation_character(group: dict, names: dict[str, str]) -> tuple[str, str] | None:
    """Use the known identity for a single-character group; keep multi-NPC titles."""
    speakers = {character_id(ev): ev for ev in group.get("events", []) if character_id(ev)}
    if len(speakers) != 1:
        return None
    key, ev = next(iter(speakers.items()))
    return key, names.get(key) or _short_label(ev.get("speaker_ru")) or key.split(":", 1)[1]


def _event_group_kind(ev: dict) -> str:
    vp = str(ev.get("voice_path") or "").lower()
    tk = str(ev.get("text_key") or "").lower()
    if tk.startswith(("hlas_", "ph_k_")) or "hlasatel" in vp:
        return "ambient"
    itype = str(ev.get("interaction_type") or "").strip()
    sk = str(ev.get("source_kind") or "").strip()
    if itype == "quick_interaction" or sk == "quick_interaction":
        return "quick_interaction"
    is_rozh = (
        "_rozh_" in vp
        or "_rozh_" in tk
        or tk.startswith(("rozh_", "jimb_", "pozd_jimbo_", "gree_", "pozd_henry_", "ph_j_"))
        or "/pranyr/" in vp
        or "pozdravy_na_zacatku_dialogu" in vp
        or "greeting_npc" in vp
    )
    if not is_rozh and any(tok in vp for tok in ("random_events", "hlasatel", "/crowd/", "/chatter/")):
        return "ambient"
    if itype in {"ambient_speech", "ambient_scene"} or sk == "ambient_npc":
        return "ambient"
    if sk == "hero_self" or itype == "hero_monologue" or (ev.get("role") == "protagonist" and "lore_dialog" in vp):
        return "hero_self"
    if itype in {"dialogue_speech", "player_choice"} or sk in {"conversation", "player_choice"}:
        return "dialogue"
    if is_rozh:
        return "dialogue"
    return "other"


def _is_exit_choice(ev: dict) -> bool:
    if ev.get("source_kind") != "player_choice" and ev.get("interaction_type") != "player_choice":
        return False
    tk = str(ev.get("text_key") or "").strip().lower()
    ru_raw = (ev.get("translations") or {}).get("Russian", [""])
    ru = str(ru_raw[0] if isinstance(ru_raw, list) and ru_raw else "").strip().lower()
    return tk == "ui_end_topic" or ru in {"закончить разговор", "уйти"} or ru.endswith("(уйти)")


def _build_ev_meta(ev: dict, when: datetime | None) -> dict:
    """Precompute per-event fields once before scanning candidate groups."""
    vp = ev.get("voice_path")
    vpl = str(vp or "").lower()
    tkl = str(ev.get("text_key") or "").lower()
    is_ev_choice = (ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice")
    return {
        "when": when,
        "pid": str(ev.get("profile_id") or ""),
        "ptid": str(ev.get("playthrough_id") or ""),
        "sid": str(ev.get("session_id") or ""),
        "dsid": str(ev.get("dialogue_session_id") or "").strip(),
        "linked": str(ev.get("linked_event_uid") or "").strip(),
        "uid": str(ev.get("event_uid") or "").strip(),
        "npc": npc_identity(ev),
        "ev_kind": _event_group_kind(ev),
        "is_ev_choice": is_ev_choice,
        "linked_npc": str(ev.get("_linked_npc") or "") if is_ev_choice else "",
        "is_exit_choice": _is_exit_choice(ev) if is_ev_choice else False,
        "ch_sig": _choice_sig(ev) if is_ev_choice else "",
        "is_greeting": ("pozdravy_na_zacatku_dialogu" in vpl or "greeting_npc" in vpl or tkl.startswith("gree_")),
        "addr": str(ev.get("speaker_address_ephemeral") or "").strip(),
        "sc": str(ev.get("scene_group") or "world"),
        "subf": _voice_subfolder(vp),
        "is_protagonist": ev.get("role") == "protagonist",
    }


def _can_join_meta(group: dict, ev: dict, m: dict, max_gap_seconds: float = 1800.0) -> bool:
    """Fast-path of can_join using precomputed per-event metadata."""
    cur_pid = m["pid"]
    old_pid = str(group.get("_profile_id") or "")
    if cur_pid and old_pid and cur_pid != old_pid:
        return False

    cur_ptid = m["ptid"]
    old_ptid = str(group.get("_playthrough_id") or "")
    if cur_ptid and old_ptid and cur_ptid != old_ptid:
        return False

    cur_sid = m["sid"]
    old_sid = str(group.get("_session_id") or "")
    if cur_sid and old_sid and cur_sid != old_sid:
        return False

    when = m["when"]
    last_dt = group.get("_last_dt")
    delta: float | None = None
    if when is not None and last_dt is not None:
        delta = (when - last_dt).total_seconds()
        if delta < 0 or delta > max_gap_seconds:
            return False

    cur_dsid = m["dsid"]
    old_dsid = str(group.get("_dialogue_session_id") or "").strip()
    if cur_dsid and old_dsid:
        return cur_dsid == old_dsid

    npc = m["npc"]
    known_npcs = group.get("_npc_keys") or set()
    linked = m["linked"]
    ev_uid = m["uid"]
    if linked and linked in (group.get("_uids") or set()):
        if not (npc and known_npcs and npc not in known_npcs):
            return True
    if ev_uid and ev_uid in (group.get("_linked_uids") or set()):
        if not (npc and known_npcs and npc not in known_npcs):
            return True
    if m["ev_kind"] == "hero_self":
        if group.get("kind") != "hero_self" and not all(
            _event_group_kind(e) == "hero_self"
            for e in (group.get("events") or [])
        ):
            return False
    if group.get("_ended_by_choice"):
        if m["is_ev_choice"]:
            return False
        if delta is None or delta > 15.0:
            return False
    is_ev_choice = m["is_ev_choice"]
    if is_ev_choice:
        if not group.get("has_hero") and group.get("group_kind") != "quick_interaction":
            if not (group.get("group_kind") == "dialogue" and delta is not None and delta <= 60.0):
                return False
        linked_npc = m["linked_npc"]
        if linked_npc and known_npcs and linked_npc not in known_npcs:
            return False
        if group.get("group_kind") == "dialogue" and delta is not None and delta > 45.0:
            if not m["is_exit_choice"] and not (linked_npc and linked_npc in known_npcs):
                return False
        ch_sig = m["ch_sig"]
        if ch_sig and ch_sig in (group.get("_choice_sigs") or set()) and (delta is None or delta >= 5.0):
            return False
    if (
        m["is_greeting"]
        and len(group.get("events") or []) >= 2
        and (delta is None or delta >= 15.0)
    ):
        return False

    addr = m["addr"]
    same_addr = bool(addr and addr in (group.get("_npc_addrs") or set()))

    sc = m["sc"]
    g_sc = str(group.get("scene_group") or "world")
    if sc != g_sc and not (is_ev_choice and sc == "world"):
        last_ev = group["events"][-1] if group.get("events") else None
        is_choice_lead = bool(
            last_ev
            and (last_ev.get("source_kind") == "player_choice" or last_ev.get("interaction_type") == "player_choice")
            and g_sc == "world"
        )
        prefix_ok = (len(g_sc) >= 4 and sc.startswith(g_sc)) or (len(sc) >= 4 and g_sc.startswith(sc))
        same_dialogue_npc = bool(
            group.get("group_kind") == "dialogue"
            and (
                (npc and npc in known_npcs)
                or same_addr
                or (
                    known_npcs
                    and m["is_protagonist"]
                    and (delta is None or delta <= 120.0)
                )
            )
        )
        if not (prefix_ok or is_choice_lead or same_dialogue_npc):
            return False

    if npc and known_npcs and npc not in known_npcs:
        subf = m["subf"]
        same_deep_subf = bool(
            group.get("group_kind") != "quick_interaction"
            and subf
            and subf in (group.get("_subfolders") or set())
            and (delta is None or delta <= 120.0)
        )
        if not (same_addr or same_deep_subf):
            return False
    return True


def can_join(group: dict, ev: dict, when: datetime | None, max_gap_seconds: float = 1800.0) -> bool:
    """Same session, compatible kind/scene/NPC (or confirmed shared scene/address), within idle window."""
    return _can_join_meta(group, ev, _build_ev_meta(ev, when), max_gap_seconds=max_gap_seconds)


def _choice_sig(ev: dict) -> str:
    tk = str(ev.get("text_key") or "").strip()
    if tk and not tk.startswith("key_ambiguous"):
        return f"k:{tk}"
    tr = ev.get("translations") or {}
    vals = tr.get("Russian") or tr.get("English") or []
    txt = vals[0] if isinstance(vals, list) and vals else ""
    return f"t:{' '.join(str(txt).split()).casefold()}" if txt else ""


def update_group(group: dict, ev: dict, when: datetime | None) -> None:
    if when is not None:
        group["_last_dt"] = when
    for k, gk in (("profile_id", "_profile_id"), ("playthrough_id", "_playthrough_id"), ("session_id", "_session_id"), ("dialogue_session_id", "_dialogue_session_id")):
        if ev.get(k) and not group.get(gk):
            group[gk] = ev[k]
    if str(group.get("scene_group") or "world") == "world" and str(ev.get("scene_group") or "world") != "world":
        group["scene_group"] = ev["scene_group"]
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
    linked = str(ev.get("linked_event_uid") or "").strip()
    if linked:
        group.setdefault("_linked_uids", set()).add(linked)
    if ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice":
        group["_ended_by_choice"] = _is_exit_choice(ev)
        ch_sig = _choice_sig(ev)
        if ch_sig:
            group.setdefault("_choice_sigs", set()).add(ch_sig)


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


_SCENE_GROUP_RU = {
    "legacy_of_the_forge": "Наследие кузницы",
    "dlc2_lore_dialogy": "Наследие кузницы",
    "pocestny": "Путник",
    "world": "Мир",
    "minihry": "Мини-игры",
    "reakce_na_stav_hrace": "Реакции",
    "open_world": "Открытый мир",
    "pozdravy_na_zacatku_dialogu": "Приветствие",
}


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
    raw_sc = str(group.get("scene_group") or "world")
    sc = _SCENE_GROUP_RU.get(raw_sc.casefold(), raw_sc)
    if kind == "hero_self":
        return f"Мысли Генри ({sc})"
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
        key=lambda e: (
            event_datetime(e) or datetime.max,
            0 if (e.get("interaction_type") == "player_choice" or e.get("source_kind") == "player_choice") else 1,
            int(e.get("sequence_in_profile") or e.get("sequence_in_log") or 0),
        ),
    )
    choice_linked_npc: dict[str, str] = {}
    for _e in ordered:
        _luid = str(_e.get("linked_event_uid") or "").strip()
        _lnpc = npc_identity(_e)
        if _luid and _lnpc:
            choice_linked_npc[_luid] = _lnpc
    for idx, _e in enumerate(ordered):
        if _e.get("interaction_type") != "player_choice" and _e.get("source_kind") != "player_choice":
            continue
        _uid = str(_e.get("event_uid") or "").strip()
        if _uid and _uid in choice_linked_npc:
            _e["_linked_npc"] = choice_linked_npc[_uid]
            continue
        # Look ahead <= 15s in the same session for the NPC who responds to this choice
        _dt0 = event_datetime(_e)
        _sid0 = str(_e.get("session_id") or "")
        for _nxt in ordered[idx + 1:]:
            _nxt_tk = str(_nxt.get("text_key") or "").lower()
            _nxt_sk = str(_nxt.get("source_kind") or "")
            _nxt_it = str(_nxt.get("interaction_type") or "")
            if _nxt_sk == "quick_interaction" or _nxt_it == "quick_interaction" or _nxt_tk.startswith(("ui_zjednodus_", "ui_oprava_", "ui_nakupovan_", "ui_ovladani_")):
                continue
            if _nxt_it == "player_choice" or _nxt_sk == "player_choice":
                break
            if _sid0 and _nxt.get("session_id") and _sid0 != _nxt.get("session_id"):
                continue
            _dt1 = event_datetime(_nxt)
            if _dt0 is not None and _dt1 is not None and (_dt1 - _dt0).total_seconds() > 15.0:
                break
            _nnpc = npc_identity(_nxt)
            if _nnpc:
                _e["_linked_npc"] = _nnpc
                break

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
            ev_meta = _build_ev_meta(ev, when)
            ev_uid = ev_meta["uid"]
            force_split = bool(ev_uid and ev_uid in split_at_uids)
            target_g: dict | None = None
            if not force_split:
                for g in reversed(out):
                    if _can_join_meta(g, ev, ev_meta, max_gap_seconds=gap):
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
    hero_self_evs: list[dict] = []
    quick_evs: list[dict] = []
    ambient_evs: list[dict] = []
    for ev in ordered:
        k = _event_group_kind(ev)
        is_quick_choice = (
            (ev.get("interaction_type") == "player_choice" or ev.get("source_kind") == "player_choice")
            and str(ev.get("text_key") or "").lower().startswith(("ui_zjednodus_", "ui_oprava_", "ui_nakupovan_", "ui_ovladani_"))
        )
        if is_quick_choice:
            quick_evs.append(ev)
        elif k == "dialogue":
            dialogue_evs.append(ev)
        elif k == "hero_self":
            hero_self_evs.append(ev)
        elif k == "quick_interaction":
            quick_evs.append(ev)
        elif k == "ambient":
            ambient_evs.append(ev)

    groups = _group_stream(dialogue_evs, "dialogue", max_gap_seconds)
    groups.extend(_group_stream(hero_self_evs, "hero_self", 60.0))
    # Short non-_rozh_ NPC barks (or service-only choices like "(Торговать)") belong in quick_interaction
    for dg in groups:
        evs_dg = dg.get("events") or []
        if len(evs_dg) <= 4:
            has_rozh = any(
                "_rozh_" in str(e.get("voice_path") or "").lower()
                or "_rozh_" in str(e.get("text_key") or "").lower()
                or str(e.get("text_key") or "").lower().startswith("rozh_")
                for e in evs_dg
            )
            choices_dg = [e for e in evs_dg if e.get("interaction_type") == "player_choice" or e.get("source_kind") == "player_choice"]
            service_only_choices = bool(choices_dg) and all(
                "(торговать)" in str((e.get("translations") or {}).get("Russian", [""])[0]).lower()
                or "(trade)" in str((e.get("translations") or {}).get("English", [""])[0]).lower()
                or str(e.get("text_key") or "").lower().startswith(("ui_zjednodus_", "ui_oprava_", "ui_nakupovan_"))
                for e in choices_dg
            )
            is_short_bark = any(
                str(e.get("text_key") or "").lower().startswith(("refu_", "pozd_", "rozl_", "zaka_", "menh_menhart_z_"))
                for e in evs_dg
            )
            if not has_rozh and (service_only_choices or (not dg.get("has_hero") and is_short_bark)):
                dg["group_kind"] = "quick_interaction"
                dg["interaction_type"] = "quick_interaction"
    quick_groups = _group_stream(quick_evs, "quick_interaction", min(max_gap_seconds, 180.0))
    # Attach pre-dialogue NPC callouts (e.g. pozd_*/jimb_*) to a subsequent dialogue with the same NPC
    remaining_quick: list[dict] = []
    for qg in quick_groups:
        q_evs = qg.get("events") or []
        q_npcs = {npc_identity(e) for e in q_evs if npc_identity(e)}
        q_sid = str(qg.get("_session_id") or "")
        q_last_dt = qg.get("_last_dt")
        is_callout_group = len(q_npcs) == 1 and not qg.get("has_hero") and any(
            str(e.get("text_key") or "").lower().startswith(("pozd_", "jimb_"))
            for e in q_evs
        )
        merged_into_dlg = False
        if is_callout_group and q_last_dt is not None:
            q_npc = next(iter(q_npcs))
            for dg in groups:
                if dg.get("group_kind") != "dialogue":
                    continue
                if q_sid and dg.get("_session_id") and q_sid != dg.get("_session_id"):
                    continue
                if q_npc not in (dg.get("_npc_keys") or set()):
                    continue
                dg_first_dt = event_datetime(dg["events"][0]) if dg.get("events") else None
                if dg_first_dt is not None and 0.0 <= (dg_first_dt - q_last_dt).total_seconds() <= 180.0:
                    dg["events"] = list(q_evs) + list(dg["events"])
                    dg["event_sequences"] = [int(e.get("sequence_in_profile") or e.get("sequence_in_log") or 0) for e in dg["events"]]
                    dg["event_uids"] = [str(e.get("event_uid") or "") for e in dg["events"] if e.get("event_uid")]
                    merged_into_dlg = True
                    break
        if not merged_into_dlg:
            remaining_quick.append(qg)
    groups.extend(remaining_quick)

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

    # Coalesce standalone choice-only 'world' groups (e.g. repeated open/cancel/exit prompts)
    # into a single consolidated group while collapsing consecutive identical choices without losing raw events.
    choice_world_groups = [g for g in groups if _is_choice_only_world_group(g)]
    if choice_world_groups:
        other_groups = [g for g in groups if not _is_choice_only_world_group(g)]
        all_cw_evs = sorted(
            (e for cw in choice_world_groups for e in (cw.get("events") or [])),
            key=lambda e: (
                event_datetime(e) or datetime.max,
                int(e.get("sequence_in_profile") or e.get("sequence_in_log") or 0),
            ),
        )
        anchor = dict(choice_world_groups[-1])
        anchor["started_at"] = (all_cw_evs[0].get("world_datetime") if all_cw_evs else "") or anchor.get("started_at", "")
        anchor["events"] = list(all_cw_evs)
        anchor["all_events"] = list(all_cw_evs)
        anchor["raw_event_count"] = len(all_cw_evs)
        anchor["event_sequences"] = [int(e.get("sequence_in_profile") or e.get("sequence_in_log") or 0) for e in all_cw_evs]
        anchor["event_uids"] = [str(e.get("event_uid") or "") for e in all_cw_evs if e.get("event_uid")]
        anchor["choice_only_world"] = True
        groups = other_groups + [anchor]

    groups.sort(key=lambda g: g["event_sequences"][0] if g["event_sequences"] else 0)
    for g in groups:
        if "all_events" not in g:
            g["all_events"] = list(g.get("events") or [])
            g["raw_event_count"] = len(g["all_events"])
        g["events"] = collapse_consecutive_choices(g["all_events"])
        for priv in ("_last_dt", "_profile_id", "_playthrough_id", "_session_id", "_dialogue_session_id", "_npc_keys", "_npc_addrs", "_subfolders", "_uids", "_linked_uids"):
            g.pop(priv, None)
        gid = g["conversation_group_id"]
        g["title"] = _format_group_title(g, g["group_kind"], custom_title=rename_map.get(gid, ""))
    return groups


def _is_choice_event(ev: dict) -> bool:
    return ev.get("interaction_type") == "player_choice" or ev.get("source_kind") == "player_choice"


def _event_choice_text(ev: dict) -> str:
    tr = ev.get("translations") or {}
    for lang_key in ("Russian", "English", "Czech"):
        vals = tr.get(lang_key)
        if isinstance(vals, list) and vals and vals[0]:
            return " ".join(str(vals[0]).split())
    return ""


def _choice_collapse_key(ev: dict) -> tuple[str, str, tuple[str, ...]]:
    tk = str(ev.get("text_key") or "").strip()
    tk_norm = "" if (not tk or tk.startswith("key_ambiguous")) else tk.casefold()
    txt_norm = _event_choice_text(ev).casefold()
    opt_sigs: list[str] = []
    for opt in ev.get("choice_options") or []:
        otk = str(opt.get("text_key") or "").strip()
        otk_norm = "" if (not otk or otk.startswith("key_ambiguous")) else otk.casefold()
        otr = opt.get("translations") or {}
        ovals = otr.get("Russian") or otr.get("English") or []
        otxt = " ".join(str(ovals[0] if isinstance(ovals, list) and ovals else (opt.get("raw_text") or "")).split()).casefold()
        sel_flag = "1" if opt.get("selected") else "0"
        opt_sigs.append(f"{sel_flag}:{otk_norm}:{otxt}")
    return (tk_norm, txt_norm, tuple(opt_sigs))


def collapse_consecutive_choices(events: list[dict]) -> list[dict]:
    """Collapse consecutive identical player_choice events into one item with _repeat_count and _collapsed_events."""
    out: list[dict] = []
    for ev in events:
        if not _is_choice_event(ev):
            out.append(ev)
            continue
        ckey = _choice_collapse_key(ev)
        if out and _is_choice_event(out[-1]) and _choice_collapse_key(out[-1]) == ckey:
            prev = out[-1]
            prev_group = list(prev.get("_collapsed_events") or [prev])
            prev_group.append(ev)
            rep = dict(ev)
            rep["_repeat_count"] = len(prev_group)
            rep["_collapsed_events"] = prev_group
            out[-1] = rep
        else:
            out.append(ev)
    return out


def _is_choice_only_world_group(g: dict) -> bool:
    if g.get("group_kind") != "dialogue":
        return False
    sc = str(g.get("scene_group") or "world").casefold()
    if sc not in ("world", ""):
        return False
    evs = g.get("events") or []
    if not evs or not all(_is_choice_event(e) for e in evs):
        return False
    has_npc_participant = any(
        p and not str(p).startswith(("Генри", "Henry", "Мир /", "World /"))
        for p in (g.get("participants") or [])
    )
    return not has_npc_participant and not g.get("_npc_keys")
