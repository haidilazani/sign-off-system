"""Everything runs offline: llm.transport is replaced by a scripted stand-in."""
import json
from types import SimpleNamespace

import pytest

from kcommon import llm
from kcommon.records import KeyValue, Record
from report_drafter import inputs
from report_drafter.plant_errors import good_draft

ALL_PASS = {k: {"passed": True, "reason": "compared with the inputs"}
            for k in ("values_present", "units_match", "nothing_added", "headings_filled")}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    for name in ("LOCAL_TABLE_DIR", "MAX_OUTPUT_TOKENS"):
        monkeypatch.setenv(name, "")
    for port, slot in enumerate(("PRIMARY", "FALLBACK", "CHECKER"), 1):
        monkeypatch.setenv(f"{slot}_BASE_URL", f"http://127.0.0.1:{port}/v1")
        monkeypatch.setenv(f"{slot}_MODEL", f"stand-in-{slot.lower()}")
        monkeypatch.setenv(f"{slot}_API_KEY", "none")
    monkeypatch.setattr(llm, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "transport", lambda *a: pytest.fail("a test tried to call a model"))


@pytest.fixture
def record():
    return inputs.tidy(Record(project_name="Example Pump Station Block 7", report_date="2026-01-08",
                              doc_type="Equipment report", source_file="sample.pdf", values=[
                                  KeyValue(name="Flow", value="1200", unit="L/s"),
                                  KeyValue(name="Pressure", value="75.0", unit="bar"),
                                  KeyValue(name="Units installed", value="4", unit="count")]))


@pytest.fixture
def model(monkeypatch):
    """A scripted model. Set .draft or .verdict to a dict, a string, or an exception to raise."""
    script = SimpleNamespace(draft=None, verdict=ALL_PASS, calls=[], fail_slots=set())

    def transport(p, system, user, max_tokens, json_mode):
        step = "draft" if system.startswith("You draft") else "check"
        script.calls.append((step, p.slot))
        answer = script.draft if step == "draft" else script.verdict
        if p.slot in script.fail_slots:
            answer = ""
        if step == "draft" and answer is None:
            data = json.loads(user.split("INPUTS\n", 1)[1])
            answer = good_draft(Record(project_name=data["project_name"], report_date=data["date"],
                                       doc_type=data["document_type"],
                                       values=[KeyValue(name=v["field_name"], value=v["value"], unit=v["unit"])
                                               for v in data["values"]]))
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return llm.Reply(text=text, provider=p.slot.lower(), model=p.model)

    monkeypatch.setattr(llm, "transport", transport)
    return script
