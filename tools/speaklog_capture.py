"""Read complete SpeakLog batches with a durable byte cursor and capture context."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4


@dataclass
class SpeakLogBatch:
    lines: list[str]
    uids: list[str]
    offsets: list[int]
    context: dict
    record_ambient: bool
    read_ns: int
    read_ms: float


class SpeakLogCapture:
    WINDOW = 256
    CHUNK_BYTES = 1024 * 1024

    def __init__(self, path: Path, checkpoint: Path, *, start_at_eof=False, uid_prefix: str = "ev"):
        self.path = path
        self.checkpoint = checkpoint
        self.start_at_eof = start_at_eof
        self.uid_prefix = uid_prefix
        try:
            state = json.loads(checkpoint.read_text(encoding="utf8"))
            self.state = state if isinstance(state, dict) else {}
        except FileNotFoundError:
            self.state = {}
        except (OSError, ValueError) as exc:
            raise OSError(f"Cannot open SpeakLog checkpoint {checkpoint}: {exc}") from exc

    @staticmethod
    def _identity(stream):
        s = os.fstat(stream.fileno())
        birth = getattr(s, "st_birthtime_ns", s.st_ctime_ns if os.name == "nt" else 0)
        return [s.st_dev, s.st_ino, birth], s.st_size

    @classmethod
    def _anchor(cls, stream, offset):
        start = max(0, offset - cls.WINDOW)
        stream.seek(start)
        data = stream.read(offset - start)
        if len(data) != offset - start:
            return None
        return hashlib.sha256(data).hexdigest()

    def _save(self, state):
        self.checkpoint.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.checkpoint.with_name(self.checkpoint.name + ".tmp")
        try:
            with tmp.open("w", encoding="utf8") as stream:
                json.dump(state, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.checkpoint)
        finally:
            tmp.unlink(missing_ok=True)
        self.state = state

    def _matches(self, stream, identity, size):
        offset = self.state["offset"]
        return (identity == self.state["file"] and offset <= size
                and self._anchor(stream, offset) == self.state["anchor"])

    def _open_continuation(self):
        """Find the previous file after a rename, when the logger retained it."""
        candidates = set(self.path.parent.glob(self.path.name + ".*"))
        candidates.update(self.path.parent.glob(self.path.stem + "*.log"))
        for path in sorted(candidates - {self.path}):
            try:
                stream = path.open("rb")
            except OSError:
                continue
            try:
                if self._matches(stream, *self._identity(stream)):
                    return stream
            except OSError:
                pass
            stream.close()
        return None

    def _new_file(self, stream, identity, size):
        old = self.state
        if (old.get("version") != 2 and old.get("ino") == identity[1]
                and isinstance(old.get("offset"), int) and 0 <= old["offset"] <= size):
            offset = old["offset"]
        elif not old and self.start_at_eof:
            # A partial pre-existing record has no safe start at EOF.
            stream.seek(max(0, size - self.CHUNK_BYTES))
            data = stream.read(size - stream.tell())
            newline = data.rfind(b"\n")
            offset = max(0, size - len(data) + newline + 1) if newline >= 0 else 0
        else:
            offset = 0
        file_gen = hashlib.sha256(f"{identity[0]}:{identity[1]}:{identity[2]}".encode("ascii")).hexdigest()[:32]
        state = {"version": 2, "file": identity, "generation": file_gen,
                 "offset": offset, "anchor": self._anchor(stream, offset)}
        if old.get("version") == 2:
            print("SUPERVISOR_SPEAKLOG_REPLACED "
                  f"previous_offset={old['offset']} pending_unavailable={bool(old.get('pending'))}", flush=True)
        self._save(state)

    def poll(self, context: dict, record_ambient: bool) -> SpeakLogBatch | None:
        try:
            current = self.path.open("rb")
        except FileNotFoundError:
            current = None
        try:
            if current is None and self.state.get("version") != 2:
                return None
            if current is not None:
                identity, size = self._identity(current)
                if self.state.get("version") != 2:
                    self._new_file(current, identity, size)
                if self._matches(current, identity, size):
                    return self._read(current, context, record_ambient)
            continuation = self._open_continuation()
            if continuation is not None:
                with continuation:
                    batch = self._read(continuation, context, record_ambient)
                    if batch is not None:
                        return batch
            if current is None:
                return None
            self._new_file(current, identity, size)
            return self._read(current, context, record_ambient)
        finally:
            if current is not None:
                current.close()

    def _read(self, stream, context, record_ambient):
        start = self.state["offset"]
        pending = self.state.get("pending")
        stream.seek(start)
        read_started = time.perf_counter_ns()
        if pending:
            data = stream.read(pending["end"] - start)
            read_ns = time.perf_counter_ns()
            if hashlib.sha256(data).hexdigest() != pending["digest"]:
                raise OSError("Previously staged SpeakLog bytes are unavailable or changed")
        else:
            data = stream.read(self.CHUNK_BYTES)
            end = data.rfind(b"\n") + 1
            if not end:
                if len(data) == self.CHUNK_BYTES:
                    raise OSError("SpeakLog line exceeds the capture batch size")
                return None
            data = data[:end]
            read_ns = time.perf_counter_ns()
            pending = {"end": start + end, "digest": hashlib.sha256(data).hexdigest(),
                       "anchor": self._anchor(stream, start + end),
                       "context": dict(context), "record_ambient": record_ambient}
            self._save({**self.state, "pending": pending})
        lines, uids, offsets = [], [], []
        for raw in data.split(b"\n")[:-1]:
            # Byte offset identifies the log occurrence even for byte-identical records.
            token = f"{self.state['generation']}:{start}:".encode("ascii") + raw
            uids.append(f"{self.uid_prefix}_" + hashlib.sha256(token).hexdigest()[:32])
            lines.append(raw.decode("utf8", errors="replace").removesuffix("\r"))
            offsets.append(start)
            start += len(raw) + 1
        return SpeakLogBatch(lines, uids, offsets, pending["context"], pending["record_ambient"],
                             read_ns, (read_ns - read_started) / 1e6)

    def acknowledge(self):
        pending = self.state["pending"]
        committed = {k: v for k, v in self.state.items() if k != "pending"}
        self._save({**committed, "offset": pending["end"], "anchor": pending["anchor"]})
