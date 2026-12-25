"""A log of what happened, in which a changed or missing line shows.

Each line carries an HMAC over itself and the line before it. A small signed file next to the log holds the
number of lines, so cutting lines off the end shows too. The lines are readable without the key: record ids,
subsystem names and counts, never document names or text.

Not covered: putting back an older copy of both files, or deleting both. That looks like an older or a new log.
"""
import hashlib
import hmac
import json
import os
import re
import threading
import time
from pathlib import Path

from .vault import write_atomic

MAX_LINE = 4096
MAX_TEXT = 100  # longer than any id or name, too short for a passage of a document
LEFT_OUT = "[left out]"
START = "0" * 64


class AuditError(OSError):
    """The log could not be written. The message is safe to show."""


def _is_plain(value) -> bool:
    return value is None or isinstance(value, (bool, int, float)) or (
        isinstance(value, str) and len(value) <= MAX_TEXT)


def _private(path: str, flags: int) -> int:
    """Readable by this user only from the moment the file exists."""
    return os.open(path, flags, 0o600)


class AuditLog:
    def __init__(self, path: Path, key: bytes):
        self._path = Path(path)
        self._head_path = self._path.with_name(self._path.name + ".head")
        self._key = bytes(key)
        self._mutex = threading.Lock()
        with self._mutex:
            try:
                if not self._path.exists() and not self._head_path.exists():
                    self._write_head(0, START)
                self._drop_torn_line()
                self._intact, _, self._count, self._last = self._check()
            except OSError:
                raise AuditError("The audit log could not be opened") from None

    def record(self, event: str, **fields) -> None:
        """Add a line. A value that could be content (long text, bytes, a structure) is left out."""
        fields = {k: v if _is_plain(v) else LEFT_OUT for k, v in fields.items()}
        with self._mutex:
            body = json.dumps({"n": self._count + 1, "t": round(time.time(), 3),
                               "event": event if _is_plain(event) else LEFT_OUT, "fields": fields})
            if len(body) + 66 > MAX_LINE:
                raise ValueError("Too many audit fields")
            mac = self._mac("line", self._last, body)
            before = None
            try:
                with open(self._path, "ab", opener=_private) as f:
                    before = f.tell()
                    f.write(f"{mac} {body}\n".encode())
                    f.flush()
                    os.fsync(f.fileno())  # before the count: a count ahead of the log looks like tampering
                if self._intact:  # once broken, keep the old count: moving it on would hide the damage
                    self._write_head(self._count + 1, mac)
            except OSError:
                self._take_back(before)
                raise AuditError("The audit log could not be written") from None
            self._count, self._last = self._count + 1, mac

    def _take_back(self, size: int | None) -> None:
        """After a failed write (a full disk), so that half a line is not mistaken for tampering later."""
        try:
            if size is not None:
                os.truncate(self._path, size)
        except OSError:
            pass  # verify() will report it

    def verify(self) -> tuple[bool, str]:
        with self._mutex:
            try:
                ok, message, _, _ = self._check()
            except OSError:
                return False, "The audit log could not be read"
            return ok, message

    def _check(self) -> tuple[bool, str, int, str]:
        """(intact, message, lines, last mac), reading the whole log again from the start."""
        head = self._read_head()
        count, last, problem = 0, START, ""
        matched = head is not None and head == (0, START)
        try:
            with open(self._path, "rb") as f:
                while line := f.readline(MAX_LINE + 1):
                    count += 1
                    mac, body = self._split(line)
                    good = body is not None and hmac.compare_digest(mac, self._mac("line", last, body))
                    if not good and not problem:
                        problem = f"The audit log was altered at line {count}"
                    last = mac or last
                    matched = matched or head == (count, last)
        except FileNotFoundError:
            pass
        if not problem and head is None:
            problem = "The audit log's line count is missing or was altered"
        if not problem and not matched:
            problem = "Lines were removed from the end of the audit log"
        return not problem, problem or f"{count} entries, all intact", count, last

    @staticmethod
    def _split(line: bytes) -> tuple[str, str | None]:
        found = re.fullmatch(rb"([0-9a-f]{64}) ([ -\x7f]+)\n", line)
        return (found[1].decode(), found[2].decode()) if found else ("", None)

    def _mac(self, use: str, previous: str, body: str) -> str:
        return hmac.new(self._key, f"{use}|{previous}|{body}".encode(), hashlib.sha256).hexdigest()

    def _write_head(self, count: int, last: str) -> None:
        write_atomic(self._head_path, f"{count} {last} {self._mac('head', last, str(count))}".encode())

    def _read_head(self) -> tuple[int, str] | None:
        try:
            with open(self._head_path, "rb") as f:
                found = re.fullmatch(rb"([0-9]{1,18}) ([0-9a-f]{64}) ([0-9a-f]{64})", f.read(200))
        except FileNotFoundError:
            return None
        if not found:
            return None
        count, last, mac = (part.decode() for part in found.groups())
        return (int(count), last) if hmac.compare_digest(mac, self._mac("head", last, count)) else None

    def _drop_torn_line(self) -> None:
        """A crash can leave half a line, which was never counted. If it was counted, the count tells."""
        if not self._path.exists():
            return
        with open(self._path, "rb+") as f:
            size = f.seek(0, 2)
            start = f.seek(max(0, size - MAX_LINE))
            tail = f.read()
            if tail and not tail.endswith(b"\n"):
                f.truncate(start + tail.rfind(b"\n") + 1)
