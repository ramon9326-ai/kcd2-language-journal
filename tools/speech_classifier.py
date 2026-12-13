"""SpeakLog event classification, speaker pattern matching, and timestamp parsing."""
from __future__ import annotations

import time

def parse_world_datetime(log_prefix: str) -> str:
    """Extract 'DD.MM.YYYY HH:MM:SS' from '[2026-11-21 04:33:37.187] [INFO   ] ::'."""
    if "[" in log_prefix and "]" in log_prefix:
        inner = log_prefix.split("[", 1)[1].split("]", 1)[0].strip()
        parts = inner.split(" ")
        if len(parts) >= 2:
            ymd = parts[0].split("-")
            hms = parts[1].split(".")[0]
            if len(ymd) == 3:
                return f"{ymd[2]}.{ymd[1]}.{ymd[0]} {hms}"
    return time.strftime("%d.%m.%Y %H:%M:%S")


def _extract_voice_actor_prefix(voice_path: str | None, text_key: str | None) -> str:
    """Extract the 4-char voice actor prefix (e.g. 'tmck', 'amil') from a voice_path."""
    vp = (voice_path or "").strip().replace("\\", "/")
    tk = (text_key or "").strip().lower()
    if not vp or not tk:
        return ""
    fn = vp.rsplit("/", 1)[-1].lower()
    if fn.endswith(".ogg"):
        fn = fn[:-4]
    if fn.endswith("_" + tk) and len(fn) > len(tk) + 1:
        pref = fn[: len(fn) - len(tk) - 1]
        if 3 <= len(pref) <= 6 and pref.isalnum():
            return pref
    return ""


def _key_speaker_tokens(text_key: str | None) -> tuple[str, ...]:
    """Return candidate speaker-slot tokens (first two underscore segments) from text_key."""
    tk = (text_key or "").strip().lower()
    if not tk:
        return ()
    parts = [p for p in tk.split("_") if p]
    return tuple(parts[:2])


SPEAKER_PATTERNS: tuple[tuple[tuple[str, ...], str, tuple[str, str, str, str], str], ...] = (
    (("henry", "jindr", "jindrich"), "protagonist", ("Генри (Герой)", "Henry (Hero)", "Jindřich (Hrdina)", "Henryk (Bohater)"), "hero_self"),
    (("cert",), "npc", ("Сухой Чёрт (NPC)", "Dry Devil (NPC)", "Suchý Čert (NPC)", "Suchy Diabeł (NPC)"), "conversation"),
    (("ptac",), "npc", ("Ян Птачек (NPC)", "Hans Capon (NPC)", "Jan Ptáček (NPC)", "Jan Ptaszek (NPC)"), "conversation"),
    (("musa",), "npc", ("Муса (NPC)", "Musa (NPC)", "Musa (NPC)", "Musa (NPC)"), "conversation"),
    (("zizk",), "npc", ("Ян Жижка (NPC)", "Jan Žižka (NPC)", "Jan Žižka (NPC)", "Jan Žižka (NPC)"), "conversation"),
    (("racek", "radzig"), "npc", ("Радциг Кобыла (NPC)", "Radzig Kobyla (NPC)", "Racek Kobyla (NPC)", "Racek Kobyła (NPC)"), "conversation"),
    (("hanus",), "npc", ("Гануш (NPC)", "Hanush (NPC)", "Hanuš (NPC)", "Hanusz (NPC)"), "conversation"),
    (("kater", "kath"), "npc", ("Катерина (NPC)", "Katherine (NPC)", "Kateřina (NPC)", "Katarzyna (NPC)"), "conversation"),
    (("terez", "theres"), "npc", ("Тереза (NPC)", "Theresa (NPC)", "Tereza (NPC)", "Teresa (NPC)"), "conversation"),
    (("godwin", "bohus"), "npc", ("Отец Богута (NPC)", "Father Godwin (NPC)", "Otec Bohuta (NPC)", "Ojciec Boguta (NPC)"), "conversation"),
    (("bergow",), "npc", ("Отто фон Бергов (NPC)", "Otto von Bergow (NPC)", "Ota z Bergova (NPC)", "Otto von Bergow (NPC)"), "conversation"),
    (("rosa",), "npc", ("Роза (NPC)", "Rosa (NPC)", "Rosa (NPC)", "Rosa (NPC)"), "conversation"),
    (("kubyen", "kubijen"), "npc", ("Кубьенка (NPC)", "Kubyenka (NPC)", "Kuběnka (NPC)", "Kubienka (NPC)"), "conversation"),
    (("menhart", "menh"), "npc", ("Менхард из Франкфурта (NPC)", "Menhard von Frankfurt (NPC)", "Menhart z Frankfurtu (NPC)", "Menhard z Frankfurtu (NPC)"), "conversation"),
    (("hlas", "hlasatel"), "ambient", ("Глашатай (NPC)", "Town crier (NPC)", "Hlasatel (NPC)", "Herold (NPC)"), "ambient_npc"),
    (("sousedsky",), "ambient", ("Сосед (NPC)", "Neighbour (NPC)", "Soused (NPC)", "Sąsiad (NPC)"), "ambient_npc"),
    (("uctivy",), "ambient", ("Горожанин (NPC)", "Townsman (NPC)", "Měšťan (NPC)", "Mieszczanin (NPC)"), "ambient_npc"),
    (("pozdrav",), "ambient", ("Прохожий (NPC)", "Passerby (NPC)", "Kolemjdoucí (NPC)", "Przechzień (NPC)"), "ambient_npc"),
    (("kost_kostky",), "ambient", ("Игрок в кости (NPC)", "Dice Player (NPC)", "Hráč v kostky (NPC)", "Gracz w kości (NPC)"), "quick_interaction"),
    (("straz", "guard"), "npc", ("Стражник (NPC)", "Guard (NPC)", "Strážný (NPC)", "Strażnik (NPC)"), "conversation"),
    (("zebrak",), "npc", ("Нищий (NPC)", "Beggar (NPC)", "Žebrák (NPC)", "Żebrak (NPC)"), "conversation"),
    (("vorech", "mutt"), "npc", ("Барбос (Собака)", "Mutt (Dog)", "Vořech (Pes)", "Orzech (Pies)"), "quick_interaction"),
    (("pra",), "ambient", ("Узник у столба (NPC)", "Pillory Prisoner (NPC)", "Vězeň u pranýře (NPC)", "Więzień przy pręgierzu (NPC)"), "ambient_npc"),
)


def classify_speech_event(
    voice_path: str | None,
    text_key: str | None,
    speaker_address: str | None = None,
) -> dict:
    """Classify a raw SpeakLog event with provenance and without substring-hero misattribution."""
    vp = (voice_path or "").strip()
    tk = (text_key or "").strip()
    vpl = vp.lower()
    tkl = tk.lower()

    if not vp and not tk:
        return {
            "role": "unknown",
            "source_kind": "unknown",
            "interaction_type": "unknown",
            "speaker_id": "unknown",
            "speaker_confidence": "ambiguous",
            "speaker_origin": "unknown",
            "voice_actor_prefix": "",
            "speaker_unresolved": True,
            "grouping_confidence": "unknown",
            "scene_group": "unclassified",
            "speaker_ru": "Неизвестный источник",
            "speaker_en": "Unknown Source",
            "speaker_cs": "Neznámý zdroj",
            "speaker_pl": "Nieznane źródło",
        }

    parts = [p for p in vp.replace("\\", "/").split("/") if p]
    # Last segment is the audio filename; use folder level (parts[3] if >=5, else parts[2] if >=4)
    scene_group = parts[3] if len(parts) >= 5 else (parts[2] if len(parts) >= 4 else "world")
    actor_prefix = _extract_voice_actor_prefix(vp, tk)
    spk_tokens = _key_speaker_tokens(tk)

    is_herald = tkl.startswith(("hlas_", "menh_menhart_z_")) or "hlasatel" in vpl or "pozdravy_a_rozlouceni_mezi_npc" in vpl
    is_pillory_bark = tkl.startswith("ph_k_")
    is_dialogue_greeting = (
        "pozdravy_na_zacatku_dialogu" in vpl
        or "greeting_npc" in vpl
        or tkl.startswith(("gree_", "pozd_henry_"))
    )
    is_rozh_dialogue = (not is_herald) and (not is_pillory_bark) and (
        "_rozh_" in vpl
        or "_rozh_" in tkl
        or tkl.startswith(("rozh_", "jimb_", "ph_j_"))
        or "/pranyr/" in vpl
        or is_dialogue_greeting
    )
    is_dog_command = "/dog/" in vpl and ("ovla_" in tkl or "vorech" in tkl)
    is_quick_ctx = (
        is_dog_command
        or tkl.startswith(("ovla_", "kost_kostky_", "merc_", "rozl_obchodnic", "jimb_", "pozd_jimbo_"))
        or any(tok in vpl for tok in ("minihry", "reakce_na_stav_hrace", "/haggle", "/bath"))
    )
    is_open_world = is_herald or is_pillory_bark or (not is_rozh_dialogue) and any(
        tok in vpl
        for tok in (
            "open_world", "ambient", "bark", "crime", "combat",
            "random_events", "hlasatel", "crowd", "chatter", "reaction",
        )
    )

    # 1. Protagonist detection: tmck_ voice actor OR speaker-slot token (never arbitrary substring like _jindro_)
    is_protagonist = False
    spk_conf = "inferred"
    spk_origin = "key_hint"
    if actor_prefix == "tmck":
        is_protagonist = True
        spk_conf = "confirmed"
        spk_origin = "voice_actor_hint"
    elif (not actor_prefix) and any(tok in {"henry", "jindr", "jindrich"} for tok in spk_tokens):
        is_protagonist = True
        spk_conf = "inferred"
        spk_origin = "key_hint"

    if is_protagonist:
        if is_quick_ctx:
            src_kind = "quick_interaction"
            itype = "quick_interaction"
        elif "open_world" in vpl or "self" in vpl or "monolog" in vpl or "boj_a_zraneni" in vpl or "lore_dialog" in vpl:
            src_kind = "hero_self"
            itype = "hero_monologue"
        else:
            src_kind = "conversation"
            itype = "dialogue_speech"
        return {
            "role": "protagonist",
            "source_kind": src_kind,
            "interaction_type": itype,
            "speaker_id": "hero:henry",
            "speaker_confidence": spk_conf,
            "speaker_origin": spk_origin,
            "voice_actor_prefix": actor_prefix,
            "speaker_unresolved": False,
            "grouping_confidence": "key_matched",
            "scene_group": scene_group,
            "speaker_ru": "Генри (Герой)",
            "speaker_en": "Henry (Hero)",
            "speaker_cs": "Jindřich (Hrdina)",
            "speaker_pl": "Henryk (Bohater)",
        }

    # 2. Known NPC speaker-slot matching (skip protagonist pattern here!)
    for needles, role, names, default_kind in SPEAKER_PATTERNS[1:]:
        if any(tok.startswith(n) or tok == n for tok in spk_tokens for n in needles) or (
            role == "npc" and default_kind == "quick_interaction" and any(n in tkl for n in needles)
        ):
            if is_quick_ctx or default_kind == "quick_interaction":
                src_kind = "quick_interaction"
                itype = "quick_interaction"
            elif is_dialogue_greeting and default_kind == "ambient_npc":
                src_kind = "conversation"
                itype = "dialogue_speech"
            elif is_open_world and default_kind == "conversation":
                src_kind = "ambient_npc"
                itype = "ambient_speech"
            else:
                src_kind = default_kind
                itype = "dialogue_speech" if src_kind == "conversation" else "ambient_speech"
            return {
                "role": "npc" if (is_dialogue_greeting and role == "ambient") else role,
                "source_kind": src_kind,
                "interaction_type": itype,
                "speaker_id": f"npc:{needles[0]}",
                "speaker_confidence": "inferred",
                "speaker_origin": "key_hint",
                "voice_actor_prefix": actor_prefix,
                "speaker_unresolved": False,
                "grouping_confidence": "key_matched",
                "scene_group": scene_group,
                "speaker_ru": names[0],
                "speaker_en": names[1],
                "speaker_cs": names[2],
                "speaker_pl": names[3],
            }

    # 3. Quick open-world interactions (Ctrl with guard, dog, merchant, dice)
    if is_quick_ctx:
        toks = [p for p in tk.split("_") if len(p) >= 3]
        hint = toks[1] if len(toks) >= 2 and toks[1].isalpha() else ""
        addr_sfx = speaker_address[-4:].upper() if speaker_address and len(speaker_address) >= 4 else ""
        suffix = f" ({hint})" if hint else (f" #{addr_sfx}" if addr_sfx else "")
        return {
            "role": "npc",
            "source_kind": "quick_interaction",
            "interaction_type": "quick_interaction",
            "speaker_id": f"npc:{hint}" if hint else (f"addr:{addr_sfx}" if addr_sfx else "unknown"),
            "speaker_confidence": "inferred" if hint else "ambiguous",
            "speaker_origin": "key_hint" if hint else "unknown",
            "voice_actor_prefix": actor_prefix,
            "speaker_unresolved": not bool(hint),
            "grouping_confidence": "inferred",
            "scene_group": scene_group,
            "speaker_ru": f"NPC{suffix}",
            "speaker_en": f"Speaker{suffix} (NPC)",
            "speaker_cs": f"Mluvčí{suffix} (NPC)",
            "speaker_pl": f"Rozmówca{suffix} (NPC)",
        }

    if is_open_world:
        src_kind = "ambient_npc"
        tag = f" #{speaker_address[-4:].upper()}" if speaker_address and len(speaker_address) >= 4 else ""
        comb_lower = f"{vp} {tk}".lower()
        female_actors = {"sphe", "jand"}
        male_actors = {"aals", "aric", "bmcf", "ccla", "dbro", "dcol", "dzap", "gand", "ggud", "jbea", "jcom", "jpres", "lcar", "mbis", "pdea", "rris", "sbar"}
        # Role/profession tokens matching Russian KCD2 localization (text_ui_soul.xml)
        role_tokens = (
            ("kucharka", ("Кухарка", "Cook", "Kuchařka", "Kucharka")),
            ("hospodska", ("Корчемница", "Innkeeper", "Hospodská", "Karczmarka")),
            ("hospodsky", ("Корчмарь", "Innkeeper", "Hospodský", "Karczmarz")),
            ("obchodnik", ("Торговец", "Merchant", "Obchodník", "Kupiec")),
            ("vyvolavan", ("Зазывала", "Crier", "Vyvolávač", "Wywoływacz")),
            ("hlasatel", ("Глашатай", "Herald", "Hlasatel", "Herold")),
            ("strazny", ("Стражник", "Guard", "Strážný", "Strażnik")),
            ("rychtar", ("Рихтарж", "Bailiff", "Rychtář", "Wójt")),
            ("kovar", ("Кузнец", "Blacksmith", "Kovář", "Kowal")),
            ("mlynarka", ("Мельничиха", "Miller", "Mlynářka", "Młynarka")),
            ("mlynar", ("Мельник", "Miller", "Mlynář", "Młynarz")),
            ("lazebnice", ("Банщица", "Bathmaid", "Lazebnice", "Łaziebna")),
            ("pekar", ("Пекарь", "Baker", "Pekař", "Piekarz")),
            ("zakaznik", ("Посетитель", "Customer", "Zákazník", "Klient")),
            ("sedlak", ("Крестьянин", "Peasant", "Sedlák", "Chłop")),
            ("selka", ("Крестьянка", "Peasant", "Selka", "Chłopka")),
            ("mnich", ("Монах", "Monk", "Mnich", "Mnich")),
            ("knez", ("Священник", "Priest", "Kněz", "Ksiądz")),
        )
        matched_role = None
        for tok, labels in role_tokens:
            if f"_{tok}" in comb_lower or f"{tok}_" in comb_lower:
                matched_role = labels
                break
        if matched_role:
            ru_town, en_town, cs_town, pl_town = matched_role
        else:
            is_female = (actor_prefix in female_actors) or any(
                ft in comb_lower for ft in ("_zena", "zena_", "_baba", "_devka", "_divka", "_holka", "_pani")
            )
            is_male = (not is_female) and (
                (actor_prefix in male_actors) or any(mt in comb_lower for mt in ("_muz", "muz_"))
            )
            ru_town = "Горожанка" if is_female else ("Горожанин" if is_male else "Житель")
            en_town = "Townswoman" if is_female else ("Townsman" if is_male else "Resident")
            cs_town = "Měšťanka" if is_female else ("Měšťan" if is_male else "Obyvatel")
            pl_town = "Mieszczka" if is_female else ("Mieszczanin" if is_male else "Mieszkaniec")
        return {
            "role": "ambient",
            "source_kind": src_kind,
            "interaction_type": "ambient_speech",
            "speaker_id": f"addr:{speaker_address[-4:].upper()}" if speaker_address and len(speaker_address) >= 4 else "unknown",
            "speaker_confidence": "ambiguous",
            "speaker_origin": "unknown",
            "voice_actor_prefix": actor_prefix,
            "speaker_unresolved": True,
            "grouping_confidence": "inferred",
            "scene_group": scene_group,
            "speaker_ru": f"{ru_town}{tag} (Фон)",
            "speaker_en": f"{en_town}{tag} (Ambient)",
            "speaker_cs": f"{cs_town}{tag} (Okolí)",
            "speaker_pl": f"{pl_town}{tag} (Tło)",
        }

    # 4. Conversation fallback: extract speaker token or ephemeral address suffix
    toks = [p for p in tk.split("_") if len(p) >= 3]
    hint = toks[1] if len(toks) >= 2 and toks[1].isalpha() else ""
    addr_sfx = speaker_address[-4:].upper() if speaker_address and len(speaker_address) >= 4 else ""
    suffix = f" ({hint})" if hint else (f" #{addr_sfx}" if addr_sfx else "")
    return {
        "role": "npc",
        "source_kind": "conversation",
        "interaction_type": "dialogue_speech",
        "speaker_id": f"npc:{hint}" if hint else (f"addr:{addr_sfx}" if addr_sfx else "unknown"),
        "speaker_confidence": "inferred",
        "speaker_origin": "key_hint" if hint else "unknown",
        "voice_actor_prefix": actor_prefix,
        "speaker_unresolved": True,
        "grouping_confidence": "inferred",
        "scene_group": scene_group,
        "speaker_ru": f"NPC{suffix}",
        "speaker_en": f"Speaker{suffix} (NPC)",
        "speaker_cs": f"Mluvčí{suffix} (NPC)",
        "speaker_pl": f"Rozmówca{suffix} (NPC)",
    }

