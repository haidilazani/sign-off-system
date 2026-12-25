"""The subsystem as the hub runs it."""
import base64

import pytest
from bus import Model, Subsystem
from conftest import EXPECTED, SAMPLES, answer_for

from kcommon.records import COLUMNS, KeyValue, row_to_record


@pytest.fixture
def start(tmp_path):
    opened = []

    def go(reply):
        model = Model(reply)
        sub = Subsystem("file_extraction.spoke", tmp_path / "scratch", model.url)
        opened.extend([sub, model])
        return sub

    yield go
    for thing in opened:
        thing.close()


def sent(name):
    return {"name": name, "pdf_b64": base64.b64encode((SAMPLES / name).read_bytes()).decode()}


def test_every_sample_gives_its_expected_row_and_keeps_nothing(start):
    sub = start(lambda system, user: answer_for(user))
    assert sub.ready == {"ready": "extraction", "ops": ["extract"]}
    for name, exp in EXPECTED.items():
        row = sub.ask("extract", **sent(name))["data"]["row"]
        assert list(row) == COLUMNS and all(isinstance(v, str) for v in row.values())
        assert (row["file_name"], row["file_link"], row["status"]) == (name, "", exp["status"]), row["flags"]
        assert len(row["sha256"]) == 64 and row["project_name"] == exp["project_name"]
        assert row_to_record(row).values == [KeyValue(**v) for v in exp["values"]]
    left = sub.left_on_disk()
    assert set(left) == {"usage.csv"}
    assert not any(e["project_name"].encode() in left["usage.csv"] for e in EXPECTED.values() if e["project_name"])
    assert sub.close() == 0


@pytest.mark.parametrize("reply", [None, "Sure! The capacity is 150 kPa."])
def test_model_failure_is_a_retryable_failure_not_a_row(start, reply):
    got = start(lambda system, user: reply).ask("extract", **sent("concrete_test.pdf"))
    assert not got["ok"] and got["retry"] and "150" not in got["error"]
