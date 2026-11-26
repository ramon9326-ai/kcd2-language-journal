"""Pair diagnostic capture events while preserving every source record."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from observe import timestamp


def scope(row, capture_id):
    return (row.get("session_id") or capture_id, row.get("profile_id"),
            row.get("playthrough_id"), row.get("history_generation"))


def compatible(left, right):
    # Only fields from the same namespace may constrain a match. A HUD label
    # and a process address have no proven mapping.
    for key in ("occurrence_id", "speaker_id", "dialogue_session_id", "voice_path", "is_player"):
        a, b = left.get(key), right.get(key)
        if a is not None and b is not None and a != "" and b != "" and a != b:
            return False
    return True


def correlate(records, capture_id, window_ms=100):
    if not capture_id:
        raise ValueError("A known game capture scope is required")
    by_uid = {}
    repeated_delivery = 0
    for row in records:
        uid = row["uid"]
        if uid in by_uid:
            if by_uid[uid] != row:
                raise ValueError(f"Conflicting payload for source UID {uid}")
            repeated_delivery += 1
        else:
            by_uid[uid] = row

    voice_keys = defaultdict(list)
    voice_ids = defaultdict(list)
    subtitles = []
    for uid, row in by_uid.items():
        if row["source"] == "subtitle":
            subtitles.append(uid)
        elif row["source"] == "speaklog":
            namespace = scope(row, capture_id)
            if row.get("text_key"):
                voice_keys[namespace, row["text_key"]].append(uid)
            if row.get("occurrence_id"):
                voice_ids[namespace, row["occurrence_id"]].append(uid)

    exact = defaultdict(list)
    candidates = defaultdict(list)
    reverse_exact = defaultdict(list)
    reverse_candidates = defaultdict(list)
    for uid in subtitles:
        sub = by_uid[uid]
        namespace = scope(sub, capture_id)
        occurrence = sub.get("occurrence_id")
        if occurrence:
            for voice_uid in voice_ids[namespace, occurrence]:
                if compatible(sub, by_uid[voice_uid]):
                    exact[uid].append(voice_uid)
                    reverse_exact[voice_uid].append(uid)
        if exact[uid] or not sub.get("text_key"):
            continue
        ts = timestamp(sub.get("source_time"))
        if ts is None:
            continue
        for voice_uid in voice_keys[namespace, sub["text_key"]]:
            voice = by_uid[voice_uid]
            tv = timestamp(voice.get("source_time"))
            if tv is not None and round(abs(ts - tv) * 1000, 3) <= window_ms and compatible(sub, voice):
                candidates[uid].append(voice_uid)
                reverse_candidates[voice_uid].append(uid)

    links = []
    categories = Counter()
    matched_voices = set()
    for uid in subtitles:
        if len(exact[uid]) == 1:
            match = exact[uid][0]
            observations = [by_uid[other] for other in reverse_exact[match]]
            conflicting = any(len({row.get(field) for row in observations
                                   if row.get(field) not in (None, "")}) > 1
                              for field in ("text_key", "speaker_arg", "speaker_id",
                                            "is_player", "dialogue_session_id"))
            if conflicting:
                match, status = None, "ambiguous"
            else:
                status = "occurrence_id" if len(observations) == 1 else "repaint_same_occurrence_id"
        elif exact[uid]:
            match, status = None, "ambiguous"
        elif len(candidates[uid]) == 1 and len(reverse_candidates[candidates[uid][0]]) == 1:
            match = candidates[uid][0]
            if reverse_exact[match]:
                match, status = None, "ambiguous"
            else:
                status = "candidate_key_time"
        else:
            match, status = None, "ambiguous" if candidates[uid] else "subtitle_only"
        links.append({"subtitle_uid": uid, "voice_uid": match, "status": status,
                      "candidate_uids": exact[uid] or candidates[uid]})
        categories[status] += 1
        if match is not None:
            matched_voices.add(match)

    voices = {uid for uid, row in by_uid.items() if row["source"] == "speaklog"}
    categories["speaklog_only"] = len(voices - matched_voices - set(reverse_exact) - set(reverse_candidates))
    categories["speaklog_ambiguous"] = len((set(reverse_exact) | set(reverse_candidates)) - matched_voices)
    return {
        "capture_id": capture_id,
        "window_ms": window_ms,
        "source_counts": dict(Counter(row["source"] for row in by_uid.values())),
        "status_counts": dict(categories),
        "repeated_deliveries": repeated_delivery,
        "links": links,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    parser.add_argument("--capture-id", required=True, help="Operator-confirmed single game session")
    parser.add_argument("--window-ms", type=int, default=100)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.window_ms <= 0:
        parser.error("--window-ms must be positive")
    with args.events.open(encoding="utf-8") as source:
        result = correlate((json.loads(line) for line in source), args.capture_id, args.window_ms)
    with args.out.open("x", encoding="utf-8") as dest:
        json.dump(result, dest, ensure_ascii=False, indent=2)
    print(json.dumps(result["status_counts"]))


if __name__ == "__main__":
    main()
