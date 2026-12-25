"""A small memory between checks, so files already handled are not read again.

It only saves work. The table decides what has been processed, so losing this file is harmless.
"""
import json
import os
from pathlib import Path
from typing import Iterable, Optional

FIRST_WAIT_S, LONGEST_WAIT_S = 120, 3600


class State:
    def __init__(self, path: Path):
        self.path = Path(path)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.files = {k: v for k, v in data["files"].items() if isinstance(v, dict)}
            self.problem = str(data["problem"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.files, self.problem = {}, ""

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"files": self.files, "problem": self.problem}, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            print(f"Could not save {self.path.name} ({type(e).__name__}). Files will be read again next time.")

    def get(self, file_id: str, version: str) -> Optional[dict]:
        entry = self.files.get(file_id)
        return entry if entry and entry.get("version") == version else None

    def done(self, file_id: str, version: str, sha: str) -> None:
        self.files[file_id] = {"version": version, "sha": sha}
        self._save()

    def wait(self, file_id: str, version: str, now: float) -> bool:
        """Put off a file after a temporary problem, for longer each time. True if this is the first time."""
        tries = (self.get(file_id, version) or {}).get("tries", 0)
        delay = min(FIRST_WAIT_S * 2 ** min(tries, 10), LONGEST_WAIT_S)
        self.files[file_id] = {"version": version, "tries": tries + 1, "next_try": now + delay}
        self._save()
        return tries == 0

    def forget_missing(self, present: Iterable[str]) -> None:
        gone = set(self.files) - set(present)
        if gone:
            self.files = {k: v for k, v in self.files.items() if k not in gone}
            self._save()

    def set_problem(self, text: str) -> bool:
        """Remember a problem with the whole check. True if it is new, so it is reported once."""
        if text == self.problem:
            return False
        self.problem = text
        self._save()
        return bool(text)
