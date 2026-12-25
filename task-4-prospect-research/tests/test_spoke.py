"""The subsystem as the hub runs it."""
from types import SimpleNamespace

import pytest

from prospect_research.sheet import PROSPECT_COLUMNS

from .bus import Model, Subsystem
from .scripted import Script
from .site_server import FIXTURES


@pytest.fixture
def start(tmp_path):
    opened = []

    def go(module, reply):
        model = Model(reply)
        sub = Subsystem(module, tmp_path / "scratch", model.url)
        opened.extend([sub, model])
        return sub

    yield go
    for thing in opened:
        thing.close()


def scripted():
    script, slot = Script(), SimpleNamespace(slot="PRIMARY")
    return lambda system, user: script(slot, system, user, 0, True).text


def test_site_to_row_keeps_nothing(start, serve):
    sub = start("tests.spoke_local", scripted())
    assert sub.ready == {"ready": "research", "ops": ["research"]}
    url = serve(FIXTURES / "northbank").url
    data = sub.ask("research", url=url, name="")["data"]
    row = data["row"]
    assert sorted(row) == sorted(PROSPECT_COLUMNS) and data["skipped"] == []
    assert (row["company"], row["url"], row["status"]) == ("Northbank Sample Consultants", url, "Needs approval")
    assert row["project"] == "Completed the Kestrel Road Drainage Upgrade in 2026." and row["fit_score"] == "4"
    left = sub.left_on_disk()
    assert set(left) == {"usage.csv"} and b"Northbank" not in left["usage.csv"] and b"Kestrel" not in left["usage.csv"]
    assert sub.close() == 0


def test_refused_page_is_reported_not_guessed(start, serve):
    url = serve(FIXTURES / "marlstone").url
    data = start("tests.spoke_local", scripted()).ask("research", url=url, name="Marlstone")["data"]
    assert data["row"]["status"] == "Site skipped" and data["skipped"] == [{"url": url, "reason": "HTTP 403"}]


def test_model_failure_is_a_retryable_failure(start, serve):
    url = serve(FIXTURES / "northbank").url
    reply = start("tests.spoke_local", lambda system, user: "").ask("research", url=url, name="")
    assert not reply["ok"] and reply["retry"] and "Northbank" not in reply["error"]


def test_the_real_subsystem_refuses_this_computer_and_bad_addresses(start, serve):
    server = serve(FIXTURES / "northbank")
    sub = start("prospect_research.spoke", scripted())
    data = sub.ask("research", url=server.url, name="")["data"]
    assert data["row"]["status"] == "Site skipped" and "private or local" in data["skipped"][0]["reason"]
    assert server.hits == []
    bad = sub.ask("research", url="ftp://secret.example", name="")
    assert not bad["ok"] and not bad["retry"] and "secret" not in bad["error"]
