"""The chain: Task 2 table row -> draft -> checks -> Word file -> status back in the row -> notification.

python -m report_drafter.chain          keep polling
python -m report_drafter.chain --once   one pass, then stop
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Callable, Dict, NamedTuple, Optional, Set, Tuple

from kcommon import llm
from kcommon.notify import notify
from kcommon.records import (COLUMNS, EXTRACTIONS_TABLE, FAILED, FINAL, OK, PENDING, Record, row_to_record)
from kcommon.settings import SettingsError, TASK_ROOT, data_dir, get, get_int
from kcommon.tables import Table, open_table

from .inputs import BadInput, one_line, tidy
from .render import TemplateError
from .report import Outcome, make_report

MAX_RETRY_WAIT_S = 3600


def resolve_table_dir() -> Path:
    """kcommon uses LOCAL_TABLE_DIR as given, so a relative path would depend on where you start Python."""
    folder = Path(get("LOCAL_TABLE_DIR", str(data_dir())))
    folder = folder if folder.is_absolute() else (TASK_ROOT / folder).resolve()
    os.environ["LOCAL_TABLE_DIR"] = str(folder)
    return folder


def open_extractions() -> Optional[Table]:
    """None while Task 2 has not made its local table yet. Opening it here would create an empty one."""
    if not (resolve_table_dir() / f"{EXTRACTIONS_TABLE}.csv").exists():
        return None
    return open_table(EXTRACTIONS_TABLE, COLUMNS)


def _what(e: Exception) -> str:
    """Our own RuntimeErrors explain themselves. Others may quote content, so only their type is shown."""
    return str(e) if type(e) is RuntimeError or isinstance(e, TemplateError) else type(e).__name__


class RowReport(NamedTuple):
    status: str
    note: str
    outcome: Optional[Outcome]  # None when the row can never make a report


def report_row(row: dict, out_dir: Path) -> RowReport:
    """One table row to one checked report in out_dir. Raises LLMError if no model could draft."""
    try:
        record: Record = tidy(row_to_record(row))
    except ValueError as e:  # BadInput, a malformed value cell, or a pydantic error
        note = one_line(str(e) if isinstance(e, BadInput) else f"bad value cell: {e}")[:300]
        return RowReport(FAILED, note, None)
    # The name comes from the row, so a repeat overwrites its own file instead of adding another
    safe = "".join(c if c.isascii() and c.isalnum() else "-" for c in Path(record.source_file).stem).strip("-")[:40]
    key_part = "".join(c for c in row.get("sha256", "") if c.isalnum())[:8]
    result = make_report(record, out_dir, f"{safe or 'report'}_{key_part}")
    if result.status == FINAL:
        note = f"{result.docx.name}: passed all {len(result.items)} checks"
    else:
        note = f"{result.docx.name}: {len(result.failed)} failed: " + "; ".join(i.name for i in result.failed)
    return RowReport(result.status, note[:300], result)


class Unsaved:
    """Reports that are finished but whose status is not in the table yet.

    Kept on disk, so after a crash or a failed write the next pass only repeats the write, not the report.
    """

    def __init__(self, path: Path):
        self.path = path
        try:
            self.items: Dict[str, dict] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.items = {}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def put(self, key: str, entry: dict) -> None:
        self.items[key] = entry
        self._save()

    def drop(self, key: str) -> None:
        if self.items.pop(key, None) is not None:
            self._save()

    def get(self, key: str) -> Optional[dict]:
        entry = self.items.get(key)
        return entry if entry and (not entry["file"] or Path(entry["file"]).exists()) else None


class Chain:
    def __init__(self, table: Callable[[], Optional[Table]] = open_extractions, out_dir: Optional[Path] = None,
                 clock: Callable[[], float] = time.time):
        self.open_table, self.clock = table, clock
        self.out_dir = out_dir or data_dir() / "reports"
        self.unsaved = Unsaved(data_dir() / "chain_unsaved.json")
        self.retry: Dict[str, Tuple[int, float]] = {}  # row key -> (failures so far, not before)
        self.told: Set[str] = set()  # problems already reported, so each is sent once
        self.model_down = False

    def _tell_once(self, key: str, text: str) -> None:
        if key not in self.told:
            self.told.add(key)
            notify(text)

    def cycle(self) -> int:
        """One pass over the table. Returns how many rows were finished. Never raises for a row's problem."""
        try:
            table = self.open_table()
            rows = table.rows() if table else []
        except SettingsError:
            raise
        except Exception as e:  # a locked or damaged file
            self._tell_once("table", f"The report chain cannot read the table ({_what(e)}). It keeps trying.")
            return 0
        self.told.discard("table")
        if table is None:
            print("Waiting: there is no Task 2 table yet.")
            return 0
        finished, seen = 0, set()
        for row in rows:
            key = row.get("sha256", "").strip()
            repeat = key in seen
            seen.add(key)
            if row.get("status") != OK or row.get("report_status") != PENDING:
                if not repeat:
                    self.unsaved.drop(key)  # already written, so a later reset to PENDING makes a fresh report
                continue
            if not key or repeat:  # the key finds the row to update, so without a unique one there is nowhere to write
                name = one_line(row.get("file_name", ""))
                self._tell_once(f"key {name} {key}", f"Row for '{name}' was skipped: its sha256 is "
                                                     f"{'used by an earlier row' if key else 'empty'}.")
                continue
            if self.retry.get(key, (0, 0.0))[1] <= self.clock():
                finished += self._row(table, key, row)
        return finished

    def _row(self, table: Table, key: str, row: dict) -> bool:
        name = one_line(row.get("file_name", "")) or key[:8]
        try:
            entry = self.unsaved.get(key)
            if entry is None:
                entry = self._report(name, row)
                self.unsaved.put(key, entry)
            saved = table.update("sha256", key, {"report_status": entry["status"], "report_note": entry["note"]})
        except llm.LLMError as e:
            self._later(key)
            if not self.model_down:  # one message for an outage, not one per waiting row
                self._tell_once(key, f"No report yet for '{name}'. It stays PENDING and will be tried again. {e}")
            self.model_down = True
            return False
        except SettingsError:  # every row would fail the same way
            raise
        except Exception as e:  # one bad row must not stop the others
            self._later(key)
            hint = " If the report is open in Word, close it." if isinstance(e, PermissionError) else ""
            self._tell_once(key, f"Problem with '{name}' ({_what(e)}). It stays PENDING and will be tried "
                                 f"again.{hint}")
            return False
        self.unsaved.drop(key)
        self.retry.pop(key, None)
        self.told.discard(key)
        notify(entry["message"] if saved else f"{entry['message']}\nThe row is no longer in the table.")
        return True

    def _later(self, key: str) -> None:
        """Wait 1, 2, 4 ... minutes, up to an hour, so an outage doesn't keep the computer busy."""
        tries = self.retry.get(key, (0, 0.0))[0]
        self.retry[key] = (tries + 1, self.clock() + min(60 * 2 ** min(tries, 10), MAX_RETRY_WAIT_S))

    def _report(self, name: str, row: dict) -> dict:
        status, note, outcome = report_row(row, self.out_dir)
        if outcome is None:
            return {"status": status, "note": note, "file": "", "message": f"Report FAILED for '{name}': {note}"}
        self.model_down = False
        return {"status": status, "note": note, "file": str(outcome.docx),
                "message": f"Report {status}: {one_line(row['project_name'])} ({one_line(row['doc_type'])})\n{note}\n"
                           "A person still has to read and approve it."}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Turn PENDING rows of the Task 2 table into checked Word reports.")
    ap.add_argument("--once", action="store_true", help="one pass, then stop")
    args = ap.parse_args(argv)
    try:
        if not (llm.provider("PRIMARY") or llm.provider("FALLBACK")):
            raise SettingsError("No drafting model configured. Fill PRIMARY_* in .env.")
        every = max(5, get_int("CHAIN_POLL_SECONDS", 60))
        chain = Chain()
        print(f"Watching {resolve_table_dir() / (EXTRACTIONS_TABLE + '.csv')}. Ctrl+C stops.")
        while True:
            done = chain.cycle()
            if args.once:
                print(f"Finished {done} row(s).")
                return 0
            time.sleep(every)
    except (SettingsError, TemplateError) as e:
        print(e)
        return 1
    except KeyboardInterrupt:
        print("Stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
