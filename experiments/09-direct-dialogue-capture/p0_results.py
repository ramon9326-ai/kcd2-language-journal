"""Compare disk, Supervisor, SQLite and Desktop marks from one P0 run."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3

from observe import decode, distribution
from timeline import voice_identity


def read_rows(path):
    if not path.is_file():
        return []
    with path.open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream if line.endswith("\n")]


def summarize(root, capture, start_offset=None):
    frames = [event for path in root.glob("desktop*.jsonl") for event in read_rows(path)]
    actions = read_rows(root / "processes.jsonl")
    checkpoint = json.loads((root / "sfw_checkpoint.json").read_text(encoding="utf8"))
    profile = json.loads((root / "profile.json").read_text(encoding="utf8"))
    trace = [event for path in root.glob("supervisor_*.jsonl") for event in read_rows(path)]
    stages = defaultdict(dict)
    for row in sorted(trace + frames, key=lambda e: e["observed_ns"]):
        stages[row["event_uid"]].setdefault(row["kind"], row)

    reads = defaultdict(list)
    for uid, marks in stages.items():
        if (read := marks.get("supervisor_read")) and (voice := decode("speaklog", read["raw"])):
            reads[read["offset"], voice_identity(voice)].append((uid, marks))
    phases = defaultdict(list)
    counts = Counter()
    delivered = set()
    outages = []
    down = None
    for action in actions:
        if action["kind"] == "killed":
            down = action["observed_ns"]
        elif action["kind"] == "start" and down is not None:
            outages.append((down, action["observed_ns"]))
            down = None
    outage_counts = [Counter() for _ in outages]
    sample = []
    if start_offset is None:
        start_offset = min((offset for offset, _ in reads), default=checkpoint["offset"])
    with sqlite3.connect((root / "journal.db").resolve().as_uri() + "?mode=ro", uri=True) as conn:
        saved = {
            uid: (pid, ptid, sid)
            for uid, pid, ptid, sid in conn.execute(
                "SELECT event_uid,profile_id,playthrough_id,session_id FROM events"
            )
        }
    target = tuple(profile[key] for key in ("profile_id", "playthrough_id", "session_id"))
    for event in capture:
        if event["source"] != "speaklog":
            continue
        start = event["observed_ns"]
        matches = reads[event["offset"], voice_identity(event)]
        in_committed_range = start_offset <= event["offset"] < checkpoint["offset"]
        if in_committed_range:
            counts["expected_through_checkpoint"] += 1
        outage = next((outage_counts[i] for i, (lo, hi) in enumerate(outages) if lo <= start < hi), None)
        if outage is not None:
            outage["on_disk"] += 1
        if len(matches) != 1:
            if in_committed_range:
                counts["not_uniquely_read"] += 1
            if outage is not None:
                outage["not_uniquely_observed"] += 1
            continue
        uid, marks = matches[0]
        if uid in delivered:
            counts["repeated_observation"] += 1
            continue
        delivered.add(uid)
        counts["supervisor_matched"] += 1
        if uid not in saved:
            counts["not_in_isolated_db" if in_committed_range else "still_unacknowledged"] += 1
            continue
        if saved[uid] != target:
            counts["wrong_scope"] += 1
            continue
        counts["correct_scope"] += 1
        if outage is not None:
            outage["saved_correct_scope"] += 1
        stamps = {label: mark["observed_ns"] for label, mark in marks.items()}
        stamps["disk_read"] = start
        sample.append({"event_uid": uid, "text_key": event.get("text_key"),
                       "offset": event["offset"], "stages_ns": stamps})
        for first, last in (
            ("disk_read", "supervisor_read"), ("supervisor_read", "sqlite_commit"),
            ("sqlite_commit", "desktop_detected"), ("desktop_detected", "replica_visible"),
            ("disk_read", "replica_visible"),
        ):
            if first in stamps and last in stamps:
                phases[f"{first}_to_{last}"].append((stamps[last] - stamps[first]) / 1e6)
    return {
        "counts": dict(counts), "outages": [dict(c) for c in outage_counts],
        "desktop_text_rows": sum("replica_visible" in r["stages_ns"] for r in sample),
        "sqlite_total": len(saved), "sqlite_not_linked_to_disk_sample": len(saved.keys() - delivered),
        "start_offset": start_offset,
        "stages_ms": {k: distribution(v) for k, v in phases.items()},
        "checkpoint_offset": checkpoint["offset"], "checkpoint_pending": "pending" in checkpoint,
        "samples": sample,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--disk", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--start-offset", type=int)
    args = parser.parse_args()
    result = summarize(args.run, read_rows(args.disk), args.start_offset)
    with args.out.open("x", encoding="utf8") as out:
        json.dump(result, out, indent=2, ensure_ascii=False)
    print(json.dumps({k: v for k, v in result.items() if k != "samples"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
