"""What changed between two versions of a report: python -m report_drafter.diff old.docx new.docx"""
import argparse
import difflib
import sys
from pathlib import Path
from typing import List

from . import docx_reader
from .docx_reader import ReadBack
from .textscan import sentences


def _changes(old: List[str], new: List[str]) -> List[str]:
    return [line for line in difflib.ndiff(old, new) if line[:2] in ("- ", "+ ")]


def _merged(old: List[str], new: List[str]) -> List[str]:
    """Headings of both versions, each once, close to document order."""
    return list(dict.fromkeys([*new, *(h for h in old if h not in new)]))


def compare(old: ReadBack, new: ReadBack) -> str:
    out = []
    a, b = dict(old.sections), dict(new.sections)

    def block(title: str, lines: List[str]) -> None:
        if lines:
            out.append("\n".join([title, *(f"  {line}" for line in lines)]))

    block("Details", _changes([f"{k}: {v}" for k, v in old.details.items()],
                              [f"{k}: {v}" for k, v in new.details.items()]))
    for h in _merged([h for h, _ in old.sections], [h for h, _ in new.sections]):
        note = " (section removed)" if h not in b else " (section added)" if h not in a else ""
        block(h + note, _changes(sentences(a.get(h, "")), sentences(b.get(h, ""))) or ([""] if note else []))
    block("Values table", _changes([" | ".join(r) for r in old.values], [" | ".join(r) for r in new.values]))
    return "\n\n".join(out) or "No differences in the details, sections or values."


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Show what changed between two versions of a report.")
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    args = ap.parse_args(argv)
    versions = []
    for path in (args.old, args.new):
        try:
            versions.append(docx_reader.read(path))
        except Exception as e:  # python-docx raises several types for a file that isn't a Word file
            print(f"Cannot read {path.name} as a Word file ({type(e).__name__}).")
            return 2
    print(f"- {args.old.name}\n+ {args.new.name}\n\n{compare(*versions)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
