"""Draft, render, both checks and the stamp, with a scripted model."""
import copy
import json

import pytest
from docx import Document

from conftest import ALL_PASS
from kcommon.llm import LLMError
from kcommon.records import KeyValue, Record
from report_drafter import diff, docx_reader, inputs, plant_errors, render, run
from report_drafter.make_template import build
from report_drafter.plant_errors import good_draft
from report_drafter.report import make_report

SAMPLES = sorted((render.TASK_ROOT / "samples").glob("*.json"))


def verdict(**changes):
    return {**copy.deepcopy(ALL_PASS), **changes}


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_samples_become_final(path, model, tmp_path, capsys):
    assert run.main([str(path), "--out", str(tmp_path)]) == 0
    assert "Status: Final" in capsys.readouterr().out
    assert sorted(f.name for f in tmp_path.glob("*.*")) == [f"{path.stem}_CHECK.md", f"{path.stem}_FINAL.docx"]
    back = docx_reader.read(tmp_path / f"{path.stem}_FINAL.docx")
    assert "Status: Final" in back.front and "A person must still read and approve it" in back.front
    report = (tmp_path / f"{path.stem}_CHECK.md").read_text(encoding="utf-8")
    assert "stand-in-primary (primary)" in report and "stand-in-checker (checker)" in report
    assert "Different models for the two steps" in report
    assert model.calls == [("draft", "PRIMARY"), ("check", "CHECKER")]


@pytest.mark.parametrize("answer", [
    verdict(nothing_added={"passed": False, "reason": "adds a cause"}),
    {k: v for k, v in ALL_PASS.items() if k != "units_match"},   # an item is missing
    verdict(units_match={"passed": True, "reason": ""}),
    verdict(units_match={"passed": None, "reason": "unsure"}),
    "Looks good to me!", "", "{\"values_present\": tru",
])
def test_anything_but_four_clear_passes_needs_review(record, model, tmp_path, answer):
    model.verdict = answer
    out = make_report(record, tmp_path, "r")
    assert out.status == "Needs review" and out.docx.name == "r_NEEDS-REVIEW.docx"
    assert not (tmp_path / "r_FINAL.docx").exists()
    assert "Status: Needs review" in docx_reader.read(out.docx).front


def test_code_overrules_a_model_that_passes_everything(record, model, tmp_path):
    model.draft = {**good_draft(record), "observations": "A safety factor of 2.75 was achieved here."}
    out = make_report(record, tmp_path, "r")
    assert out.status == "Needs review" and {i.layer for i in out.failed} == {"code"}


def test_same_model_is_noted(record, model, tmp_path, monkeypatch):
    monkeypatch.setenv("CHECKER_MODEL", "stand-in-primary")
    out = make_report(record, tmp_path, "r")
    assert "Same model for both steps" in out.check_report.read_text(encoding="utf-8")


def test_rerun_replaces_the_other_status(record, model, tmp_path):
    make_report(record, tmp_path, "r")
    model.verdict = "no"
    make_report(record, tmp_path, "r")
    assert sorted(f.name for f in tmp_path.glob("r_*")) == ["r_CHECK.md", "r_NEEDS-REVIEW.docx"]


def test_no_drafter_makes_no_file(record, model, tmp_path):
    model.draft = "not json"
    with pytest.raises(LLMError):
        make_report(record, tmp_path / "out", "r")
    assert not (tmp_path / "out").exists()


def test_awkward_input_text_is_only_text(model, tmp_path):
    name = "A&B <w:p/> {{status}} \x07 \u201cSite\u201d =SUM(A1)"
    r = inputs.tidy(Record(project_name=name, report_date="2026-01-08", doc_type="Survey note",
                           values=[KeyValue(name="Level <b>", value="3", unit="m")]))
    out = make_report(r, tmp_path, "r")
    back = docx_reader.read(out.docx)
    assert back.details["Project"] == r.project_name  # not filled in a second time
    assert back.values == [("Level <b>", "3", "m")]
    assert [i.name for i in out.failed] == ["No leftover placeholders or markup"]


def test_restyled_template_still_works(record, tmp_path):
    """Word splits placeholders into runs, and people base new heading styles on the old ones."""
    path = tmp_path / "t.docx"
    build(path)
    doc = Document(str(path))
    p = next(p for p in doc.paragraphs if p.text == "{{key_results}}")
    p.runs[0].text = "{{key_"
    p.add_run("results}}")
    mine = doc.styles.add_style("My Heading", 1)
    mine.base_style = doc.styles["Heading 1"]
    next(p for p in doc.paragraphs if p.text == "Key Results").style = mine
    doc.save(str(path))
    render.render(record, {**good_draft(record), "observations": "First line here.\nSecond line here."},
                  "Final", "a", "b", tmp_path / "o.docx", template=path)
    back = docx_reader.read(tmp_path / "o.docx")
    assert [h for h, _ in back.sections] == ["Project Summary", "Key Results", "Observations", "Limitations"]
    assert "1200 L/s" in back.sections[1][1] and back.sections[2][1] == "First line here.\nSecond line here."


def test_template_without_a_slot_is_an_error(record, tmp_path):
    path = tmp_path / "t.docx"
    build(path)
    doc = Document(str(path))
    next(p for p in doc.paragraphs if p.text == "{{observations}}").runs[0].text = "gone"
    doc.save(str(path))
    with pytest.raises(render.TemplateError, match="observations"):
        render.render(record, good_draft(record), "Final", "a", "b", tmp_path / "o.docx", template=path)


@pytest.mark.parametrize("data", ["[]", "{", '{"project_name": "x"}',
                                  '{"project_name":"x","report_date":"2026-01-08","doc_type":"y","vals":[]}',
                                  '{"project_name":" ","report_date":"2026-01-08","doc_type":"y"}',
                                  '{"project_name":"x","report_date":"2026-01-08","doc_type":"y",'
                                  '"values":[{"name":"a","value":"10-20"}]}'])
def test_bad_json_input(tmp_path, data, capsys):
    path = tmp_path / "x.json"
    path.write_text(data, encoding="utf-8")
    assert run.main([str(path)]) == 2
    assert "Bad input in x.json" in capsys.readouterr().out


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_planted_errors_code_layer(path):
    results = plant_errors.run_all(inputs.load_json(path), code_only=True)
    assert len(results) == 6
    assert all(i.passed for i in results[0].code)
    assert all(any(not i.passed for i in r.code) for r in results[1:])


def test_planted_errors_outage_is_not_a_catch(model, capsys):
    model.verdict = ""
    assert plant_errors.main([]) == 0
    out = capsys.readouterr().out
    assert "no answer" in out and "3 of 3" in out


def test_diff(record, tmp_path, capsys):
    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    render.render(record, good_draft(record), "Final", "m", "c", a)
    changed = record.model_copy(deep=True)
    changed.values[0].value = "1300"
    render.render(changed, good_draft(changed), "Final", "m", "c", b)
    plant_errors.remove_section(b, "Observations")
    assert diff.main([str(a), str(b)]) == 0
    out = capsys.readouterr().out
    assert "- Flow was 1200 L/s." in out and "+ Flow was 1300 L/s." in out
    assert "+ Flow | 1300 | L/s" in out and "Observations (section removed)" in out
    assert "Pressure | 75.0" not in out
    assert diff.main([str(a), str(a)]) == 0 and "No differences" in capsys.readouterr().out
    (tmp_path / "c.docx").write_text("no", encoding="utf-8")
    assert diff.main([str(a), str(tmp_path / "c.docx")]) == 2


def test_inputs_reach_the_drafter_as_given(record, model, tmp_path):
    from report_drafter.draft import payload
    sent = json.loads(payload(record))
    assert sent["date"] == "8 January 2026" and sent["values"][1]["value"] == "75.0"
    assert "source_file" not in sent
