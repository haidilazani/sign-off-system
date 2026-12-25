"""Watch the folder.   python -m file_extraction.watch [--once]"""
import argparse
import sys
import time
from datetime import datetime
from typing import Optional, Sequence

from kcommon import llm
from kcommon.notify import notify
from kcommon.records import COLUMNS, EXTRACTIONS_TABLE
from kcommon.settings import SettingsError, data_dir, get_int
from kcommon.tables import open_table

from .pipeline import run_pass, safe_reason
from .sources import Source, open_source
from .state import State


def check(source: Source, state: State, retry_now: bool = False) -> bool:
    """One check that survives anything except wrong settings. True if nothing is left waiting."""
    try:
        r = run_pass(source, open_table(EXTRACTIONS_TABLE, COLUMNS), state, retry_now)
    except SettingsError:
        raise
    except Exception as e:
        reason = safe_reason(e)
        print(f"Check failed: {reason}")
        if state.set_problem(reason):
            notify(f"Could not check {source.label} or open the table: {reason}\nWill keep trying.")
        return False
    if state.problem:
        notify(f"Checking {source.label} works again.")
        state.set_problem("")
    if retry_now or r.added or r.duplicates:
        print(f"{datetime.now():%H:%M:%S} added {r.added}, already known {r.duplicates}, waiting {r.waiting}")
    return r.waiting == 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Turn PDFs dropped in a folder into checked table rows.")
    parser.add_argument("--once", action="store_true", help="check one time and stop")
    once = parser.parse_args(argv).once
    for stream in (sys.stdout, sys.stderr):  # a file name must not crash an old Windows console
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        if not (llm.provider("PRIMARY") or llm.provider("FALLBACK")):
            raise SettingsError("No model set. Fill PRIMARY_BASE_URL, PRIMARY_API_KEY and PRIMARY_MODEL in .env")
        source, state = open_source(), State(data_dir() / "seen.json")
        poll = max(get_int("POLL_SECONDS", 120), 5)
        print(f"Checking {source.label}" + ("" if once else f" every {poll} s. Press Ctrl+C to stop."))
        if once:
            return 0 if check(source, state, retry_now=True) else 1
        while True:
            check(source, state)
            time.sleep(poll)
    except SettingsError as e:
        print(f"Settings problem: {e}")
        return 2
    except KeyboardInterrupt:
        print("Stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
