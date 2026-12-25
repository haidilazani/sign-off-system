import ast
import re
from pathlib import Path

import pytest

from kcommon import llm, settings
from prospect_research import run, sheet

from .scripted import Script
from .site_server import FIRMS, FIXTURES


@pytest.fixture
def world(serve, monkeypatch):
    monkeypatch.setattr(llm, "transport", Script())
    servers = {name: serve(FIXTURES / name) for name in FIRMS}
    store = sheet.Store()
    for s in servers.values():
        store.companies.append({"company_url": s.url, "name": ""})
    return servers, store


def rows_by_url(store):
    return {r["url"]: r for r in store.prospects.rows()}


def test_end_to_end(world, fetcher):
    servers, store = world
    run.run(store, fetcher)
    rows = {name: rows_by_url(store)[s.url] for name, s in servers.items()}
    assert [rows[n]["status"] for n in FIRMS] == ["Needs approval"] * 2 + ["Site skipped"] * 3
    north = rows["northbank"]
    assert north["project"] == "Completed the Kestrel Road Drainage Upgrade in 2026."
    assert north["project_url"] == servers["northbank"].url + "projects"
    assert north["team_size_url"].endswith("/about") and north["fit_score"] == "4" and not north["approved_by"]
    assert rows["ferngrove"]["hiring"] == "Not stated" and rows["ferngrove"]["team_size"] == "Not stated"
    assert rows["halewood"]["hiring"] == "" and servers["halewood"].hits == ["/robots.txt"]
    reasons = " | ".join(r["reason"] for r in store.skipped.rows())
    assert all(x in reasons for x in ("robots.txt disallows", "HTTP 403", "JavaScript"))


def test_rerun_adds_nothing_and_leaves_human_rows(world, fetcher):
    servers, store = world
    run.run(store, fetcher)
    north, fern = servers["northbank"].url, servers["ferngrove"].url
    store.prospects.update("url", north, {"status": "Approved", "subject": "Ken's wording"})
    store.prospects.update("url", fern, {"approved_by": "Ken"})
    before = store.prospects.rows()
    assert run.run(store, fetcher) == []
    assert run.run(store, fetcher, redo=north) == [] and run.run(store, fetcher, redo=fern) == []
    assert store.prospects.rows() == before


def test_redo_refreshes_a_machine_row_in_place(world, fetcher):
    servers, store = world
    url = servers["northbank"].url
    run.run(store, fetcher, url=url)
    store.prospects.update("url", url, {"subject": "old"})
    run.run(store, fetcher, redo=url)
    assert len(store.prospects.rows()) == 1 and store.prospects.rows()[0]["subject"] != "old"


def test_edit_made_during_the_run_wins(world, fetcher, monkeypatch):
    servers, store = world
    url = servers["northbank"].url
    store.prospects.append({"url": url, "status": "Model failed"})
    real = fetcher.fetch_site

    def while_ken_types(u):
        store.prospects.update("url", url, {"status": "Rejected"})
        return real(u)

    monkeypatch.setattr(fetcher, "fetch_site", while_ken_types)
    assert "left alone" in run.run(store, fetcher)[0][1]
    assert rows_by_url(store)[url]["status"] == "Rejected"


def test_model_failure_is_retried_next_run(world, fetcher, monkeypatch):
    servers, store = world
    url = servers["northbank"].url
    monkeypatch.setattr(llm, "transport", lambda *a: llm.Reply("", "primary", "m"))
    assert run.run(store, fetcher, url=url)[0][1] == "Model failed"
    assert rows_by_url(store)[url]["hiring"] == ""
    monkeypatch.setattr(llm, "transport", Script())
    assert run.run(store, fetcher, limit=1)[0][1] == "Needs approval"


def test_limit(world, fetcher):
    servers, store = world
    assert len(run.run(store, fetcher, limit=2)) == 2 and len(store.prospects.rows()) == 2


def test_formulas_are_defused():
    assert sheet.safe("=HYPERLINK(1)").startswith("'") and sheet.safe("Revit") == "Revit"


def test_package_cannot_send_anything():
    banned_modules = {"smtplib", "email", "imaplib", "poplib", "aiosmtplib", "sendgrid", "mailgun", "resend",
                      "yagmail", "telegram", "twilio", "slack_sdk", "boto3", "googleapiclient", "kcommon.notify"}
    endpoints = re.compile(r"smtp|sendmail|sendMessage|send_message|sendgrid|mailgun|api\.telegram|gmail|"
                           r"hooks\.slack|webhook|\.post\(|\.put\(|method=.POST", re.I)
    files = list((Path(run.__file__).parent).rglob("*.py"))
    assert len(files) >= 8
    for path in files:
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [f"{node.module or ''}.{a.name}" for a in node.names]
                names += [a.name for a in node.names]
            for n in names:
                assert n not in banned_modules and n.split(".")[0] not in banned_modules and n != "notify", \
                    f"{path.name} imports {n}"
        assert not endpoints.search(source), f"{path.name}: {endpoints.search(source).group(0)}"


def test_a_model_off_this_computer_stops_the_run(world, fetcher, monkeypatch):
    _, store = world
    monkeypatch.setenv("PRIMARY_BASE_URL", "https://api.example.com/v1")
    with pytest.raises(settings.SettingsError, match="PRIMARY"):
        run.run(store, fetcher)
    assert store.prospects.rows() == []
