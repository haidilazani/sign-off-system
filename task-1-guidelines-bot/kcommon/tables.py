"""A table of text rows, kept as <name>.csv in LOCAL_TABLE_DIR (default: the data folder)."""
import csv
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Sequence

from .settings import data_dir, get

Row = Dict[str, str]


def _clean(row: Row, columns: Sequence[str]) -> List[str]:
    unknown = set(row) - set(columns)
    if unknown:
        raise ValueError(f"unknown columns: {sorted(unknown)}")
    return ["" if row.get(c) is None else str(row.get(c, "")) for c in columns]


_FORMULA = re.compile(r"'*[=+\-@\t\r]")


def _quote(cell: str) -> str:
    """A leading ' stops Excel running text from a PDF or web page as a formula. Undone by _unquote."""
    return "'" + cell if _FORMULA.match(cell) else cell


def _unquote(cell: str) -> str:
    return cell[1:] if cell.startswith("'") and _FORMULA.match(cell[1:]) else cell


class Table:
    def __init__(self, path: Path, columns: Sequence[str]):
        self.path, self.columns = Path(path), list(columns)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock():
            if not self.path.exists():
                self._write([])

    @contextmanager
    def _lock(self):
        """Two programs share the table in the chain, so read-change-write must be exclusive."""
        lock, deadline = self.path.with_suffix(".lock"), time.time() + 15
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                break
            except (FileExistsError, PermissionError):
                if time.time() > deadline:
                    raise RuntimeError(f"{lock} is held. If no other program is running, delete it.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)

    def _read(self) -> List[Row]:
        with open(self.path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if list(reader.fieldnames or []) != self.columns:
                raise RuntimeError(f"{self.path.name} has different columns than expected. Move it away and rerun.")
            return [{k: _unquote(v or "") for k, v in r.items()} for r in reader]

    def _write(self, rows: List[Row]) -> None:
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(self.columns)
            w.writerows([_quote(c) for c in _clean(r, self.columns)] for r in rows)
        os.replace(tmp, self.path)

    def rows(self) -> List[Row]:
        with self._lock():
            return self._read()

    def append(self, row: Row) -> None:
        with self._lock():
            self._write(self._read() + [dict(zip(self.columns, _clean(row, self.columns)))])

    def update(self, key_column: str, key: str, changes: Row) -> bool:
        _clean(changes, self.columns)
        with self._lock():
            rows = self._read()
            for r in rows:
                if r[key_column] == key:
                    r.update(changes)
                    self._write(rows)
                    return True
        return False


def open_table(name: str, columns: Sequence[str]) -> Table:
    return Table(Path(get("LOCAL_TABLE_DIR", str(data_dir()))) / f"{name}.csv", columns)
