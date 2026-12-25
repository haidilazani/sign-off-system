"""Read a saved report back, so the checks see the file a person will open and not our own memory of it."""
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

from docx import Document
from docx.table import Table

VALUES_HEADER = ("Item", "Value", "Unit")


@dataclass
class ReadBack:
    front: str = ""  # everything above the first heading, plus page headers and footers
    sections: List[Tuple[str, str]] = field(default_factory=list)  # (heading, text), in document order
    details: Dict[str, str] = field(default_factory=dict)
    values: List[Tuple[str, str, str]] = field(default_factory=list)
    everything: str = ""


def _is_heading(paragraph) -> bool:
    style = paragraph.style
    while style is not None:  # a restyled heading is often a new style based on Heading 1
        if re.match(r"Heading \d", style.name or ""):
            return True
        style = style.base_style
    return False


def _cells(table: Table) -> List[Tuple[str, ...]]:
    return [tuple(c.text.strip() for c in row.cells) for row in table.rows]


def read(path: Path) -> ReadBack:
    doc, out = Document(str(path)), ReadBack()
    front, sections, every = [], [], []
    for block in doc.iter_inner_content():
        if isinstance(block, Table):
            rows = _cells(block)
            every += [" | ".join(r) for r in rows]
            if rows and rows[0] == VALUES_HEADER:
                out.values += [r for r in rows[1:]]
            elif rows and len(rows[0]) == 2 and not out.details:
                out.details = dict(rows)
            continue
        text = block.text.strip()
        every.append(text)
        if text and _is_heading(block):
            sections.append((text, []))
        elif text:
            (sections[-1][1] if sections else front).append(text)
    for s in doc.sections:
        for part in (s.header, s.footer):
            front += [p.text for p in part.paragraphs if p.text.strip()]
    out.front = "\n".join(front)
    out.sections = [(h, "\n".join(t)) for h, t in sections]
    out.everything = "\n".join(every + [out.front])
    return out
