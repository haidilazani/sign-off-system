"""One check of the folder: each new PDF becomes one row and one message.

Order matters: row first, then the message, then the local state. A crash before the row means the file
is tried again. A crash after it is caught by the SHA-256 in the table, so there is never a second row.
"""
import hashlib
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List

from kcommon import records
from kcommon.llm import LLMError
from kcommon.notify import notify
from kcommon.settings import SettingsError
from kcommon.tables import Row, Table

from .extract import extract
from .pdf_text import MAX_CHARS, PdfProblem, read_text
from .sources import NotReady, Source
from .state import State
from .validate import validate


@dataclass
class PassResult:
    added: int = 0
    duplicates: int = 0
    waiting: int = 0


def safe_reason(e: Exception) -> str:
    """Our own errors have safe text. Others may quote paths or content, so show only their type."""
    if isinstance(e, (LLMError, SettingsError)) or type(e) is RuntimeError:
        return str(e)
    hint = ". Is the table open in another program?" if isinstance(e, PermissionError) else ""
    return type(e).__name__ + hint


def build_row(name: str, link: str, content: bytes, sha: str) -> Row:
    """The table row for one file. Raises LLMError if the model is not available. Writes no content to disk."""
    row = {"processed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
           "file_name": name, "file_link": link, "sha256": sha}
    try:
        text = read_text(content)
    except PdfProblem as e:
        return {**row, "status": records.ERROR, "flags": str(e), "report_status": records.SKIPPED}
    checked = validate(extract(text[:MAX_CHARS]), text[:MAX_CHARS])
    if len(text) > MAX_CHARS:
        checked.flags.append(f"long document: only the first {MAX_CHARS} characters were read")
    ok = not checked.flags
    return {**row, "project_name": checked.project_name, "report_date": checked.report_date,
            "doc_type": checked.doc_type,
            **{f"value_{i}": v.pack() for i, v in enumerate(checked.values, start=1)},
            "status": records.OK if ok else records.FLAGGED, "flags": "; ".join(checked.flags),
            "confidence": "high" if ok else "low",
            "report_status": records.PENDING if ok else records.SKIPPED}


def message_for(row: Row) -> str:
    lines = [f"{row['status']}: {row['file_name']}"]
    if row["status"] == records.ERROR:
        lines.append(row["flags"])
    else:
        lines.append(" | ".join(row[c] or "?" for c in ("project_name", "doc_type", "report_date")))
        lines += [row[f"value_{i}"] for i in range(1, records.MAX_VALUES + 1) if row.get(f"value_{i}")]
        lines.append(f"Please check: {row['flags']}" if row["flags"] else "Nothing flagged.")
    return "\n".join(lines + [row["file_link"]])


def _by_sha(table: Table) -> Dict[str, Row]:
    return {r["sha256"]: r for r in table.rows() if r["sha256"]}


def run_pass(source: Source, table: Table, state: State, retry_now: bool = False) -> PassResult:
    """Handle everything new in the source. retry_now ignores the wait after a temporary problem."""
    result = PassResult()
    files = source.list()
    state.forget_missing(f.id for f in files)
    if not files:
        return result
    known = _by_sha(table)
    repeats: List[str] = []
    newly_waiting: List[str] = []
    for f in files:
        entry = state.get(f.id, f.version) or {}
        if entry.get("sha") in known:
            continue
        if entry.get("next_try", 0) > time.time() and not retry_now:
            result.waiting += 1
            continue
        try:
            content = source.read(f)
            sha = hashlib.sha256(content).hexdigest()
            if sha not in known:
                row = build_row(f.name, f.link, content, sha)
                known = _by_sha(table)  # look again: another run may have added it meanwhile
            if sha in known:
                result.duplicates += 1
                repeats.append(f"{f.name} (same content as {known[sha]['file_name']}, {known[sha]['status']})")
            else:
                table.append(row)
                known[sha] = row
                result.added += 1
                notify(message_for(row))
            state.done(f.id, f.version, sha)
        except NotReady:
            continue
        except SettingsError:
            raise
        except Exception as e:  # model or table trouble: keep the file for later
            result.waiting += 1
            reason = safe_reason(e)
            print(f"Will retry {f.name}: {reason}")
            if state.wait(f.id, f.version, time.time()):
                newly_waiting.append(f"{f.name}: {reason}")
    if repeats:
        notify("Already in the table, no row added:\n" + "\n".join(repeats))
    if newly_waiting:
        notify("Not processed yet, will retry by itself:\n" + "\n".join(newly_waiting))
    return result
