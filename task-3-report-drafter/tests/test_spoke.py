"""The subsystem as the hub runs it."""
import base64
import json

import pytest
from bus import Model, Subsystem
from conftest import ALL_PASS

from kcommon.records import COLUMNS, KeyValue, Record
from report_drafter.docx_reader import read
from report_drafter.plant_errors import good_draft

ROW = {**dict.fromkeys(COLUMNS, ""), "file_name": "pump note.pdf", "sha256": "ab" * 32, "status": "OK",
       "project_name": "Example Pump Station", "report_date": "2026-01-08", "doc_type": "Equipment report",
       "value_1": KeyValue(name="Flow", value="12.5", unit="L/s").pack(), "report_status": "PENDING"}


def scripted(system, user):
    if not system.startswith("You draft"):
        return json.dumps(ALL_PASS)
    d = json.loads(user.split("INPUTS\n", 1)[1])
    values = [KeyValue(name=v["field_name"], value=v["value"], unit=v["unit"]) for v in d["values"]]
    return json.dumps(good_draft(Record(project_name=d["project_name"], report_date=d["date"],
                                        doc_type=d["document_type"], values=values)))


@pytest.fixture
def start(tmp_path):
    opened = []

    def go(reply):
        model = Model(reply)
        sub = Subsystem("report_drafter.spoke", tmp_path / "scratch", model.url)
        opened.extend([sub, model])
        return sub

    yield go
    for thing in opened:
        thing.close()


def nothing_kept(sub):
    left = sub.left_on_disk()
    folders = [p for p in sub.data_dir.rglob("*") if p.is_dir()]
    return set(left) <= {"usage.csv"} and not folders and b"Pump" not in left.get("usage.csv", b"")


def test_row_to_final_report_keeps_nothing(start, tmp_path):
    sub = start(scripted)
    assert sub.ready == {"ready": "reports", "ops": ["report"]}
    data = sub.ask("report", row=ROW)["data"]
    assert data["status"] == "Final" and "passed all" in data["note"]
    assert [f["name"] for f in data["files"]] == ["pump-note_abababab_FINAL.docx", "pump-note_abababab_CHECK.md"]
    docx, check = (base64.b64decode(f["content_b64"]) for f in data["files"])
    (tmp_path / "out.docx").write_bytes(docx)
    assert read(tmp_path / "out.docx").values == [("Flow", "12.5", "L/s")] and b"Status: **Final**" in check
    assert nothing_kept(sub)
    assert sub.close() == 0


def test_doubtful_check_needs_review(start):
    sub = start(lambda system, user: scripted(system, user) if system.startswith("You draft") else "no idea")
    data = sub.ask("report", row=ROW)["data"]
    assert data["status"] == "Needs review" and data["files"][0]["name"].endswith("_NEEDS-REVIEW.docx")
    assert nothing_kept(sub)


def test_bad_row_fails_and_a_model_outage_can_be_retried(start):
    sub = start(lambda system, user: "")
    bad = sub.ask("report", row={**ROW, "value_1": "Flow | fast | L/s"})["data"]
    assert (bad["status"], bad["files"]) == ("FAILED", []) and "one number" in bad["note"]
    reply = sub.ask("report", row=ROW)
    assert not reply["ok"] and reply["retry"] and nothing_kept(sub)
