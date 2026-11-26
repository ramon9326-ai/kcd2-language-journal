"""Start the usual Desktop with an optional observer on its dialogue viewport."""

import argparse
import json
from pathlib import Path
import sys
import time

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from desktop import app as desktop


class ViewportObserver(QObject):
    def __init__(self, window, stream):
        super().__init__(window)
        self.window = window
        self.list = window.ev_list
        self.stream = stream
        self.seen = set()
        self.scheduled = False
        self.list.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Paint and not self.scheduled:
            self.scheduled = True
            QTimer.singleShot(0, self.sample)
        return False

    def sample(self):
        self.scheduled = False
        if not self.list.isVisible() or self.window.isMinimized():
            return
        observed = time.perf_counter_ns()
        viewport = self.list.viewport().rect()
        for row in range(self.list.count()):
            item = self.list.item(row)
            if not viewport.intersects(self.list.visualItemRect(item)):
                continue
            value = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(value, dict):
                continue
            if "_events" in value:
                self.record("conversation_count_visible", value["_events"], observed)
            else:
                self.record("replica_visible", [value], observed)
        self.stream.flush()

    def record(self, kind, events, observed):
        for event in events:
            uid = event.get("event_uid")
            if uid and (kind, uid) not in self.seen:
                self.seen.add((kind, uid))
                self.stream.write(json.dumps({"kind": kind, "event_uid": uid,
                                              "observed_ns": observed}) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--test-db", type=Path, help="Existing isolated P0 journal database")
    parser.add_argument("--follow-first-dialogue", action="store_true",
                        help="Open the first dialogue group in a fresh test journal")
    args = parser.parse_args()
    if args.test_db is not None:
        args.test_db = args.test_db.resolve()
        if ((PROJECT / "logs").resolve() not in args.test_db.parents
                or not args.test_db.is_file()
                or not (args.test_db.parent / "profile.json").is_file()):
            parser.error("--test-db must belong to a P0 run directory")
    if args.follow_first_dialogue and args.test_db is None:
        parser.error("Automatic dialogue selection requires --test-db")
    base_window = desktop.MainWindow
    with args.out.open("x", encoding="utf-8") as stream:
        class TracedWindow(base_window):
            def __init__(self):
                self._trace_in_sync = False
                if args.test_db is not None:
                    super().__init__(db_path=args.test_db, migrate_legacy=False)
                    self.setWindowTitle("KCD2 Language Journal Desktop — диагностический профиль P0")
                else:
                    super().__init__()
                self._diagnostic_viewport = ViewportObserver(self, stream)

            def _ensure_supervisor_running(self, **kwargs):
                if args.test_db is None:
                    return super()._ensure_supervisor_running(**kwargs)

            def _on_db_sync_tick(self):
                self._trace_in_sync = True
                try:
                    super()._on_db_sync_tick()
                finally:
                    self._trace_in_sync = False

            def refresh_all(self):
                detected = time.perf_counter_ns() if self._trace_in_sync else None
                old_uids = {ev["event_uid"] for ev in self.events if ev.get("event_uid")}
                super().refresh_all()
                if detected is None:
                    return
                new = [ev for ev in self.events if ev.get("event_uid") and ev["event_uid"] not in old_uids]
                for ev in new:
                    stream.write(json.dumps({"kind": "desktop_detected", "event_uid": ev["event_uid"],
                                             "observed_ns": detected}) + "\n")
                if args.follow_first_dialogue and self._feed_group_key is None:
                    first = next((ev["event_uid"] for ev in new if ev["source_kind"] == "conversation"), None)
                    if first:
                        for index in range(self.ev_list.count()):
                            item = self.ev_list.item(index)
                            data = item.data(Qt.ItemDataRole.UserRole)
                            if isinstance(data, dict) and any(
                                ev.get("event_uid") == first for ev in data.get("_events", [])
                            ):
                                self._on_feed_item_clicked(item)
                                break
                if args.follow_first_dialogue:
                    self.ev_list.scrollToTop()
                stream.flush()

        desktop.MainWindow = TracedWindow
        sys.argv = sys.argv[:1]
        desktop.main()


if __name__ == "__main__":
    main()
