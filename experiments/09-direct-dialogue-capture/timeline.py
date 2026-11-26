"""Capture SQLite visibility and compare journal latency across local stages."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import time

from observe import decode, distribution


def watch_db(db, out, seconds, poll_ms):
    # mode=ro and query_only keep the experiment out of journal transactions.
    with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05) as conn:
        conn.execute("PRAGMA query_only=ON")
        revision = conn.execute("PRAGMA data_version").fetchone()[0]
        last = conn.execute("SELECT COALESCE(MAX(rowid),0) FROM events").fetchone()[0]
        deadline = time.perf_counter() + seconds
        print("DB_READY", flush=True)
        while time.perf_counter() <= deadline:
            try:
                current = conn.execute("PRAGMA data_version").fetchone()[0]
                if current != revision:
                    rows = conn.execute(
                        "SELECT rowid,event_uid,raw_line FROM events WHERE rowid>? ORDER BY rowid", (last,)
                    ).fetchall()
                    observed = time.perf_counter_ns()
                    for rowid, uid, raw in rows:
                        if fields := decode("speaklog", raw or ""):
                            out.write(json.dumps({"source": "db", "event_uid": uid,
                                                  "observed_ns": observed, **fields}) + "\n")
                        last = rowid
                    revision = current
                    out.flush()
            except sqlite3.OperationalError as exc:
                out.write(json.dumps({"source": "db_error", "error": str(exc)}) + "\n")
                out.flush()
            time.sleep(poll_ms / 1000)


def voice_identity(event):
    return tuple(event.get(field) for field in
                 ("source_time", "text_key", "voice_path", "speaker_address_ephemeral"))


def source_to_read_ms(event):
    wall = event.get("observed_wall_ns")
    if wall is None:
        return None
    try:
        source = datetime.fromisoformat(event["source_time"])
        if source.tzinfo is not None:
            return None
        return wall / 1e6 - source.timestamp() * 1000
    except (KeyError, TypeError, ValueError, OSError):
        return None


def analyze(capture, database, desktop):
    voice = defaultdict(list)
    stored = defaultdict(list)
    painted = {}
    for event in capture:
        if event["source"] == "speaklog":
            voice[voice_identity(event)].append(event)
    for event in database:
        if event["source"] == "db":
            stored[voice_identity(event)].append(event)
    for event in desktop:
        if event.get("kind") == "replica_visible":
            painted.setdefault(event["event_uid"], event["observed_ns"])
    phases = defaultdict(list)
    counts = Counter()
    for identity, instances in voice.items():
        match = stored[identity]
        if not match:
            counts["not_observed_in_db"] += len(instances)
            continue
        if len(instances) != 1 or len(match) != 1 or not all(identity[:3]):
            counts["ambiguous"] += len(instances)
            continue
        event, db_event = instances[0], match[0]
        start = event.get("observed_ns")
        if start is None:
            counts["no_monotonic_time"] += 1
            continue
        db_end = db_event["observed_ns"]
        phases["speaklog_read_to_sqlite_visible"].append((db_end - start) / 1e6)
        counts["sqlite_matched"] += 1
        source_to_read = source_to_read_ms(event)
        if (end := painted.get(db_event["event_uid"])) is not None:
            phases["speaklog_read_to_desktop_row_paint"].append((end - start) / 1e6)
            phases["sqlite_visible_to_desktop_row_paint"].append((end - db_end) / 1e6)
            if source_to_read is not None:
                phases["speaklog_wall_stamp_to_desktop_row_paint"].append(source_to_read + (end - start) / 1e6)
            counts["desktop_matched"] += 1
    return {"counts": dict(counts),
            "phases_ms": {field: distribution(values) for field, values in phases.items()}}


def load(path):
    if path is None:
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    watch = sub.add_parser("watch-db")
    watch.add_argument("--db", type=Path, required=True)
    watch.add_argument("--out", type=Path, required=True)
    watch.add_argument("--seconds", type=float, default=180.0)
    watch.add_argument("--poll-ms", type=float, default=50.0)
    report = sub.add_parser("report")
    report.add_argument("--capture", type=Path, required=True)
    report.add_argument("--database", type=Path, required=True)
    report.add_argument("--desktop", type=Path)
    report.add_argument("--after-ns", type=int, help="Exclude capture observations before this monotonic time")
    report.add_argument("--before-ns", type=int, help="Exclude capture observations after this monotonic time")
    report.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "watch-db":
        if not (args.seconds > 0 and args.poll_ms > 0) or not args.db.is_file():
            parser.error("Specify an existing SQLite database and positive timing parameters")
        with args.out.open("x", encoding="utf-8") as stream:
            try:
                watch_db(args.db, stream, args.seconds, args.poll_ms)
            except KeyboardInterrupt:
                pass
    else:
        capture = load(args.capture)
        if args.after_ns is not None or args.before_ns is not None:
            capture = [row for row in capture if row.get("observed_ns") is not None
                       and (args.after_ns is None or row["observed_ns"] >= args.after_ns)
                       and (args.before_ns is None or row["observed_ns"] <= args.before_ns)]
        result = analyze(capture, load(args.database), load(args.desktop))
        result["generated_at"] = datetime.now().isoformat(timespec="seconds")
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
        print(json.dumps(result["counts"]))


if __name__ == "__main__":
    main()
