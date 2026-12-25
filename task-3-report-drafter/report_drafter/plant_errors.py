"""Plant known errors in a good draft and show which layer catches each one.

python -m report_drafter.plant_errors [samples/x.json] [--code-only]

The good draft is written by code, not by a model, so the test is the same every time.
"""
import argparse
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional

from docx import Document

from kcommon.numbers import to_number
from kcommon.records import NEEDS_REVIEW, Record
from kcommon.settings import TASK_ROOT, SettingsError

from . import SECTIONS, check_code, check_llm, docx_reader
from .inputs import NOT_PROVIDED, BadInput, load_json, written_date
from .render import TemplateError, render
from .textscan import COUNT_UNITS

DEFAULT = TASK_ROOT / "samples" / "equipment_report.json"
Sections = Dict[str, str]


def _amount(value: str, unit: str) -> str:
    return value if unit.lower() in COUNT_UNITS else f"{value} {unit}"


def _say(name: str, amount: str) -> str:
    return f"{name} was {amount}." if not name.endswith("s") else f"{name}: {amount}."


def good_draft(record: Record) -> Sections:
    said = [_say(v.name, _amount(v.value, v.unit) if v.value else NOT_PROVIDED.lower()) for v in record.values]
    return {
        "project_summary": f"This report covers the {record.doc_type.lower()} for {record.project_name}, "
                           f"dated {written_date(record.report_date)}.",
        "key_results": " ".join(said) or NOT_PROVIDED,
        "observations": "The results are limited to the values listed above. No further observations were supplied.",
        "limitations": "All figures are Illustrative. A person must review this report before it is used.",
    }


class Plant(NamedTuple):
    name: str
    in_brief: bool
    edit: Callable[[Record, Sections], Optional[Sections]]  # None: this sample can't show the error
    remove_heading: str = ""


def _changed_value(value: str) -> str:
    n = to_number(value)
    return str(n + (10 if abs(n) >= 10 else 1))


def _swap_text(record: Record, change: Callable[[List[str]], Optional[List[str]]]) -> Optional[Sections]:
    """Rebuild Key Results from amounts that were changed on purpose."""
    amounts = change([_amount(v.value, v.unit) for v in record.values if v.value])
    if amounts is None:
        return None
    names = [v.name for v in record.values if v.value]
    text = " ".join(_say(n, a) for n, a in zip(names, amounts))
    return {**good_draft(record), "key_results": text}


def _wrong_value(record: Record, s: Sections) -> Optional[Sections]:
    v = next((v for v in record.values if v.value), None)
    return v and _swap_text(record, lambda a: [_amount(_changed_value(v.value), v.unit), *a[1:]])


def _invented(record: Record, s: Sections) -> Sections:
    return {**s, "observations": s["observations"] + " A safety factor of 2.75 was achieved."}


def _swapped(record: Record, s: Sections) -> Optional[Sections]:
    given = [v for v in record.values if v.value]
    if len(given) < 2 or to_number(given[0].value) == to_number(given[1].value):
        return None
    a, b = given[:2]
    return _swap_text(record, lambda x: [_amount(b.value, a.unit), _amount(a.value, b.unit), *x[2:]])


def _wrong_unit(record: Record, s: Sections) -> Optional[Sections]:
    first = next((v for v in record.values if v.value), None)
    return first and _swap_text(record, lambda a: [f"{first.value} {'mm' if first.unit != 'mm' else 'kPa'}", *a[1:]])


PLANTS = [
    Plant("None (control, must pass)", False, lambda r, s: s),
    Plant("Wrong value", True, _wrong_value),
    Plant("Missing section", True, lambda r, s: s, remove_heading="Observations"),
    Plant("Invented figure", True, _invented),
    Plant("Two values swapped", False, _swapped),
    Plant("Wrong unit", False, _wrong_unit),
]


def remove_section(path: Path, heading: str) -> None:
    """Delete a heading and its text from the saved file, as if it was never written."""
    doc, removing = Document(str(path)), False
    for p in list(doc.paragraphs):
        if p.text.strip() in SECTIONS.values():
            removing = p.text.strip() == heading
        if removing:
            p._p.getparent().remove(p._p)
    doc.save(str(path))


class Result(NamedTuple):
    plant: Plant
    code: List[check_code.Item]
    model: Optional[List[check_code.Item]]  # None: not run or no answer


def run_all(record: Record, code_only: bool) -> List[Result]:
    out = []
    with tempfile.TemporaryDirectory() as folder:
        for plant in PLANTS:
            sections = plant.edit(record, good_draft(record))
            if sections is None:
                continue
            path = Path(folder) / "planted.docx"
            render(record, sections, NEEDS_REVIEW, "planted-error test", "not checked yet", path)
            if plant.remove_heading:
                remove_section(path, plant.remove_heading)
            back = docx_reader.read(path)
            model = None
            if not code_only:
                items, reply = check_llm.check(record, back)
                model = items if reply else None  # an outage is not a catch
            out.append(Result(plant, check_code.check(record, back), model))
    return out


def _word(items: Optional[List[check_code.Item]], control: bool, code_only: bool = False) -> str:
    if items is None:
        return "not run" if code_only else "no answer"
    failed = any(not i.passed for i in items)
    return ("FALSE ALARM" if failed else "passes") if control else ("caught" if failed else "missed")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Plant errors in a good draft and see which checker layer catches them.")
    ap.add_argument("input", type=Path, nargs="?", default=DEFAULT)
    ap.add_argument("--code-only", action="store_true", help="skip the model check (no key needed)")
    args = ap.parse_args(argv)
    try:
        results = run_all(load_json(args.input), args.code_only)
    except (BadInput, TemplateError, SettingsError) as e:
        print(f"Cannot run: {e}")
        return 2
    print(f"Planted errors in {args.input.name}\n\n{'Error':<28}{'Code':<14}Model")
    for plant, code, model in results:
        control = plant is PLANTS[0]
        print(f"{plant.name:<28}{_word(code, control):<14}{_word(model, control, args.code_only)}")
    print("\nWhy")
    for plant, code, model in results:
        for i in [*code, *(model or [])]:
            if not i.passed:
                print(f"- {plant.name} [{i.layer}] {i.name}: {i.reason}")
    brief = [r for r in results if r.plant.in_brief]
    caught = sum(any(not i.passed for i in [*r.code, *(r.model or [])]) for r in brief)
    clean = all(i.passed for i in [*results[0].code, *(results[0].model or [])])
    print(f"\n{caught} of {len(brief)} errors from the brief caught (target: 2 of 3). "
          f"Control: {'passes' if clean else 'FALSE ALARM'}.")
    return 0 if caught >= 2 and clean else 1


if __name__ == "__main__":
    sys.exit(main())
