#!/usr/bin/env python3
"""Phases P3, P4 & P5: SpeechEvent Store, Live SpeakLog Ingestion, LanguageRegistry,
and Vocabulary / Export Manager for KCD2 Language Journal.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from journal_constants import (
    ALL_16_LANGS,
    EXPORT_DIR,
    GAME_DEFAULT,
    HISTORY_PATH,
    ROOT,
    SEED_ENRICHED,
    SFW_LOG_DEFAULT,
    SPEAKLOG_RE,
    STORAGE_DIR,
    VOCAB_PATH,
    VOICE_DEPOT_IDS,
    VOICE_DLC_APPIDS,
    VOICE_LANG_FOLDERS,
    get_runtime_storage_dir,
)
from platform_win32 import atomic_write_text, copy_text_to_windows_clipboard
from speech_classifier import (
    SPEAKER_PATTERNS,
    _extract_voice_actor_prefix,
    _key_speaker_tokens,
    classify_speech_event,
    parse_world_datetime,
)
from steam_voice_packs import (
    VOICE_OPS_LOG,
    _all_valid_zips,
    _collect_voice_targets,
    _is_game_process_running,
    _is_steam_download_active,
    _log_voice_op,
    _sorted_attribute_xmls,
    clear_app_audio_cache,
    clear_steam_depot_cache,
    detect_ready_steam_depots,
    find_steam_content_root,
    get_active_game_text_lang,
    get_active_game_voice_lang,
    get_depot_download_progress,
    get_voice_pack_status,
    import_steam_content_depots,
    remove_voice_pack,
)

class LanguageRegistry:
    """Phase P4: Tracks text PAKs, voice PAKs, and line-level availability without conflating them."""

    def __init__(self, game_dir: Path = GAME_DEFAULT) -> None:
        self.game_dir = game_dir
        self.loc_dir = game_dir / "Localization"

    def inspect_all(self) -> list[dict]:
        out = []
        for code, short, xml_stem, native, voice_policy in ALL_16_LANGS:
            xml_pak = self.loc_dir / f"{xml_stem}_xml.pak"
            text_installed = xml_pak.is_file()
            text_bytes = xml_pak.stat().st_size if text_installed else 0

            voice_paks = sorted(self.loc_dir.glob(f"{xml_stem.lower()}-part*.pak")) + sorted(
                self.loc_dir.glob(f"IPL_{xml_stem.lower()}.pak")
            )
            voice_installed = len(voice_paks) >= 2
            voice_bytes = sum(p.stat().st_size for p in voice_paks)

            if voice_installed:
                voice_status = "installed"
            elif voice_policy == "none_official":
                voice_status = "not_supported_officially"
            else:
                voice_status = "not_installed_available_in_steam"

            out.append(
                {
                    "code": code,
                    "short": short,
                    "xml_stem": xml_stem,
                    "native": native,
                    "text_installed": text_installed,
                    "text_pak": xml_pak.name if text_installed else None,
                    "text_bytes": text_bytes,
                    "voice_installed": voice_installed,
                    "voice_status": voice_status,
                    "voice_pak_count": len(voice_paks),
                    "voice_bytes": voice_bytes,
                }
            )
        return out


class JournalStore:
    """Phases P3 & P5: Persistent SpeechEvent history, Conversation Grouper, and Vocabulary Manager."""

    def __init__(
        self,
        history_path: Path | None = None,
        vocab_path: Path | None = None,
        seed_path: Path | None = None,
        game_dir: Path | None = None,
        *,
        seed_default_vocab: bool = False,
    ) -> None:
        runtime_dir = get_runtime_storage_dir()
        self.history_path = Path(history_path) if history_path is not None else (runtime_dir / "journal_history.jsonl")
        self.vocab_path = Path(vocab_path) if vocab_path is not None else (runtime_dir / "vocabulary.json")
        self.seed_path = Path(seed_path) if seed_path is not None else None
        self.game_dir = Path(game_dir) if game_dir is not None else GAME_DEFAULT
        self.seed_default_vocab = bool(seed_default_vocab)
        self.events: list[dict] = []
        self.by_seq: dict[int, dict] = {}
        self.vocabulary: dict[str, dict] = {}
        self._seen_capture_uids: set[str] = set()
        self._partial_history = False
        self._load_or_seed()

    def _load_or_seed(self) -> None:
        if not self.history_path.is_file() and self.seed_path is not None and self.seed_path.is_file():
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.seed_path, self.history_path)

        if self.history_path.is_file():
            data = self.history_path.read_bytes()
            lines = data.splitlines()
            for index, line in enumerate(lines):
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except (ValueError, UnicodeError):
                    if index == len(lines) - 1 and not data.endswith(b"\n"):
                        self._partial_history = True
                        break
                    raise
                self._enrich_classification_in_place(ev)
                self.events.append(ev)
                seq = int(ev["sequence_in_log"])
                self.by_seq[seq] = ev
                if ev.get("event_uid"):
                    self._seen_capture_uids.add(ev["event_uid"])

        if self.vocab_path.is_file():
            try:
                self.vocabulary = json.loads(self.vocab_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.vocabulary = {}
        if self.seed_default_vocab and not self.vocabulary:
            # Explicit fixture-only vocabulary seeding (disabled by default for clean first run).
            for default_seq in (1, 4):
                if default_seq in self.by_seq:
                    self.save_to_vocabulary(default_seq, status="learning", ab_start_s=0.0, ab_end_s=0.0)

    def _enrich_classification_in_place(self, ev: dict) -> None:
        cls = classify_speech_event(
            ev.get("voice_path"),
            ev.get("text_key"),
            speaker_address=ev.get("speaker_address_ephemeral"),
        )
        for k, v in cls.items():
            ev.setdefault(k, v)
        ev.setdefault("world_datetime", parse_world_datetime(ev.get("log_prefix", "")))
        ev.setdefault("game_time", "Игра: н/д")

    def _propagate_speakers_by_address(self, target_events: list[dict] | None = None) -> None:
        """Propagate resolved speaker names ONLY within the same session and compatible voice actor."""
        resolved_by_key: dict[tuple[str, str], dict] = {}
        for ev in self.events:
            addr = ev.get("speaker_address_ephemeral")
            sid = str(ev.get("session_id") or "")
            if addr and not ev.get("speaker_unresolved", True):
                resolved_by_key[(sid, addr)] = ev
        for ev in (target_events if target_events is not None else self.events):
            addr = ev.get("speaker_address_ephemeral")
            sid = str(ev.get("session_id") or "")
            if not addr or not ev.get("speaker_unresolved", True):
                continue
            src = resolved_by_key.get((sid, addr))
            if not src:
                continue
            src_actor = str(src.get("voice_actor_prefix") or _extract_voice_actor_prefix(src.get("voice_path"), src.get("text_key")))
            ev_actor = str(ev.get("voice_actor_prefix") or _extract_voice_actor_prefix(ev.get("voice_path"), ev.get("text_key")))
            if src_actor and ev_actor and src_actor != ev_actor:
                continue
            if src.get("role") == "protagonist" and ev_actor and ev_actor != "tmck":
                continue
            for field in ("speaker_ru", "speaker_en", "speaker_cs", "speaker_pl", "role", "speaker_id"):
                if field in src:
                    ev[field] = src[field]
            ev["speaker_unresolved"] = False
            ev["speaker_origin"] = "address_same_session"
            ev["speaker_confidence"] = "inferred"
            ev["grouping_confidence"] = "address_propagated"

    def append_history(self, new_events: list[dict]) -> None:
        """Fast incremental append to history_path without rewriting multi-MB JSONL on every line."""
        if not new_events:
            return
        bak = self.history_path.with_name(self.history_path.name + ".bak")
        if self._partial_history or not self.history_path.is_file() or not bak.is_file():
            self.save_history()
            self._partial_history = False
            return
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        chunk = "".join(json.dumps(ev, ensure_ascii=False) + "\n" for ev in new_events)
        with self.history_path.open("a", encoding="utf-8") as fh:
            fh.write(chunk)

    def save_history(self) -> None:
        lines = "\n".join(json.dumps(ev, ensure_ascii=False) for ev in self.events) + ("\n" if self.events else "")
        atomic_write_text(self.history_path, lines)

    def commit_ingested(self, added: list[dict]) -> None:
        """Persist previously staged events to history_path after durable DB commit."""
        self.append_history(added)

    def rollback_ingested(self, added: list[dict]) -> None:
        """Roll back in-memory staged events if durable DB commit failed."""
        if not added:
            return
        seqs = {int(e["sequence_in_log"]) for e in added if "sequence_in_log" in e}
        uids = {str(e["event_uid"]) for e in added if e.get("event_uid")}
        self.events = [e for e in self.events if int(e.get("sequence_in_log") or -1) not in seqs]
        for s in seqs:
            self.by_seq.pop(s, None)
        self._seen_capture_uids.difference_update(uids)

    def ingest_speaklog_lines(
        self,
        lines: list[str],
        game_time_hint: str = "Игра: сессия",
        record_ambient: bool = True,
        dedup_ambient: bool = False,
        existing_ambient_keys: set[str] | None = None,
        persist_history: bool = True,
        target_langs: tuple[str, ...] | None = None,
        capture_uids: list[str] | None = None,
    ) -> list[dict]:
        """Parse and append new SpeakLog lines, enriching translations and audio paths if game PAKs exist."""
        added_raw = []
        # Legacy arguments remain accepted. A localization key identifies
        # a resource, so it must never suppress a captured utterance.
        if capture_uids is not None and len(lines) != len(capture_uids):
            raise ValueError("Each SpeakLog line needs one capture UID")
        next_seq = max(self.by_seq.keys(), default=0) + 1
        batch_seen = set()
        for index, ln in enumerate(lines):
            clean = ln.rstrip("\r\n")
            uid = capture_uids[index] if capture_uids is not None else None
            if not clean or (uid is not None and (uid in self._seen_capture_uids or uid in batch_seen)):
                continue
            m = SPEAKLOG_RE.search(clean)
            if not m:
                continue
            prefix = clean[: m.start()].strip()
            ev = {
                "sequence_in_log": next_seq,
                "source_line": next_seq,
                "log_prefix": prefix,
                "world_datetime": parse_world_datetime(prefix),
                "game_time": game_time_hint,
                "voice_path": m.group("path") or None,
                "text_key": m.group("key") or None,
                "volume": m.group("volume") or None,
                "speaker_address_ephemeral": m.group("address") or None,
                "worker_thread": bool(m.group("worker")),
                "raw": clean,
                "translations": {},
                "voice_candidates": {},
            }
            self._enrich_classification_in_place(ev)
            is_amb = ev.get("role") == "ambient" or ev.get("source_kind") == "ambient_npc"
            if is_amb and not record_ambient:
                continue
            if uid is not None:
                ev["event_uid"] = uid
                batch_seen.add(uid)
            added_raw.append(ev)
            next_seq += 1

        if not added_raw:
            return []

        # Enrich with local PAKs if available
        loc = self.game_dir / "Localization"
        if loc.is_dir():
            self._enrich_from_local_paks(added_raw, loc, target_langs=target_langs)

        for ev in added_raw:
            self.events.append(ev)
            self.by_seq[int(ev["sequence_in_log"])] = ev
        self._seen_capture_uids.update(batch_seen)

        self._propagate_speakers_by_address(added_raw)
        if persist_history:
            self.append_history(added_raw)
        return added_raw

    _XML_DIALOG_CACHE: dict[tuple[str, str], tuple[tuple[int, int], dict[str, list[str]]]] = {}
    _VOICE_PAK_CACHE: dict[tuple[str, str], tuple[tuple[tuple[str, int, int], ...], dict[str, list[dict]]]] = {}

    @classmethod
    def _get_xml_dialog_index(cls, loc: Path, lang_xml: str) -> dict[str, list[str]]:
        pak_p = loc / f"{lang_xml}_xml.pak"
        if not pak_p.is_file():
            return {}
        st = pak_p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        ck = (str(loc), lang_xml)
        cached = cls._XML_DIALOG_CACHE.get(ck)
        if cached is not None and cached[0] == sig:
            return cached[1]
        cache_dir = get_runtime_storage_dir() / "xml_index_cache"
        loc_tag = hashlib.sha1(str(loc).encode("utf-8")).hexdigest()[:10]
        cache_file = cache_dir / f"{lang_xml}_{loc_tag}.json"
        if cache_file.is_file():
            try:
                disk = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(disk, dict) and tuple(disk.get("sig") or ()) == sig and isinstance(disk.get("index"), dict):
                    cls._XML_DIALOG_CACHE[ck] = (sig, disk["index"])
                    return disk["index"]
            except (OSError, ValueError, TypeError):
                pass
        idx_map: dict[str, list[str]] = {}
        with zipfile.ZipFile(pak_p) as zf, zf.open("text_ui_dialog.xml") as src:
            for _, row in ET.iterparse(src, events=("end",)):
                if row.tag == "Row":
                    cells = row.findall("Cell")
                    if len(cells) >= 2:
                        k = "".join(cells[0].itertext())
                        idx_map.setdefault(k, []).append("".join(cells[-1].itertext()))
                    row.clear()
        cls._XML_DIALOG_CACHE[ck] = (sig, idx_map)
        if len(idx_map) > 1000:
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = cache_file.with_suffix(".tmp")
                tmp.write_text(json.dumps({"sig": list(sig), "index": idx_map}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cache_file)
            except OSError:
                pass
        return idx_map

    @classmethod
    def _get_voice_pak_index(cls, loc: Path, vlang: str) -> dict[str, list[dict]]:
        paks = sorted(loc.glob(f"{vlang}-part*.pak")) + sorted(loc.glob(f"IPL_{vlang}.pak"))
        if not paks:
            return {}
        sig = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in paks)
        ck = (str(loc), vlang)
        cached = cls._VOICE_PAK_CACHE.get(ck)
        if cached is not None and cached[0] == sig:
            return cached[1]
        idx_map: dict[str, list[dict]] = {}
        for pak_p in paks:
            with zipfile.ZipFile(pak_p) as zf:
                for info in zf.infolist():
                    cf = info.filename.casefold()
                    idx_map.setdefault(cf, []).append(
                        {"archive": str(pak_p), "path": info.filename, "size_bytes": info.file_size}
                    )
        cls._VOICE_PAK_CACHE[ck] = (sig, idx_map)
        return idx_map

    def _enrich_from_local_paks(
        self,
        new_events: list[dict],
        loc: Path,
        include_voice_index: bool = False,
        target_langs: tuple[str, ...] | None = None,
    ) -> None:
        keys = {e["text_key"] for e in new_events if e.get("text_key")}
        hb_cb = getattr(self, "_heartbeat_cb", None)
        if keys:
            langs = target_langs or ("Russian", "Czech", "English", "Polish", "French", "German", "Japanese", "Spanish")
            for lang_xml in langs:
                if callable(hb_cb):
                    hb_cb()
                idx_map = self._get_xml_dialog_index(loc, lang_xml)
                if callable(hb_cb):
                    hb_cb()
                if not idx_map:
                    continue
                for e in new_events:
                    k = e.get("text_key")
                    if k and k in idx_map:
                        e.setdefault("translations", {})[lang_xml] = idx_map[k]

        if include_voice_index:
            for vlang in ("czech", "english", "french", "german", "japanese", "spanish"):
                idx_map = self._get_voice_pak_index(loc, vlang)
                for e in new_events:
                    vp = e.get("voice_path")
                    if vp:
                        norm = vp.replace("\\", "/").removeprefix("Localization/").removeprefix("localization/")
                        if not norm.lower().endswith(".ogg"):
                            norm += ".ogg"
                        e.setdefault("voice_candidates", {})[vlang] = idx_map.get(norm.casefold(), [])

    @staticmethod
    def _norm_choice_text(text: str) -> str:
        s = re.sub(r"<[^>]+>", " ", str(text or ""))
        s = re.sub(r"\s+", " ", s).strip().casefold()
        return s

    def _get_reverse_xml_index(self, loc: Path, lang_xml: str) -> dict[str, list[str]]:
        rev_cache: dict[tuple[str, str], dict[str, list[str]]] = getattr(self, "_xml_reverse_cache", {})
        self._xml_reverse_cache = rev_cache
        cache_key = (str(loc), lang_xml)
        if cache_key in rev_cache:
            return rev_cache[cache_key]
        idx_map = self._get_xml_dialog_index(loc, lang_xml)
        rev: dict[str, list[str]] = {}
        for k, forms in idx_map.items():
            for raw in forms:
                norm = self._norm_choice_text(raw)
                if norm:
                    rev.setdefault(norm, []).append(k)
        rev_cache[cache_key] = rev
        return rev

    def resolve_choice_options(
        self,
        options: list[str],
        selected_idx: int,
        loc_dir: Path | None = None,
        game_lang_xml: str | None = None,
        target_langs: tuple[str, ...] | None = None,
    ) -> tuple[str, dict[str, list[str]], list[dict]]:
        """Resolve UI dialogue choice strings to localization text_keys and all-language translations."""
        loc = Path(loc_dir) if loc_dir is not None else (self.game_dir / "Localization")
        hb_cb = getattr(self, "_heartbeat_cb", None)
        installed_langs = sorted(
            p.name[:-8] for p in loc.glob("*_xml.pak") if p.name.endswith("_xml.pak")
        ) if loc.is_dir() else []
        if target_langs:
            all_langs = tuple(dict.fromkeys(lx for lx in target_langs if not installed_langs or lx in installed_langs))
        else:
            all_langs = tuple(installed_langs) if installed_langs else (
                "Russian", "Czech", "English", "Polish", "French", "German", "Japanese", "Spanish"
            )

        cleaned_opts: list[str] = []
        for raw_opt in options:
            clean = re.sub(r"<[^>]+>", " ", str(raw_opt or "")).strip()
            cleaned_opts.append(re.sub(r"\s+", " ", clean))

        def _count_hits(rev_tbl: dict[str, list[str]]) -> int:
            hits = 0
            for c in cleaned_opts:
                if not c or (c.startswith("@") and " " not in c):
                    continue
                if rev_tbl.get(self._norm_choice_text(c)):
                    hits += 1
                    continue
                stripped = re.sub(r"^(?:\[[^\]]+\]|\([^)]+\)|\d+[.)])\s*", "", c).strip()
                if stripped and rev_tbl.get(self._norm_choice_text(stripped)):
                    hits += 1
            return hits

        detected_lang = game_lang_xml if (game_lang_xml and game_lang_xml.lower() != "auto") else ""
        rev: dict[str, list[str]] = {}
        if detected_lang:
            rev = self._get_reverse_xml_index(loc, detected_lang)
        if not detected_lang or (cleaned_opts and _count_hits(rev) == 0):
            best_lang = detected_lang or (all_langs[0] if all_langs else "English")
            best_hits = 0
            best_rev: dict[str, list[str]] = rev
            for cand_lang in all_langs:
                if callable(hb_cb):
                    hb_cb()
                cand_rev = self._get_reverse_xml_index(loc, cand_lang)
                if callable(hb_cb):
                    hb_cb()
                h = _count_hits(cand_rev)
                if h > best_hits:
                    best_hits = h
                    best_lang = cand_lang
                    best_rev = cand_rev
            detected_lang = best_lang
            rev = best_rev

        lang_tables = {lx: self._get_xml_dialog_index(loc, lx) for lx in all_langs}

        resolved_options: list[dict] = []
        selected_key = ""
        selected_translations: dict[str, list[str]] = {}

        for idx, clean in enumerate(cleaned_opts):
            tkey = ""
            cand_keys: list[str] = []
            if clean.startswith("@") and len(clean) > 1 and " " not in clean:
                tkey = clean[1:]
            else:
                norm = self._norm_choice_text(clean)
                cand_keys = rev.get(norm, [])
                if not cand_keys and norm:
                    # Try stripping leading skill-check / number prefixes like "[Красноречие] " or "1. "
                    stripped = re.sub(r"^(?:\[[^\]]+\]|\([^)]+\)|\d+[.)])\s*", "", clean).strip()
                    cand_keys = rev.get(self._norm_choice_text(stripped), [])
                tkey = cand_keys[0] if cand_keys else ""

            tr: dict[str, list[str]] = {}
            if tkey:
                for lx, tbl in lang_tables.items():
                    if tkey in tbl:
                        tr[lx] = tbl[tkey]
            if tkey == "ui_end_topic" and not tr:
                tr = {
                    "Russian": ["Закончить разговор"],
                    "Czech": ["Ukončit rozhovor"],
                    "English": ["End conversation"],
                    "Polish": ["Zakończ rozmowę"],
                    "German": ["Gespräch beenden"],
                    "French": ["Terminer la conversation"],
                    "Spanish": ["Terminar conversación"],
                    "Japanese": ["会話を終える"],
                }
            if detected_lang and detected_lang not in tr and clean:
                tr[detected_lang] = [clean]

            is_sel = idx == selected_idx
            opt_entry = {
                "index": idx,
                "raw_text": clean,
                "text_key": tkey,
                "translations": tr,
                "selected": is_sel,
            }
            if len(cand_keys) > 1:
                opt_entry["key_ambiguous"] = True
                opt_entry["candidate_keys"] = cand_keys[:5]
            resolved_options.append(opt_entry)
            if is_sel:
                selected_key = tkey
                selected_translations = tr

        if not selected_translations and resolved_options:
            first = resolved_options[0]
            selected_key = first["text_key"]
            selected_translations = first["translations"]
            first["selected"] = True

        return selected_key, selected_translations, resolved_options

    def resolve_soul_speaker_names(self, raw_speaker: str, loc_dir: Path | None = None) -> dict[str, str]:
        """Resolve @char_*_uiName (or plain name) from text_ui_soul.xml across RU/EN/CS/PL."""
        raw = str(raw_speaker or "").strip()
        if not raw:
            return {}
        _raw_archetypes = {
            "zebrak": {"ru": "Нищий", "en": "Beggar", "cs": "Žebrák", "pl": "Żebrak"},
        }
        if raw.lower() in _raw_archetypes:
            return dict(_raw_archetypes[raw.lower()])
        is_key_candidate = raw.startswith("@") or (" " not in raw and ("_" in raw or raw.endswith("uiName")))
        if not is_key_candidate:
            return {"ru": raw, "en": raw, "cs": raw, "pl": raw}
        key = raw[1:] if raw.startswith("@") else raw
        loc = Path(loc_dir) if loc_dir is not None else (self.game_dir / "Localization")
        soul_cache: dict[str, dict[str, str]] = getattr(self, "_xml_soul_cache", {})
        self._xml_soul_cache = soul_cache
        out: dict[str, str] = {}
        for code, lang_xml in (("ru", "Russian"), ("en", "English"), ("cs", "Czech"), ("pl", "Polish")):
            if lang_xml not in soul_cache:
                tbl: dict[str, str] = {}
                pak_p = loc / f"{lang_xml}_xml.pak"
                if pak_p.is_file():
                    try:
                        import xml.etree.ElementTree as ET
                        with zipfile.ZipFile(pak_p) as zf:
                            names_set = set(zf.namelist())
                            for xml_name in ("text_ui_soul.xml", "text_ui_menus.xml"):
                                if xml_name not in names_set:
                                    continue
                                with zf.open(xml_name) as src:
                                    for _ev, elem in ET.iterparse(src, events=("end",)):
                                        if elem.tag == "Row":
                                            cells = list(elem)
                                            if len(cells) >= 2:
                                                k = "".join(cells[0].itertext()).strip()
                                                v = "".join(cells[-1].itertext()).strip()
                                                if k and v:
                                                    tbl[k] = v
                                            elem.clear()
                    except Exception:
                        pass
                soul_cache[lang_xml] = tbl
            val = soul_cache[lang_xml].get(key, "")
            if val:
                out[code] = val
        return out

    def group_conversations(
        self,
        max_gap_seconds: float = 1800.0,
        include_kinds: tuple[str, ...] | None = ("dialogue",),
        overrides: list[dict] | None = None,
    ) -> list[dict]:
        """Group events using the shared deterministic conversation_grouping engine."""
        from conversation_grouping import build_conversation_groups

        groups = build_conversation_groups(
            self.events,
            overrides=overrides,
            max_gap_seconds=max_gap_seconds,
        )
        if include_kinds is not None:
            allowed = set(include_kinds)
            groups = [g for g in groups if g.get("group_kind") in allowed]
        return groups

    def save_to_vocabulary(
        self,
        sequence: int,
        status: str = "learning",
        ab_start_s: float = 0.0,
        ab_end_s: float = 0.0,
        note: str = "",
    ) -> dict:
        ev = self.by_seq.get(int(sequence))
        key = ev.get("text_key") if ev else f"seq_{sequence}"
        entry = {
            "sequence": int(sequence),
            "text_key": key,
            "world_datetime": ev.get("world_datetime", "") if ev else "",
            "game_time": ev.get("game_time", "Игра: н/д") if ev else "Игра: н/д",
            "speaker_ru": ev.get("speaker_ru", "") if ev else "",
            "status": status if status in ("new", "learning", "learned") else "learning",
            "ab_start_s": round(float(ab_start_s), 2),
            "ab_end_s": round(float(ab_end_s), 2),
            "note": note,
            "translations": ev.get("translations", {}) if ev else {},
            "updated_at": time.strftime("%d.%m.%Y %H:%M:%S"),
        }
        self.vocabulary[str(sequence)] = entry
        atomic_write_text(self.vocab_path, json.dumps(self.vocabulary, ensure_ascii=False, indent=2))
        return entry

    def _lookup_localization_text(self, ev: dict | None, lang_code: str) -> str:
        code_to_xml = {item[0]: item[2] for item in ALL_16_LANGS}
        xml_stem = code_to_xml.get(lang_code.lower(), lang_code)
        if not ev:
            return ""
        vals = (ev.get("translations") or {}).get(xml_stem)
        if vals:
            return vals[0].replace("<br/>", "\n").replace("<br>", "\n").strip()
        key = ev.get("text_key")
        loc_pak = self.game_dir / "Localization" / f"{xml_stem}_xml.pak"
        if key and loc_pak.is_file():
            try:
                with zipfile.ZipFile(loc_pak) as zf, zf.open("text_ui_dialog.xml") as src:
                    for _, row in ET.iterparse(src, events=("end",)):
                        if row.tag == "Row":
                            cells = row.findall("Cell")
                            if len(cells) >= 2 and "".join(cells[0].itertext()) == key:
                                raw = "".join(cells[-1].itertext()).strip()
                                ev.setdefault("translations", {})[xml_stem] = [raw]
                                return raw.replace("<br/>", "\n").replace("<br>", "\n").strip()
                        row.clear()
            except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError):
                pass
        return ""

    def format_clipboard_card(
        self,
        sequence: int,
        primary_lang: str = "ru",
        lane1_lang: str = "cs",
        lane2_lang: str = "en",
    ) -> str:
        """Format a multi-language dialogue card ready for copying to notes or an AI assistant."""
        ev = self.by_seq.get(int(sequence))
        if not ev:
            return f"[KCD2 Language Journal] Запись #{sequence} не найдена в истории."
        lines = [
            f"[KCD2 Language Journal] Запись #{ev.get('sequence_in_log')}",
            f"Говорящий: {ev.get('speaker_ru', 'Неизвестно')} | Ключ: {ev.get('text_key', '')}",
            f"Мир: {ev.get('world_datetime', '')} | {ev.get('game_time', 'Игра: н/д')}",
            "",
        ]
        seen_langs = []
        for label, code in (
            ("Основной текст", primary_lang),
            ("Учебный ряд 1", lane1_lang),
            ("Учебный ряд 2", lane2_lang),
        ):
            c_up = code.upper()
            txt = self._lookup_localization_text(ev, code)
            lines.append(f"{label} [{c_up}]: {txt or f'(нет текста для {c_up})'}")
            seen_langs.append(code.lower())
        return "\n".join(lines)

    def remove_from_vocabulary(self, sequence: int) -> bool:
        removed = self.vocabulary.pop(str(sequence), None) is not None
        atomic_write_text(self.vocab_path, json.dumps(self.vocabulary, ensure_ascii=False, indent=2))
        return removed

    def export_vocabulary(self, out_dir: Path = EXPORT_DIR) -> dict[str, str]:
        """Export personal vocabulary to local JSON and human-readable TXT (no copyrighted audio copied)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "vocabulary_export.json"
        txt_path = out_dir / "vocabulary_export.txt"

        payload = {
            "project": "KCD2 Language Journal",
            "exported_at": time.strftime("%d.%m.%Y %H:%M:%S"),
            "count": len(self.vocabulary),
            "items": list(self.vocabulary.values()),
        }
        atomic_write_text(json_path, json.dumps(payload, ensure_ascii=False, indent=2))

        txt_lines = [
            "======================================================================",
            f"KCD2 LANGUAGE JOURNAL — ЛИЧНЫЙ СЛОВАРЬ ФРАЗ (Экспорт: {payload['exported_at']})",
            "======================================================================",
            "",
        ]
        for item in payload["items"]:
            txt_lines.append(
                f"Запись #{item['sequence']} | Мир: {item['world_datetime']} | {item['game_time']} | "
                f"Говорящий: {item['speaker_ru']} | Статус: {item['status']} | A–B: {item['ab_start_s']}s..{item['ab_end_s']}s"
            )
            txt_lines.append(f"Ключ: {item['text_key']}")
            tr = item.get("translations", {})
            for l_name in ("Russian", "Czech", "English", "Polish", "French", "German", "Japanese"):
                vals = tr.get(l_name)
                if vals:
                    txt_lines.append(f"  [{l_name}] {vals[0]}")
            txt_lines.append("-" * 70)

        atomic_write_text(txt_path, "\n".join(txt_lines) + "\n")
        return {"json": str(json_path), "txt": str(txt_path)}
