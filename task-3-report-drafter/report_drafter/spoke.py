"""Report drafting as an enclosed subsystem of the hub.   python -m report_drafter.spoke

One row in, one checked Word report out. The checks read the saved file back, so it exists on disk for a
moment, in a folder that is removed before the reply is sent.
"""
import base64
import sys
import tempfile
from pathlib import Path

from kcommon.settings import data_dir
from kcommon.spoke import JobError, serve

from .chain import report_row
from .render import TemplateError


def report(data: dict) -> dict:
    with tempfile.TemporaryDirectory(dir=data_dir()) as folder:
        try:
            done = report_row(data["row"], Path(folder))
        except TemplateError as e:
            raise JobError(str(e)) from None
        paths = [done.outcome.docx, done.outcome.check_report] if done.outcome else []
        files = [{"name": p.name, "content_b64": base64.b64encode(p.read_bytes()).decode()} for p in paths]
    return {"status": done.status, "note": done.note, "files": files}


def main() -> int:
    return serve("reports", {"report": report})


if __name__ == "__main__":
    sys.exit(main())
