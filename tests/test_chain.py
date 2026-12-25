"""The demo that matters: PDFs dropped in, rows, checked reports and messages out, as two real programs."""
import csv
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("dry_run", ROOT / "tools" / "dry_run.py")
dry_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dry_run)


def rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return {r["file_name"]: r for r in csv.DictReader(f)}


def test_chain_end_to_end_and_repeat(tmp_path):
    first = dry_run.run(tmp_path)
    assert first["codes"] == [0, 0]
    got = rows(first["table"])
    assert len(got) == len(dry_run.EXPECTED)
    for name, exp in dry_run.EXPECTED.items():
        assert got[name]["status"] == exp["status"], (name, got[name]["flags"])
        assert got[name]["report_status"] == ("Final" if exp["status"] == "OK" else "SKIPPED"), got[name]["report_note"]
    reports = sorted(p.name for p in first["reports"].iterdir())
    assert sum(n.endswith(".docx") for n in reports) == sum(e["status"] == "OK" for e in dry_run.EXPECTED.values())

    again = dry_run.run(tmp_path)  # nothing new was dropped
    assert rows(again["table"]) == got and sorted(p.name for p in again["reports"].iterdir()) == reports
