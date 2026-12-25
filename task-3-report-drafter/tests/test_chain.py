import os

import pytest

from kcommon.records import COLUMNS, EXTRACTIONS_TABLE, KeyValue
from kcommon.tables import Table
from report_drafter import chain as chain_module
from report_drafter.chain import Chain
from report_drafter.docx_reader import read


def row(key, **changes):
    r = {"file_name": f"pump {key}.pdf", "sha256": key * 8, "project_name": "Example Pump", "report_date": "2026-01-08",
         "doc_type": "Equipment report", "value_1": KeyValue(name="Flow", value="12.5", unit="L/s").pack(),
         "status": "OK", "report_status": "PENDING"}
    return {**r, **changes}


@pytest.fixture
def table(tmp_path):
    return Table(tmp_path / "t2" / f"{EXTRACTIONS_TABLE}.csv", COLUMNS)


@pytest.fixture
def sent(monkeypatch):
    messages = []
    monkeypatch.setattr(chain_module, "notify", lambda text: messages.append(text) or True)
    return messages


@pytest.fixture
def now():
    return [0.0]


@pytest.fixture
def chain(table, sent, tmp_path, now):
    return Chain(lambda: table, tmp_path / "out", clock=lambda: now[0])


def statuses(table):
    return [r["report_status"] for r in table.rows()]


def test_only_ok_and_pending_rows_are_done(chain, table, sent, model):
    for r in (row("a"), row("b", status="FLAGGED", report_status="SKIPPED"), row("c", report_status="Final"),
              row("d", status="FLAGGED")):
        table.append(r)
    assert chain.cycle() == 1
    assert statuses(table) == ["Final", "SKIPPED", "Final", "PENDING"]
    assert "pump-a_aaaaaaaa_FINAL.docx" in table.rows()[0]["report_note"]
    assert len(sent) == 1 and "Final" in sent[0] and "approve" in sent[0]
    assert chain.cycle() == 0 and len(sent) == 1


def test_needs_review_is_written_back(chain, table, sent, model):
    model.verdict = "no idea"
    table.append(row("a"))
    chain.cycle()
    assert statuses(table) == ["Needs review"] and "Model check completed" in table.rows()[0]["report_note"]


@pytest.mark.parametrize("changes", [{"value_1": "Flow 12.5"}, {"value_1": "Flow | fast | L/s"}, {"project_name": ""}])
def test_bad_data_fails_and_the_next_row_still_runs(chain, table, sent, model, changes):
    table.append(row("a", **changes))
    table.append(row("b"))
    assert chain.cycle() == 2
    assert statuses(table) == ["FAILED", "Final"] and table.rows()[0]["report_note"]
    assert "FAILED" in sent[0]


def test_model_outage_keeps_rows_pending_and_tells_once(chain, table, sent, model, now):
    model.fail_slots = {"PRIMARY", "FALLBACK"}
    table.append(row("a"))
    table.append(row("b"))
    chain.cycle()
    calls = len(model.calls)
    chain.cycle()
    assert len(model.calls) == calls  # not due yet
    now[0] = 61
    chain.cycle()
    assert len(model.calls) > calls
    assert statuses(table) == ["PENDING", "PENDING"] and len(sent) == 1
    model.fail_slots = set()
    now[0] = 9999
    assert chain.cycle() == 2 and statuses(table) == ["Final", "Final"]


@pytest.mark.parametrize("restart", [False, True])
def test_failed_status_write_does_not_redo_the_report(chain, table, sent, model, now, tmp_path, restart):
    table.append(row("a"))
    real = table.update
    table.update = lambda *a: (_ for _ in ()).throw(ConnectionError("https://secret"))
    chain.cycle()
    calls = len(model.calls)
    assert statuses(table) == ["PENDING"] and len(sent) == 1 and "secret" not in sent[0]
    table.update = real
    now[0] = 61
    if restart:
        chain = Chain(lambda: table, tmp_path / "out", clock=lambda: now[0])
    assert chain.cycle() == 1
    assert len(model.calls) == calls and statuses(table) == ["Final"]
    assert len(list((tmp_path / "out").glob("*.docx"))) == 1
    assert len(sent) == 2


def test_reset_to_pending_makes_a_fresh_report(chain, table, sent, model):
    table.append(row("a"))
    chain.cycle()
    table.update("sha256", "a" * 8, {"report_status": "PENDING", "value_1": "Flow | 20 | L/s"})
    chain.cycle()
    files = list(chain.out_dir.glob("*.docx"))
    assert len(files) == 1 and read(files[0]).values == [("Flow", "20", "L/s")]


def test_unexpected_error_and_missing_or_repeated_keys(chain, table, sent, model, monkeypatch):
    real = chain_module.make_report

    def sometimes(record, out_dir, stem):
        if "bad" in stem:
            raise KeyError("boom")
        return real(record, out_dir, stem)

    monkeypatch.setattr(chain_module, "make_report", sometimes)
    for r in (row("a", file_name="bad.pdf"), row("b", sha256=""), row("c"), row("c")):
        table.append(r)
    assert chain.cycle() == 1
    assert chain.cycle() == 0
    assert statuses(table) == ["PENDING", "PENDING", "Final", "PENDING"]
    assert len(sent) == 4


def test_unreadable_table_is_retried_and_told_once(sent, model, tmp_path):
    def broken():
        raise ConnectionError("https://secret")
    c = Chain(broken, tmp_path / "out")
    assert c.cycle() == 0 and c.cycle() == 0
    assert len(sent) == 1 and "secret" not in sent[0]


def test_relative_table_folder_and_waiting(monkeypatch, sent, model, capsys, tmp_path):
    monkeypatch.setattr(chain_module, "TASK_ROOT", tmp_path / "task-3")
    monkeypatch.setenv("LOCAL_TABLE_DIR", "../task-2/data")
    assert chain_module.main(["--once"]) == 0
    assert "Waiting" in capsys.readouterr().out
    assert not (tmp_path / "task-2").exists()  # no empty table left in Task 2's folder
    Table(tmp_path / "task-2" / "data" / f"{EXTRACTIONS_TABLE}.csv", COLUMNS).append(row("a"))
    monkeypatch.chdir(os.path.sep)
    assert chain_module.main(["--once"]) == 0
    assert "Finished 1 row(s)" in capsys.readouterr().out


def test_no_model_configured(monkeypatch, capsys):
    for slot in ("PRIMARY", "FALLBACK"):
        monkeypatch.setenv(f"{slot}_MODEL", "")
    assert chain_module.main(["--once"]) == 1
    assert "PRIMARY" in capsys.readouterr().out


def test_a_model_off_this_computer_stops_the_chain(monkeypatch, table, model, capsys):
    monkeypatch.setenv("PRIMARY_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LOCAL_TABLE_DIR", str(table.path.parent))
    table.append(row("a"))
    assert chain_module.main(["--once"]) == 1
    assert "PRIMARY" in capsys.readouterr().out and statuses(table) == ["PENDING"] and not model.calls
