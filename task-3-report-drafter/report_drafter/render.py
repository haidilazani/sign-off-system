"""Put text into the Word template. Styles stay in the template, so it can be restyled in Word."""
import copy
import re
from pathlib import Path
from typing import Dict, Iterable

from docx import Document
from docx.text.paragraph import Paragraph

from kcommon.records import FINAL, Record
from kcommon.settings import TASK_ROOT

from . import SECTIONS
from .inputs import NOT_PROVIDED, clean, written_date

TEMPLATE = TASK_ROOT / "templates" / "report_template.docx"
_SLOT = re.compile(r"\{\{\s*(\w+)\s*\}\}")
STATUS_NOTE = {
    True: "This draft passed the automatic checks. A person must still read and approve it before it is used.",
    False: "Do not use this draft yet. See the check report for what failed or could not be checked.",
}


class TemplateError(RuntimeError):
    """The template was edited in a way that leaves no place for some of the text."""


def _fill(paragraph: Paragraph, slots: Dict[str, str]) -> set:
    """Replace {{slots}}. Word often splits one into several runs, so the first run takes the whole text.

    One pass only: input text that itself looks like {{status}} is not filled in again.
    """
    text = paragraph.text
    used = {n for n in _SLOT.findall(text) if n in slots}
    if not used:
        return used
    first, *rest = _SLOT.sub(lambda m: slots.get(m.group(1), m.group(0)), text).split("\n")
    copies = [copy.deepcopy(paragraph._p) for _ in rest]
    _set_text(paragraph, first)
    after = paragraph._p
    for element, line in zip(copies, rest):
        after.addnext(element)
        _set_text(Paragraph(element, paragraph._parent), line)
        after = element
    return used


def _set_text(paragraph: Paragraph, text: str) -> None:
    runs = paragraph.runs
    runs[0].text = text
    for r in runs[1:]:
        r._r.getparent().remove(r._r)


def _paragraphs(doc) -> Iterable[Paragraph]:
    yield from list(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from list(cell.paragraphs)
    for s in doc.sections:
        yield from s.header.paragraphs
        yield from s.footer.paragraphs


def _value_rows(doc, record: Record) -> None:
    for table in doc.tables:
        for row in table.rows:
            if "{{value_name}}" in "".join(c.text for c in row.cells):
                rows = [(v.name, v.value or NOT_PROVIDED, v.unit) for v in record.values] or [(NOT_PROVIDED, "", "")]
                for values in rows:
                    new = copy.deepcopy(row._tr)
                    row._tr.addprevious(new)
                    added = next(r for r in table.rows if r._tr is new)
                    for cell, slot, value in zip(added.cells, ("value_name", "value", "value_unit"), values):
                        for p in cell.paragraphs:
                            _fill(p, {slot: value})
                row._tr.getparent().remove(row._tr)
                return
    raise TemplateError("the template has no row with {{value_name}}. Run python -m report_drafter.make_template")


def render(record: Record, sections: Dict[str, str], status: str, drafted_by: str, checked_by: str,
           path: Path, template: Path = TEMPLATE) -> None:
    if not Path(template).exists():
        raise TemplateError(f"{Path(template).name} not found. Run python -m report_drafter.make_template")
    doc = Document(str(template))
    passed = status == FINAL
    slots = {"project_name": record.project_name, "report_date": written_date(record.report_date),
             "doc_type": record.doc_type, "source_file": record.source_file or NOT_PROVIDED,
             "status": status, "status_note": STATUS_NOTE[passed], "drafted_by": drafted_by, "checked_by": checked_by,
             **{k: clean(sections.get(k, "")) for k in SECTIONS}}
    slots = {k: clean(v) for k, v in slots.items()}
    _value_rows(doc, record)
    used = set()
    for p in _paragraphs(doc):
        is_status = "{{status}}" in p.text
        used |= _fill(p, slots)
        style = "Status Final" if passed else "Status Needs Review"
        if is_status and p.style.name.startswith("Status ") and style in [s.name for s in doc.styles]:
            p.style = doc.styles[style]
    missing = {*SECTIONS, "status", "project_name"} - used
    if missing:
        raise TemplateError(f"the template lost {', '.join('{{' + m + '}}' for m in sorted(missing))}")
    doc.core_properties.title = f"{record.project_name}: {record.doc_type} ({status})"
    doc.save(str(path))
