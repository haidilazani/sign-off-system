"""Extraction as an enclosed subsystem of the hub.   python -m file_extraction.spoke

One PDF in, one row out. The hub keeps the row; nothing is written here.
"""
import base64
import hashlib
import sys

from kcommon.records import COLUMNS
from kcommon.spoke import serve

from .pipeline import build_row


def extract(data: dict) -> dict:
    content = base64.b64decode(data["pdf_b64"])
    row = build_row(data["name"], "", content, hashlib.sha256(content).hexdigest())
    return {"row": {column: row.get(column, "") for column in COLUMNS}}


def main() -> int:
    return serve("extraction", {"extract": extract})


if __name__ == "__main__":
    sys.exit(main())
