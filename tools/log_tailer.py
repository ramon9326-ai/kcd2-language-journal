"""Resilient non-blocking log file tailer with checkpointing."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

class ResilientLogTailer:
    """Non-blocking file tailer that survives missing files, rotations, and truncations."""

    def __init__(
        self,
        path: Path,
        label: str,
        start_at_eof: bool = True,
        checkpoint_path: Path | None = None,
    ) -> None:
        self.path = Path(path)
        self.label = label
        self.start_at_eof = start_at_eof
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path else None
        self.fh = None
        self.ino: int | None = None
        self.pending = b""
        self.waiting_logged = False
        self._committed_offset: int = 0

    def save_checkpoint(self) -> None:
        """Persist confirmed byte offset + inode only after durable SQLite commit."""
        if not self.checkpoint_path or self.fh is None or self.ino is None:
            return
        try:
            pos = max(0, self.fh.tell() - len(self.pending))
            self._committed_offset = pos
            self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.checkpoint_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"ino": self.ino, "offset": pos}),
                encoding="utf-8",
            )
            os.replace(tmp, self.checkpoint_path)
        except OSError:
            pass

    def close(self) -> None:
        if self.fh is not None:
            try:
                self.fh.close()
            except OSError:
                pass
            self.fh = None
        self.ino = None
        self.pending = b""

    def _open_if_ready(self, reset_reason: str | None = None) -> bool:
        if not self.path.is_file():
            if not self.waiting_logged:
                print(f"SUPERVISOR_LOG_WAITING label={self.label} path={self.path}", flush=True)
                self.waiting_logged = True
            return False
        self.waiting_logged = False
        fh = self.path.open("rb")
        stat = os.fstat(fh.fileno())
        if self.start_at_eof:
            fh.seek(0, 2)
            pos = fh.tell()
            if pos:
                fh.seek(pos - 1)
                self.pending = b"" if fh.read(1) == b"\n" else b"\x00"
            else:
                self.pending = b""
        else:
            self.pending = b""
            if self.checkpoint_path and self.checkpoint_path.is_file():
                try:
                    cp = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
                    cp_ino = int(cp.get("ino") or 0)
                    cp_off = int(cp.get("offset") or 0)
                    if cp_ino == stat.st_ino and 0 <= cp_off <= stat.st_size:
                        fh.seek(cp_off)
                        self._committed_offset = cp_off
                except (OSError, ValueError, TypeError):
                    pass
        self.fh = fh
        self.ino = stat.st_ino
        if reset_reason:
            print(f"SUPERVISOR_LOG_RECOVERED label={self.label} reason={reset_reason}", flush=True)
        return True

    def poll_lines(self) -> list[str]:
        """Return newly completed UTF-8 lines, recovering transparently on truncation/rotation."""
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            if self.fh is not None:
                self.close()
                print(f"SUPERVISOR_LOG_MISSING label={self.label}", flush=True)
            else:
                self._open_if_ready()
            return []

        if self.fh is None:
            if not self._open_if_ready():
                return []
            stat = self.path.stat()

        pos = self.fh.tell()
        if stat.st_ino != self.ino:
            self.close()
            self._open_if_ready(reset_reason="rotated")
            return []
        if stat.st_size < pos:
            self.close()
            self._open_if_ready(reset_reason="truncated")
            return []

        out: list[str] = []
        while True:
            chunk = self.fh.read(65536)
            if not chunk:
                break
            self.pending += chunk
            if len(self.pending) > 1024 * 1024:
                self.pending = b""
                break
            parts = self.pending.split(b"\n")
            self.pending = parts.pop()
            for raw_line in parts:
                if raw_line.startswith(b"\x00"):
                    continue
                out.append(raw_line.decode("utf-8", errors="replace").rstrip("\r"))
        return out
