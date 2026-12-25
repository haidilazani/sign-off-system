"""One record in, one checked Word report out. Used by run, the planted errors and the chain."""
from pathlib import Path
from typing import List, NamedTuple, Optional

from kcommon import llm
from kcommon.records import FINAL, NEEDS_REVIEW, Record

from . import check_code, check_llm, docx_reader
from .check_code import CODE, Item
from .draft import draft
from .inputs import written_date
from .render import render

SUFFIX = {FINAL: "_FINAL.docx", NEEDS_REVIEW: "_NEEDS-REVIEW.docx"}


class Outcome(NamedTuple):
    status: str
    docx: Path
    check_report: Path
    items: List[Item]

    @property
    def failed(self) -> List[Item]:
        return [i for i in self.items if not i.passed]


def answered_by(reply: Optional[llm.Reply]) -> str:
    return f"{reply.model} ({reply.provider})" if reply else "no model answered"


def _same_model_note(drafter: llm.Reply, checker: Optional[llm.Reply]) -> str:
    if checker is None:
        return "No model check took place."
    if drafter.model == checker.model:
        return "Same model for both steps, so it may repeat its own mistakes. Give the model check less weight."
    urls = [p.base_url if p else "" for p in (llm.provider(r.provider.upper()) for r in (drafter, checker))]
    if urls[0] and urls[0] == urls[1]:
        return "Different models on the same server."
    return "Different models for the two steps."


def format_items(items: List[Item]) -> str:
    return "\n".join(f"- {'PASS' if i.passed else 'FAIL'} [{i.layer}] {i.name}: {i.reason}" for i in items)


def _write_check_report(path: Path, record: Record, status: str, docx: Path, items: List[Item],
                        drafter: llm.Reply, checker: Optional[llm.Reply]) -> None:
    failed = sum(not i.passed for i in items)
    path.write_text("\n".join([
        f"# Check report: {record.project_name}", "",
        f"Status: **{status}** ({len(items) - failed} passed, {failed} failed)", "",
        f"- Report: {docx.name}", f"- Document type: {record.doc_type}, {written_date(record.report_date)}",
        f"- Drafted by: {answered_by(drafter)}", f"- Checked by: Python code, then {answered_by(checker)}",
        f"- {_same_model_note(drafter, checker)}", "", "## Checklist", "", format_items(items), "",
        "Final means every check passed. It is not an approval. A person must still read the report.", "",
    ]), encoding="utf-8")


def make_report(record: Record, out_dir: Path, stem: str) -> Outcome:
    """Draft, save, read the saved file back, check it, then stamp it.

    The first save already says "Needs review", so a crash halfway never leaves a file marked Final.
    Raises LLMError if no model could draft. `record` must come from inputs.tidy or inputs.load_json.
    """
    sections, drafter = draft(record)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {status: out_dir / f"{stem}{suffix}" for status, suffix in SUFFIX.items()}
    paths[FINAL].unlink(missing_ok=True)
    render(record, sections, NEEDS_REVIEW, answered_by(drafter), "not checked yet", paths[NEEDS_REVIEW])
    checked = docx_reader.read(paths[NEEDS_REVIEW])
    items = check_code.check(record, checked)
    model_items, checker = check_llm.check(record, checked)
    items += model_items

    status = FINAL if all(i.passed for i in items) else NEEDS_REVIEW
    checked_by = f"Python code, then {answered_by(checker)}"
    render(record, sections, status, answered_by(drafter), checked_by, paths[status])
    if status == FINAL:  # the stamped file is a new file, so make sure it is still what was checked
        final = docx_reader.read(paths[FINAL])
        same = (final.sections, final.values) == (checked.sections, checked.values) and FINAL in final.front
        if same and all(i.passed for i in check_code.check(record, final)):
            paths[NEEDS_REVIEW].unlink(missing_ok=True)
        else:
            paths[FINAL].unlink(missing_ok=True)
            status = NEEDS_REVIEW
            items.append(Item(CODE, "Stamped file matches the checked draft", False, "the two files differ"))
            render(record, sections, status, answered_by(drafter), checked_by, paths[status])
    check_report = out_dir / f"{stem}_CHECK.md"
    _write_check_report(check_report, record, status, paths[status], items, drafter, checker)
    return Outcome(status, paths[status], check_report, items)
