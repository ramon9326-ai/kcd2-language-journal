#!/usr/bin/env python3
"""Read existing KCD2 capture channels and compare them outside the journal."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time
from uuid import uuid4


PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "tools"))
from parse_speaklog import ENTRY
from voice_packs import GAME_DEFAULT


SUBTITLE_TOKEN = re.compile(r"@[A-Za-z0-9_]+")
LOG_TIME = re.compile(r"^\[([^\]]+)\]")
SUPERVISOR_METRICS = re.compile(
    r"SUPERVISOR_INGESTED_SPEAKLOG count=(\d+).*?"
    r"read_ms=([\d.]+) parse_ms=([\d.]+) db_ms=([\d.]+) export_ms=([\d.]+)"
)
SCENE_MARKER = re.compile(r"\[LJ_DIRECT_SCENE\] (\d+) (\d+) (\S+) (\S+) ?(.*)$")
MAX_LINE_BYTES = 1024 * 1024


def decode(source, raw):
    if source == "scene":
        match = SCENE_MARKER.search(raw)
        if match:
            return {"probe_run": int(match[1]), "probe_sequence": int(match[2]),
                    "state": match[3], "actor_handle": match[4],
                    "dialog_request_source_name": match[5] if match[5] not in ("", "-") else None}
        return None
    if source in {"subtitle", "choice"}:
        row = json.loads(raw)
        if not isinstance(row, dict):
            raise ValueError("Expected a JSON object")
        if source == "subtitle":
            label = str(row.get("text") or "")
            return {
                "source_time": row.get("ts"),
                "text_key": label[1:] if SUBTITLE_TOKEN.fullmatch(label) else None,
                "text_arg": label,
                "speaker_arg": row.get("speaker"),
                "is_player": row.get("is_player"),
            }
        options = row.get("options")
        if not isinstance(options, list):
            raise ValueError("Expected an options array")
        index = row.get("selected_idx")
        has_index = type(index) is int and 0 <= index < len(options)
        status = row.get("status")
        if status not in {"confirmed", "cancelled"}:
            status = "confirmed" if row.get("confirmed") is True else "uncertain"
        return {
            "source_time": row.get("ts"),
            "choice_status": status,
            "reported_index": index,
            "options": options,
            "option_at_index": options[index] if has_index else None,
        }
    if source == "supervisor":
        match = SUPERVISOR_METRICS.search(raw)
        if match:
            fields = ("read_ms", "parse_ms", "db_ms", "export_ms")
            return {"count": int(match[1]), **dict(zip(fields, map(float, match.groups()[1:])))}
        return None
    match = ENTRY.search(raw)
    if match:
        stamp = LOG_TIME.match(raw)
        return {
            "source_time": stamp[1] if stamp else None,
            "text_key": match["key"] or None,
            "voice_path": match["path"] or None,
            "speaker_address_ephemeral": match["address"] or None,
            "worker_thread": bool(match["worker"]),
        }
    return None


class Reader:
    """Keep byte offsets and retain incomplete lines across polling cycles."""

    def __init__(self, source, path, run_uid, historical):
        self.source = source
        self.path = path
        self.run_uid = run_uid
        self.historical = historical
        self.offset = 0
        self.identity = None
        self.epoch = 0
        self.has_polled = False
        self.skip_partial = False
        self.issues = Counter()

    def poll(self):
        try:
            stream = self.path.open("rb")
        except FileNotFoundError:
            self.has_polled = True
            return
        except OSError:
            self.issues["open_error"] += 1
            return
        with stream:
            stat = os.fstat(stream.fileno())
            identity = (stat.st_dev, stat.st_ino)
            if self.identity is not None and (identity != self.identity or stat.st_size < self.offset):
                self.offset = 0
                self.skip_partial = False
                self.epoch += 1
                self.issues["file_reset"] += 1
            if not self.has_polled and not self.historical:
                stream.seek(max(0, stat.st_size - 1))
                if stream.read(1) == b"\n":
                    self.offset = stat.st_size
                else:
                    # Skip completion of a pre-existing partial line.
                    self.offset = stat.st_size
                    if stat.st_size:
                        self.issues["initial_partial_line"] += 1
                        self.epoch += 1
                        self.skip_partial = True
            self.has_polled = True
            self.identity = identity
            stream.seek(self.offset)
            while self.offset < stat.st_size:
                raw = stream.readline(min(stat.st_size - self.offset, MAX_LINE_BYTES + 1))
                if len(raw) > MAX_LINE_BYTES:
                    self.issues["oversized_line"] += 1
                    self.offset += len(raw)
                    self.skip_partial = not raw.endswith(b"\n")
                    continue
                if not raw.endswith(b"\n"):
                    if self.skip_partial:
                        self.offset += len(raw)
                    return
                start = self.offset
                self.offset += len(raw)
                observed = None if self.historical else time.perf_counter_ns()
                wall = None if self.historical else time.time_ns()
                if self.skip_partial:
                    self.skip_partial = False
                    continue
                try:
                    event = decode(self.source, raw.decode("utf-8-sig").strip())
                except (UnicodeError, ValueError):
                    self.issues["decode_error"] += 1
                    continue
                if event is not None:
                    yield {
                        "uid": f"{self.run_uid}:{self.source}:{self.epoch}:{start}",
                        "source": self.source,
                        "offset": start,
                        "observed_ns": observed,
                        "observed_wall_ns": wall,
                        **event,
                    }


def timestamp(value):
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is None:
                return (stamp - datetime(1970, 1, 1)).total_seconds()
        except ValueError:
            pass
    return None


def distribution(values):
    if not values:
        return None
    values = sorted(values)
    return {
        "n": len(values),
        "min": round(values[0], 3),
        "median": round(statistics.median(values), 3),
        "p95": round(values[math.ceil(len(values) * 0.95) - 1], 3),
        "max": round(values[-1], 3),
    }


def compare(events, since, until, window):
    indexed = defaultdict(list)
    selected = []
    for row in events:
        when = timestamp(row.get("source_time"))
        if row["source"] not in {"supervisor", "scene"} and (
            (since is not None and (when is None or when < since))
            or (until is not None and (when is None or when >= until))
        ):
            continue
        selected.append(row)
        key = row.get("text_key")
        if key and when is not None:
            indexed[row["source"], key].append((when, row["uid"]))
    for rows in indexed.values():
        rows.sort()

    def candidates(row, other):
        when = timestamp(row.get("source_time"))
        if when is None or not row.get("text_key"):
            return []
        rows = indexed[other, row["text_key"]]
        lo = bisect_left(rows, (when - window, ""))
        hi = bisect_right(rows, (when + window, chr(0x10FFFF)))
        return [uid for _, uid in rows[lo:hi]]

    by_uid = {row["uid"]: row for row in selected}
    channels = {source: [row for row in selected if row["source"] == source]
                for source in ("subtitle", "speaklog", "choice", "supervisor", "scene")}
    pairs = []
    statuses = {}
    for source, other in (("subtitle", "speaklog"), ("speaklog", "subtitle")):
        outcomes = Counter()
        for row in channels[source]:
            if not row["text_key"] or timestamp(row.get("source_time")) is None:
                outcomes["no_key_or_time"] += 1
                continue
            matches = candidates(row, other)
            if not matches:
                outcomes["no_candidate"] += 1
                continue
            if len(matches) != 1 or candidates(by_uid[matches[0]], source) != [row["uid"]]:
                outcomes["ambiguous"] += 1
                continue
            outcomes["paired"] += 1
            if source == "subtitle":
                pairs.append((row, by_uid[matches[0]]))
        statuses[source] = dict(outcomes)

    source_delta = [(timestamp(sub["source_time"]) - timestamp(voice["source_time"])) * 1000
                    for sub, voice in pairs]
    observer_delta = [(sub["observed_ns"] - voice["observed_ns"]) / 1_000_000
                      for sub, voice in pairs
                      if sub["observed_ns"] is not None and voice["observed_ns"] is not None]
    voice_categories = Counter()
    unpaired_categories = Counter()
    paired_voice_uids = {voice["uid"] for _, voice in pairs}
    for voice in channels["speaklog"]:
        path = (voice.get("voice_path") or "").replace("\\", "/").lower()
        parts = path.split("/")
        category = parts[2] if len(parts) > 2 and parts[:2] == ["localization", "dialog"] else "other"
        voice_categories[category] += 1
        if voice["uid"] not in paired_voice_uids:
            unpaired_categories[category] += 1
    return {
        "counts": {source: len(rows) for source, rows in channels.items()},
        "correlation_window_seconds": window,
        "correlation": statuses,
        "subtitle_speaker_arg_present": sum(bool(row["speaker_arg"]) for row in channels["subtitle"]),
        "subtitle_player_count": sum(row["is_player"] is True for row in channels["subtitle"]),
        "paired_with_voice_path": sum(bool(voice["voice_path"]) for _, voice in pairs),
        "repeated_text_keys": {
            source: sum(n > 1 for n in Counter(row["text_key"] for row in channels[source]
                                               if row["text_key"]).values())
            for source in ("subtitle", "speaklog")
        },
        "speaklog_path_categories": dict(voice_categories),
        "speaklog_unpaired_path_categories": dict(unpaired_categories),
        "choice_statuses": dict(Counter(row["choice_status"] for row in channels["choice"])),
        "scene_states": dict(Counter(row["state"] for row in channels["scene"])),
        "subtitle_minus_speaklog_source_wall_ms": distribution(source_delta),
        "subtitle_minus_speaklog_observer_ms": distribution(observer_delta),
        "supervisor_batch_phase_ms": {
            field: distribution([row[field] for row in channels["supervisor"]])
            for field in ("read_ms", "parse_ms", "db_ms", "export_ms")
        },
        "pair_uids": [[sub["uid"], voice["uid"]] for sub, voice in pairs],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("replay", "watch"))
    parser.add_argument("--game", type=Path, default=GAME_DEFAULT)
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument("--since", help="Include records at or after this local ISO timestamp")
    parser.add_argument("--until", help="Exclude records at or after this local ISO timestamp")
    parser.add_argument("--label", help="Scenario label for the diagnostic report")
    parser.add_argument("--window", type=float, default=2.0)
    parser.add_argument("--seconds", type=float, default=120.0)
    parser.add_argument("--poll-ms", type=float, default=20.0)
    args = parser.parse_args()
    since, until = timestamp(args.since), timestamp(args.until)
    if (args.since and since is None) or (args.until and until is None):
        parser.error("Use local ISO timestamps without a timezone suffix")
    if since is not None and until is not None and since >= until:
        parser.error("--since must precede --until")
    if not all(math.isfinite(v) and v > 0 for v in (args.window, args.seconds, args.poll_ms)):
        parser.error("--window, --seconds and --poll-ms must be finite and positive")
    if args.mode == "replay" and (since is None or until is None):
        parser.error("Replay requires an explicit --since and --until window")

    game = args.game.resolve()
    out = args.out.resolve()
    if out == game or game in out.parents or PROJECT / "storage" in (out, *out.parents):
        parser.error("Choose an output directory outside the game and production storage")
    out.mkdir(parents=True, exist_ok=False)
    mod = game / "Mods" / "lj_uiprobe"
    bins = sorted((game / "Bin").glob("*/KCD2_SoundFramework.log"))
    if len(bins) != 1:
        parser.error(f"Expected precisely one Sound Framework log, found {len(bins)}")
    run_uid = uuid4().hex
    paths = {
        "subtitle": mod / "lj_subtitles.jsonl",
        "speaklog": bins[0],
        "choice": mod / "lj_dialog_choices.jsonl",
    }
    # Legacy Supervisor rows have no source timestamp, so only watch fresh batches.
    if args.mode == "watch":
        paths["supervisor"] = PROJECT / "storage" / "supervisor.log"
        paths["scene"] = game / "kcd.log"
    readers = [Reader(source, path, run_uid, args.mode == "replay")
               for source, path in paths.items()]
    events = []
    with (out / "events.jsonl").open("x", encoding="utf8") as stream:
        deadline = time.perf_counter() + args.seconds
        cycle = 0
        try:
            while True:
                order = readers if cycle % 2 == 0 else list(reversed(readers))
                for reader in order:
                    for event in reader.poll():
                        when = timestamp(event.get("source_time"))
                        if event["source"] not in {"supervisor", "scene"} and (
                            (since is not None and (when is None or when < since))
                            or (until is not None and (when is None or when >= until))
                        ):
                            continue
                        events.append(event)
                        stream.write(json.dumps(event, ensure_ascii=False) + "\n")
                stream.flush()
                if args.mode == "replay" or time.perf_counter() >= deadline:
                    break
                if cycle == 0:
                    print(f"READY {out}", flush=True)
                cycle += 1
                time.sleep(args.poll_ms / 1000)
        except KeyboardInterrupt:
            pass
    result = compare(events, since, until, args.window)
    result.update({
        "run_uid": run_uid, "mode": args.mode, "label": args.label,
        "since": args.since, "until": args.until,
        "observer_poll_ms": args.poll_ms if args.mode == "watch" else None,
        "reader_issues": {reader.source: dict(reader.issues) for reader in readers},
        "inputs": {source: str(path) for source, path in paths.items()},
    })
    with (out / "report.json").open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(f"{out} {result['counts']}", flush=True)


if __name__ == "__main__":
    main()
