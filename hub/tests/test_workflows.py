"""The hub's rules with a real vault and a scripted set of subsystems that runs nothing by itself."""
import base64
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secure_hub import config  # noqa: E402  (also makes kcommon importable)
from kcommon.records import COLUMNS  # noqa: E402
from secure_hub.config import SUBSYSTEMS  # noqa: E402
from secure_hub.supervisor import Outcome  # noqa: E402
from secure_hub.vault import KdfParams, Locked, Vault, VaultError, WrongPassword  # noqa: E402
from secure_hub.workflows import MAX_PDF, PROSPECT_COLUMNS, Hub, HubError  # noqa: E402

NAME = "Test Owner"
PASS = "correct horse battery"
PDF = b"%PDF-1.7 made-up content MARKER"
ROW = {"file_name": "a.pdf", "project_name": "Example Pump", "report_date": "2026-01-08", "doc_type": "Report",
       "value_1": "Flow | 12.5 | L/s", "status": "OK", "flags": ""}
ROW = {**dict.fromkeys(COLUMNS, ""), **ROW}
CHUNKS = {"doc": "a", "pages": 2, "empty_pages": 0, "chunks": [{"page": 1, "text": "The flow is 12.5 L/s."}]}


class Bench:
    """Takes the place of the Supervisor. A test decides what each job's outcome is."""

    def __init__(self, starts, handler, stopped=()):
        self.stopped, self.starts = set(stopped), starts
        self.names, self.handler = {s.name for s in starts}, handler
        self.jobs, self.cancelled, self.closed, self.working = [], [], False, False

    def start(self): pass
    def close(self): self.closed = True
    def busy(self): return self.working
    def runs(self, name): return name in self.names
    def submit(self, name, job_id, delay_s=0): self.jobs.append((name, job_id, delay_s))
    def cancel(self, name, job_id): self.cancelled.append(job_id)
    def halt(self, name): self.stopped.add(name)
    def resume(self, name): self.stopped.discard(name)

    def status(self):
        return [{"name": s.name, "label": s.label, "state": "up", "queued": 0, "detail": ""} for s in SUBSYSTEMS]

    def take(self, op):
        """The next waiting job with this op, as (name, id, data)."""
        for i, (name, job_id, _) in enumerate(self.jobs):
            request = self.handler.payload(name, job_id)
            if request and request[0] == op:
                del self.jobs[i]
                return name, job_id, request[1]
        raise AssertionError(f"no {op} job in {self.jobs}")

    def finish(self, op, data=None, **outcome):
        name, job_id, sent = self.take(op)
        self.handler.finished(name, job_id, Outcome(data is not None, data=data or {}, **outcome))
        return sent


class NoRelay:
    port = 5

    def __init__(self, base_url, models): self.asked, self.stopped = (base_url, models), False
    def start(self): return "http://127.0.0.1:5/v1"
    def stop(self): self.stopped = True


@pytest.fixture
def now():
    return [1_800_000_000.0]


@pytest.fixture
def make(tmp_path, now):
    made = []

    def build(**env):
        for old in made:
            old.close()
        settings = config.load({"HUB_HOME": str(tmp_path / "home"), "PRIMARY_MODEL": "m", **env})
        made.append(Hub(settings, Vault(settings.vault_dir, KdfParams(1, 1, 64)), supervise=Bench, relay=NoRelay,
                        clock=lambda: now[0]))
        return made[-1]
    yield build
    for hub in made:
        hub.close()


@pytest.fixture
def hub(make):
    h = make()
    h.create(NAME, PASS)
    return h


def last(hub):
    return hub.overview()["messages"][-1]


def only_doc(hub):
    [doc] = hub.overview()["documents"]
    return doc


def extracted(hub, **changes):
    hub._supervisor.finish("extract", {"row": {**ROW, **changes}})


def reported(hub, status="Final", files=None, note=""):
    files = [{"name": "a_FINAL.docx", "content_b64": base64.b64encode(b"docx").decode()}] if files is None else files
    hub._supervisor.finish("report", {"status": status, "note": note, "files": files})


def test_a_document_goes_through_the_whole_chain(hub):
    doc_id = hub.upload("folder/a.pdf", PDF)
    assert only_doc(hub)["working"] == ["extraction", "guidelines"]
    sent = hub._supervisor.finish("chunk", CHUNKS)
    assert sent == {"name": "a.pdf", "pdf_b64": base64.b64encode(PDF).decode()}
    extracted(hub)
    assert "Flow | 12.5 | L/s" in last(hub)["text"]
    reported(hub)
    doc = only_doc(hub)
    assert (doc["id"], doc["indexed"], doc["extraction"], doc["report"]) == (doc_id, True, "OK", "Final")
    assert doc["working"] == doc["failed"] == [] and doc["files"] == last(hub)["files"]
    assert hub.file(doc["files"][0]["id"]) == ("a_FINAL.docx", b"docx")
    assert hub.file(doc_id) == ("a.pdf", PDF)
    assert hub.vault.list("job") == []


@pytest.mark.parametrize("status,kind", [("FLAGGED", "warning"), ("ERROR", "error")])
def test_only_an_ok_extraction_leads_to_a_report(hub, status, kind):
    hub.upload("a.pdf", PDF)
    extracted(hub, status=status, flags="date is missing")
    assert last(hub)["kind"] == kind and "date is missing" in last(hub)["text"]
    with pytest.raises(AssertionError):
        hub._supervisor.take("report")


def test_uploads_are_checked(hub):
    first = hub.upload("a.pdf", PDF)
    with pytest.raises(HubError) as e:
        hub.upload("b.pdf", PDF)
    assert e.value.status == 409 and e.value.extra == {"id": first}
    with pytest.raises(HubError):
        hub.upload("a.pdf", b"PK\x03\x04")
    with pytest.raises(HubError) as e:
        hub.upload("a.pdf", b"%PDF-" + b"0" * MAX_PDF)
    assert e.value.status == 413


@pytest.mark.parametrize("raw,shown", [("../../etc/passwd", "passwd"), ("C:\\x\\a.pdf", "a.pdf"), ("", "document.pdf"),
                                       ("a\u202efdp.exe", "afdp.exe"), ("a\r\nX: y.pdf", "aX: y.pdf"),
                                       ("x" * 500 + ".pdf", "x" * 150 + ".pdf"), ("...", "document.pdf")])
def test_file_names_are_tamed(hub, raw, shown):
    hub.upload(raw, PDF)
    assert only_doc(hub)["name"] == shown


def test_a_question_carries_all_chunks_and_nothing_else(hub):
    hub.ask("What is the flow?")
    assert "no document" in last(hub)["text"].lower() and hub._supervisor.jobs == []
    doc_id = hub.upload("a.pdf", PDF)
    hub.ask("What is the flow?")
    assert "still being read" in last(hub)["text"]
    hub._supervisor.finish("chunk", CHUNKS)
    hub.ask("What is the flow?")
    sent = hub._supervisor.finish("ask", {"text": "12.5 L/s (a, p. 1)", "found": True, "warning": "", "model": "m",
                                          "cites": [{"doc": "a", "page": 1}]})
    assert sent == {"question": "What is the flow?", "documents": [{"doc": "a", "chunks": CHUNKS["chunks"]}]}
    assert (last(hub)["kind"], last(hub)["source"]) == ("answer", "guidelines")
    hub.delete_document(doc_id)
    assert not any("12.5" in m["text"] for m in hub.overview()["messages"])


def test_two_documents_with_one_name_get_different_labels(hub):
    for i in range(2):
        hub.upload("a.pdf", PDF + bytes([i]))
        hub._supervisor.finish("chunk", CHUNKS)
    assert sorted(c["doc"] for c in hub.vault.list("chunks")) == ["a", "a-2"]


def test_an_answer_without_clean_citations_counts_as_about_every_document(hub):
    ids = []
    for i, name in enumerate(("a", "b")):
        ids.append(hub.upload(f"{name}.pdf", PDF + bytes([i])))
        hub._supervisor.finish("chunk", {**CHUNKS, "doc": name})
    hub.ask("Flow?")
    hub._supervisor.finish("ask", {"text": "SECRET", "found": True, "warning": "no citation", "model": "m", "cites": []})
    hub.delete_document(ids[1])
    assert not any("SECRET" in m["text"] for m in hub.overview()["messages"])


def test_an_answer_written_while_a_document_is_deleted_is_thrown_away(hub):
    ids = []
    for i, name in enumerate(("a", "b")):
        ids.append(hub.upload(f"{name}.pdf", PDF + bytes([i])))
        hub._supervisor.finish("chunk", {**CHUNKS, "doc": name})
    hub.ask("Flow?")
    name, job_id, _ = hub._supervisor.take("ask")
    hub.delete_document(ids[1])
    answer = {"text": "SECRET", "found": True, "warning": "", "model": "m", "cites": [{"doc": "a", "page": 1}]}
    hub._supervisor.handler.finished(name, job_id, Outcome(True, data=answer))
    assert not any("SECRET" in m["text"] for m in hub.overview()["messages"])
    assert [d["doc"] for d in hub._supervisor.take("ask")[2]["documents"]] == ["a"]


def test_failures_are_tried_three_times_and_then_wait_for_the_user(hub):
    doc_id = hub.upload("a.pdf", PDF)
    for _ in range(2):
        hub._supervisor.finish("extract", error="model is off", retry=True)
        assert only_doc(hub)["failed"] == []
    assert [d for _, _, d in hub._supervisor.jobs] == [0, 20]
    hub._supervisor.finish("extract", error="model is off", retry=True)
    assert only_doc(hub)["failed"] == ["extraction"] and only_doc(hub)["working"] == ["guidelines"]
    assert last(hub)["kind"] == "error" and "model is off" in last(hub)["text"]
    hub.retry(doc_id)
    assert only_doc(hub)["failed"] == []
    extracted(hub)
    assert only_doc(hub)["extraction"] == "OK"


def test_a_failure_that_cannot_improve_is_not_repeated(hub):
    hub.upload("a.pdf", PDF)
    hub._supervisor.finish("chunk", error="damaged")
    assert only_doc(hub)["failed"] == ["guidelines"]


def test_a_failed_report_can_be_retried(hub):
    doc_id = hub.upload("a.pdf", PDF)
    extracted(hub)
    reported(hub, "FAILED", [])
    assert only_doc(hub)["failed"] == ["reports"]
    hub.retry(doc_id)
    assert "reports" in only_doc(hub)["working"] and only_doc(hub)["failed"] == []
    reported(hub)
    assert only_doc(hub)["report"] == "Final"


@pytest.mark.parametrize("op,data", [
    ("extract", {}), ("extract", {"row": []}), ("extract", {"row": {"status": "OK"}}),
    ("extract", {"row": {**ROW, "status": "GREAT"}}), ("extract", {"row": {**ROW, "flags": 5}}),
    ("chunk", {**CHUNKS, "chunks": [5]}), ("chunk", {**CHUNKS, "doc": None})])
def test_results_that_do_not_fit_change_nothing(hub, op, data):
    hub.upload("a.pdf", PDF)
    hub._supervisor.finish(op, data)
    assert len(only_doc(hub)["failed"]) == 1 and "does not fit" in last(hub)["text"]
    assert hub.vault.list("row") == hub.vault.list("chunks") == []


@pytest.mark.parametrize("files", [[{"name": "a.docx", "content_b64": "***"}],
                                   [{"name": "run.command", "content_b64": "AAAA"}], [{}], "x"])
def test_bad_report_files_are_refused(hub, files):
    hub.upload("a.pdf", PDF)
    extracted(hub)
    reported(hub, files=files)
    assert only_doc(hub)["failed"] == ["reports"] and hub.vault.list("report") == []


def test_broken_characters_from_a_subsystem_can_still_be_shown(hub):
    hub.upload("a.pdf", PDF)
    extracted(hub, project_name="bad \ud800 \x00 name")
    json.dumps(hub.overview(), ensure_ascii=False).encode("utf-8")


def test_deleting_removes_every_trace_and_ignores_a_late_result(hub):
    doc_id = hub.upload("a.pdf", PDF)
    hub._supervisor.finish("chunk", CHUNKS)
    extracted(hub)
    late = hub._supervisor.take("report")
    hub.delete_document(doc_id)
    assert late[1] in hub._supervisor.cancelled
    hub._supervisor.handler.finished(*late[:2], Outcome(True, data={"status": "Final", "note": "", "files": []}))
    assert hub.vault.list() == []
    with pytest.raises(HubError) as e:
        hub.delete_document(doc_id)
    assert e.value.status == 404


def test_clearing_the_chat_drops_waiting_questions_but_not_documents(hub):
    hub.upload("a.pdf", PDF)
    hub._supervisor.finish("chunk", CHUNKS)
    hub.ask("Flow?")
    hub.clear_messages()
    assert hub.overview()["messages"] == []
    assert [j["op"] for j in hub.vault.list("job")] == ["extract"]


def test_unfinished_jobs_survive_a_lock(hub):
    hub.upload("a.pdf", PDF)
    old = hub._supervisor
    hub.lock()
    assert old.closed and hub.state() == "locked"
    with pytest.raises(Locked):
        hub.overview()
    assert old.handler.payload("extraction", old.jobs[0][1]) is None
    assert hub.unlock(NAME, PASS) == 0
    hub._supervisor.finish("chunk", CHUNKS)
    extracted(hub)
    assert only_doc(hub)["extraction"] == "OK"


def test_a_result_from_before_the_lock_is_ignored_even_after_a_quick_unlock(hub):
    hub.upload("a.pdf", PDF)
    old = hub._supervisor
    name, job_id, _ = old.take("extract")
    hub.lock()
    hub.unlock(NAME, PASS)
    old.handler.finished(name, job_id, Outcome(True, data={"row": ROW}))
    assert hub.vault.list("row") == []
    extracted(hub)
    assert len(hub.vault.list("row")) == 1


def test_locking_while_jobs_finish_never_leaves_half_a_result(hub):
    """Many tries at the same moment: afterwards each document has either its row or its job, never both."""
    for i in range(20):
        hub.upload(f"{i}.pdf", PDF + bytes([i]))
        bench = hub._supervisor
        name, job_id, _ = bench.take("extract")
        gate = threading.Barrier(2)

        def finish():
            gate.wait()
            bench.handler.finished(name, job_id, Outcome(True, data={"row": {**ROW, "status": "FLAGGED"}}))
        t = threading.Thread(target=finish)
        t.start()
        gate.wait()
        hub.lock()
        t.join()
        assert not hub.vault.unlocked
        hub.unlock(NAME, PASS)
        rows = {r["document"] for r in hub.vault.list("row")}
        jobs = {j["document"] for j in hub.vault.list("job") if j["op"] == "extract"}
        assert not rows & jobs and len(rows | jobs) == i + 1


def test_a_second_unlock_needs_the_right_password_and_changes_the_session_only(hub):
    bench = hub._supervisor
    with pytest.raises(WrongPassword):
        hub.unlock(NAME, "not the password")
    assert hub.state() == "unlocked" and hub.unlock(NAME, PASS) == 1 and hub._supervisor is bench


def test_the_overview_names_the_owner_as_typed_at_create(hub):
    hub.lock()
    hub.unlock(" test OWNER ", PASS)
    assert hub.overview()["hub"]["account"] == NAME


def test_changing_the_password_keeps_the_hub_and_its_session_open(hub):
    doc_id, epoch, bench = hub.upload("a.pdf", PDF), hub.epoch, hub._supervisor
    hub.change_password(PASS, "a brand new secret")
    assert (hub.epoch, hub._supervisor, hub.state()) == (epoch, bench, "unlocked") and not bench.closed
    log = (hub.config.vault_dir / "audit.log").read_text()
    assert '"account.password_changed", "fields": {}' in log
    assert not any(text in log for text in (NAME, PASS, "brand new"))
    hub.lock()
    with pytest.raises(WrongPassword):
        hub.unlock(NAME, PASS)
    assert hub.unlock(NAME, "a brand new secret") == 1 and hub.file(doc_id) == ("a.pdf", PDF)
    assert hub.overview()["hub"]["audit_ok"]


def test_a_wrong_current_password_changes_nothing(hub):
    with pytest.raises(WrongPassword):
        hub.change_password("not the password", "a brand new secret")
    assert hub.state() == "unlocked" and "password_changed" not in (hub.config.vault_dir / "audit.log").read_text()
    assert hub.unlock(NAME, PASS) == 1


def test_a_locked_hub_does_not_change_the_password(hub):
    hub.lock()
    with pytest.raises(Locked):
        hub.change_password(PASS, "a brand new secret")


def test_idle_locking_waits_for_a_running_job_and_ignores_polling(hub, now):
    now[0] += 14 * 60
    hub.overview()
    assert not hub.lock_if_idle()
    now[0] += 60
    hub._supervisor.working = True
    assert not hub.lock_if_idle()
    hub._supervisor.working = False
    assert hub.lock_if_idle() and hub.state() == "locked"


def test_a_job_that_never_ends_holds_the_vault_open_for_five_minutes_at_most(hub, now):
    hub._supervisor.working = True
    now[0] += 20 * 60 - 1
    assert not hub.lock_if_idle()
    now[0] += 1
    assert hub.lock_if_idle() and not hub.vault.unlocked


def test_a_clock_set_back_counts_as_idle(hub, now):
    now[0] -= 3600
    assert hub.lock_if_idle()


def test_research_is_off_by_default(hub):
    with pytest.raises(HubError) as e:
        hub.research("https://example.com")
    assert e.value.status == 409 and hub.overview()["messages"] == []


def test_research_result_is_stored_and_shown(make):
    hub = make(RESEARCH_ALLOW_INTERNET="1")
    hub.create(NAME, PASS)
    hub.research("example.com")
    row = {**dict.fromkeys(PROSPECT_COLUMNS, ""), "company": "Example", "status": "Needs approval", "subject": "S", "opening": "O", "fit_score": "3",
           "fit_reason": "why", "note": "", "hiring": "Hiring a surveyor", "hiring_url": "https://example.com/jobs",
           "project": "Not stated"}
    sent = hub._supervisor.finish("research", {"row": row, "skipped": [{"url": "https://example.com/x", "reason": "r"}]})
    assert sent == {"url": "https://example.com", "name": ""}
    assert "https://example.com/jobs" in last(hub)["text"] and "Not stated" not in last(hub)["text"]
    assert len(hub.vault.list("prospect")) == 1
    hub.clear_messages()
    assert hub.vault.list() == []


@pytest.mark.parametrize("url", ["", "localhost", "http://127.0.0.1:8765/", "http://10.0.0.1", "file:///etc/passwd",
                                 "https://u:p@example.com", "http://[::1]/", "https://a b.com", "https://x.local",
                                 "http://[bad", "javascript://a.b/%0a"])
def test_research_refuses_addresses_that_are_not_public_websites(make, url):
    hub = make(RESEARCH_ALLOW_INTERNET="1")
    hub.create(NAME, PASS)
    with pytest.raises(HubError) as e:
        hub.research(url)
    assert e.value.status == 400


def test_research_waiting_when_it_is_switched_off_is_dropped(make):
    hub = make(RESEARCH_ALLOW_INTERNET="1")
    hub.create(NAME, PASS)
    hub.research("https://example.com")
    hub.lock()
    hub = make()
    hub.unlock(NAME, PASS)
    assert hub.vault.list("job") == [] and "off" in last(hub)["text"]


# --- what the page shows of it ---

RESULT = {"project_name": "Example Pump", "report_date": "2026-01-08", "doc_type": "Report", "confidence": "high",
          "flags": "", "values": [{"name": "Flow", "value": "12.5", "unit": "L/s"}], "report_note": ""}


def topics(hub):
    return [m["topic"] for m in hub.overview()["messages"]]


def test_messages_about_documents_and_questions_have_their_topic(hub):
    hub.ask("Flow?")  # answered by the hub itself
    assert topics(hub) == ["question"] * 2
    hub.clear_messages()
    hub.upload("a.pdf", PDF)
    hub.ask("Flow?")  # the document is still being read
    assert topics(hub) == ["document"] + ["question"] * 2
    hub._supervisor.finish("chunk", CHUNKS)
    extracted(hub)
    reported(hub)
    hub.clear_messages()
    hub.ask("Flow?")
    hub._supervisor.finish("ask", {"text": "12.5", "found": True, "warning": "", "model": "m", "cites": []})
    hub.ask("Flow?")
    hub._supervisor.finish("ask", error="model is off")
    assert topics(hub) == ["question"] * 4 and last(hub)["kind"] == "error"


def test_every_step_of_a_document_has_the_topic_document(hub):
    hub.upload("a.pdf", PDF)
    hub._supervisor.finish("chunk", error="damaged")
    extracted(hub)
    reported(hub)
    assert topics(hub) == ["document"] * 4


def test_messages_about_research_have_their_topic(make):
    hub = make(RESEARCH_ALLOW_INTERNET="1")
    hub.create(NAME, PASS)
    hub.research("https://example.com")
    hub._supervisor.finish("research", {"row": prospect("Example"), "skipped": []})
    hub.research("https://example.org")
    hub._supervisor.finish("research", error="no answer")
    hub.research("https://example.net")
    hub.lock()
    hub = make()
    hub.unlock(NAME, PASS)
    assert topics(hub) == ["research"] * 6 and "is off" in last(hub)["text"]


def test_the_result_of_a_document(hub):
    hub.upload("a.pdf", PDF)
    assert only_doc(hub)["result"] is None
    extracted(hub, confidence="high")
    assert only_doc(hub)["result"] == RESULT
    reported(hub, "Needs review", note="A number is missing")
    assert only_doc(hub)["result"] == {**RESULT, "report_note": "A number is missing"}


def test_the_reason_of_a_failed_extraction_is_part_of_the_result(hub):
    hub.upload("a.pdf", PDF)
    extracted(hub, status="ERROR", flags="not a PDF", value_1="", project_name="")
    assert only_doc(hub)["result"]["flags"] == "not a PDF" and only_doc(hub)["result"]["values"] == []


@pytest.mark.parametrize("cell", ["Flow 12.5", "a | b", "a | b | c | d", "|"])
def test_a_value_that_cannot_be_split_is_shown_whole(hub, cell):
    hub.upload("a.pdf", PDF)
    extracted(hub, value_2=cell)
    assert only_doc(hub)["result"]["values"] == [*RESULT["values"], {"name": cell, "value": "", "unit": ""}]


@pytest.mark.parametrize("seen_before", [True, False])
def test_a_damaged_row_costs_only_its_own_result(hub, seen_before):
    for i in range(2):
        hub.upload(f"{i}.pdf", PDF + bytes([i]))
        extracted(hub)
    if not seen_before:  # damaged at a moment when the vault still counts it as healthy
        real = hub.vault.damaged
        hub.vault.damaged = lambda: []
    damage(hub, hub.vault.list("row")[0]["id"])
    first, second = hub.overview()["documents"]
    assert first["result"] is None and second["result"]["project_name"] == "Example Pump"
    assert hub.overview()["hub"]["damaged"] == 1
    if not seen_before:
        hub.vault.damaged = real
    hub.remove_damaged()
    assert hub.overview()["hub"]["damaged"] == 0
    assert hub.overview()["documents"][0]["failed"] == ["extraction"]  # so the page offers to try again


def prospect(company):
    return {**dict.fromkeys(PROSPECT_COLUMNS, ""), "company": company, "status": "Needs approval"}


def test_prospects_are_newest_first_and_without_damaged_ones(make):
    hub = make(RESEARCH_ALLOW_INTERNET="1")
    hub.create(NAME, PASS)
    assert hub.overview()["prospects"] == []
    skipped = [{"url": "https://example.com/x", "reason": "not found"}]
    for i in range(3):
        hub.research(f"https://example.com/{i}")
        hub._supervisor.finish("research", {"row": prospect(f"Example {i}"), "skipped": skipped})
    newest, middle, oldest = hub.overview()["prospects"]
    assert newest == {"id": hub.vault.list("prospect")[-1]["id"], "url": "https://example.com/2",
                      "created": hub.vault.list("prospect")[-1]["created"], "row": prospect("Example 2"),
                      "skipped": skipped}
    damage(hub, middle["id"])
    hub.lock()
    hub.unlock(NAME, PASS)
    assert [p["id"] for p in hub.overview()["prospects"]] == [newest["id"], oldest["id"]]
    assert hub.overview()["hub"]["damaged"] == 1


def test_only_the_newest_fifty_prospects_are_shown(hub):
    for i in range(52):
        hub.vault.put("prospect", json.dumps({"row": prospect(str(i)), "skipped": []}).encode(), {"url": "u"})
    shown = [p["row"]["company"] for p in hub.overview()["prospects"]]
    assert shown == [str(i) for i in range(51, 1, -1)]


def test_polling_does_not_decrypt_anything_again(hub, monkeypatch):
    hub.upload("a.pdf", PDF)
    extracted(hub)
    hub.vault.put("prospect", json.dumps({"row": prospect("x"), "skipped": []}).encode(), {"url": "u"})
    first = hub.overview()
    monkeypatch.setattr(hub.vault, "get", lambda obj_id: pytest.fail("decrypted again"))
    assert hub.overview() == first and first["prospects"] and first["documents"][0]["result"]


def test_nothing_readable_reaches_the_disk(hub, tmp_path):
    hub.upload("confidential-name.pdf", PDF)
    hub._supervisor.finish("chunk", CHUNKS)
    extracted(hub)
    reported(hub)
    hub.ask("What about the MARKER?")
    hub.lock()
    everything = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    for text in (b"MARKER", b"confidential-name", b"Example Pump", b"12.5", PASS.encode(), NAME.encode()):
        assert text not in everything


def test_the_audit_log_shows_when_it_was_changed(hub):
    assert hub.overview()["hub"]["audit_ok"]
    hub.lock()
    log = hub.config.vault_dir / "audit.log"
    log.write_bytes(log.read_bytes().replace(b"vault.created", b"vault.creates"))
    hub.unlock(NAME, PASS)
    assert hub.overview()["hub"]["audit_ok"] is False


def test_an_audit_log_that_cannot_be_written_is_not_ok(hub):
    hub._audit.record = lambda *a, **k: 1 / 0
    hub.upload("a.pdf", PDF)
    assert hub.overview()["hub"]["audit_ok"] is False


# --- replies made up by a subsystem that has been taken over ---

def big_report(n, size=10):
    return {"status": "Final", "note": "", "files": [
        {"name": f"{i}.docx", "content_b64": base64.b64encode(b"x" * size).decode()} for i in range(n)]}


@pytest.mark.parametrize("op,data", [
    ("report", big_report(5000)), ("report", big_report(1, 10 * 1024 * 1024 + 10)),
    ("chunk", {**CHUNKS, "chunks": CHUNKS["chunks"] * 20_001}),
    ("chunk", {**CHUNKS, "chunks": [{"page": 1, "text": "x" * 20_000}] * 1001}),
    ("chunk", {**CHUNKS, "pages": float("inf")}), ("chunk", {**CHUNKS, "pages": 10 ** 400}),
    ("chunk", {**CHUNKS, "pages": -1}), ("chunk", {**CHUNKS, "chunks": [{"page": float("nan"), "text": "x"}]}),
    ("ask", {"text": "x", "found": True, "warning": "", "cites": [{"doc": "a", "page": 1}] * 5000})])
def test_oversized_and_impossible_replies_fail_the_job(hub, op, data):
    hub.upload("a.pdf", PDF)
    if op == "ask":
        hub._supervisor.finish("chunk", CHUNKS)
        hub.ask("Flow?")
    if op == "report":
        extracted(hub)
    hub._supervisor.finish(op, data)
    assert "too large" in last(hub)["text"] and last(hub)["kind"] == "error"
    assert not any(j["op"] == op and j["state"] == "queued" for j in hub.vault.list("job"))
    assert hub.vault.list("report") == []


def test_unknown_columns_are_dropped_and_cells_are_cut(hub):
    hub.upload("a.pdf", PDF)
    extracted(hub, **{f"value_{i}": "y" * 50_000 for i in range(1500)})
    [row] = hub.vault.list("row")
    assert len(hub.vault.get(row["id"])) < 60_000 and len(last(hub)["text"]) < 20_000


def test_a_reply_is_checked_without_holding_the_lock(hub, monkeypatch):
    from secure_hub import workflows
    hub.upload("a.pdf", PDF)
    seen = []

    def slow(data):
        t = threading.Thread(target=lambda: seen.append(hub.overview()))
        t.start()
        t.join(5)
        raise ValueError
    monkeypatch.setitem(workflows.CHECKS, "extract", slow)
    extracted(hub)
    assert len(seen) == 1


@pytest.mark.parametrize("problem", [OSError(28, "full"), VaultError("full"), OverflowError(), RuntimeError()])
def test_a_job_whose_result_cannot_be_stored_is_never_left_waiting(hub, monkeypatch, problem, capsys):
    """Even when the failure cannot be written down either."""
    doc_id = hub.upload("a.pdf", PDF)
    hub.overview()
    real = hub.vault.put, hub.vault.update

    def full(*a, **k):
        raise problem
    monkeypatch.setattr(hub.vault, "put", full)
    monkeypatch.setattr(hub.vault, "update", full)
    extracted(hub)
    assert only_doc(hub)["failed"] == ["extraction"] and "extraction" not in only_doc(hub)["working"]
    monkeypatch.setattr(hub.vault, "put", real[0])
    monkeypatch.setattr(hub.vault, "update", real[1])
    hub.retry(doc_id)
    extracted(hub)
    assert only_doc(hub)["extraction"] == "OK"


# --- damaged objects ---

def damage(hub, obj_id, at=-1):
    path = hub.config.vault_dir / "objects" / obj_id
    raw = bytearray(path.read_bytes())
    raw[at] ^= 1
    path.write_bytes(raw)


@pytest.mark.parametrize("at", [10, -1])  # the header, then only the content
@pytest.mark.parametrize("kind", ["document", "chunks", "row", "report", "message", "job"])
def test_one_damaged_object_does_not_take_the_hub_down(hub, kind, at):
    doc_id = hub.upload("a.pdf", PDF)
    hub.upload("b.pdf", PDF + b"b")
    for name in ("a", "b"):
        hub._supervisor.finish("chunk", {**CHUNKS, "doc": name})
        extracted(hub)
    reported(hub)
    hub.ask("Flow?")
    damage(hub, hub.vault.list(kind)[0]["id"], at)
    hub.lock()
    hub.unlock(NAME, PASS)
    hub.overview()
    for _, job_id, _ in list(hub._supervisor.jobs):
        hub._supervisor.handler.payload("guidelines", job_id)
    hub.ask("And now?")
    hub.retry(hub.vault.list("document")[-1]["id"])
    assert hub.overview()["hub"]["damaged"] == 1
    hub.remove_damaged()
    assert hub.overview()["hub"]["damaged"] == 0
    here = {d["id"] for d in hub.vault.list("document")}
    assert all(i["document"] in here for i in hub.vault.list() if i.get("document"))
    if (kind, at) == ("document", 10):
        assert doc_id not in here


def test_a_lost_result_can_be_made_again(hub):
    doc_id = hub.upload("a.pdf", PDF)
    hub._supervisor.finish("chunk", CHUNKS)
    extracted(hub, status="FLAGGED")
    for kind in ("chunks", "row"):
        damage(hub, hub.vault.list(kind)[0]["id"], 10)
    hub.remove_damaged()
    assert only_doc(hub)["failed"] == ["extraction", "guidelines"]
    hub.retry(doc_id)
    hub._supervisor.finish("chunk", CHUNKS)
    extracted(hub)
    assert only_doc(hub)["indexed"] and only_doc(hub)["extraction"] == "OK"


# --- one hub, its scratch folder and its relays ---

def test_only_one_hub_per_home(hub):
    with pytest.raises(config.ConfigError):
        Hub(hub.config)
    assert hub.state() == "unlocked"


def test_what_a_hard_stop_left_is_gone_after_the_next_start(make):
    home = make().config.home
    for left in ("scratch/reports-0123", "scratch/reports", "trash/research-4567"):
        (home / left).mkdir()
        (home / left / "left.docx").write_text("SECRET", encoding="utf-8")
    make()
    assert list((home / "scratch").iterdir()) == list((home / "trash").iterdir()) == []


@pytest.mark.parametrize("place", ["scratch", "trash"])
def test_a_link_in_place_of_a_folder_of_the_hub_is_replaced(make, tmp_path, place):
    folder = make().config.home / place
    (tmp_path / "victim" / "reports").mkdir(parents=True)
    folder.rmdir()
    folder.symlink_to(tmp_path / "victim")
    make()
    assert not folder.is_symlink() and (tmp_path / "victim" / "reports").exists()


def test_a_scratch_folder_that_cannot_be_emptied_does_not_stop_the_hub(make, monkeypatch, capsys):
    from secure_hub import workflows
    real = workflows.clear_scratch

    def clear(home, name):
        if name == "reports":
            raise PermissionError
        real(home, name)
    monkeypatch.setattr(workflows, "clear_scratch", clear)
    hub = make()
    hub.create(NAME, PASS)
    assert hub.state() == "unlocked" and "Report drafter will not start" in capsys.readouterr().err


def test_subsystems_only_learn_the_relay_address(make):
    hub = make(PRIMARY_BASE_URL="http://127.0.0.1:1111/v1/", CHECKER_BASE_URL="http://127.0.0.1:1111/v1",
               CHECKER_MODEL="c", FALLBACK_BASE_URL="http://127.0.0.1:2222/v1", FALLBACK_MODEL="f")
    hub.create(NAME, PASS)
    relays = hub._relays
    # One for each of the three running subsystems, so that none can use up the connections of another
    assert sorted(r.asked for r in relays) == [("http://127.0.0.1:1111/v1", {"m", "c"})] * 3 + [
        ("http://127.0.0.1:2222/v1", {"f"})] * 3
    env = str([s.env for s in hub._supervisor.starts])
    assert "http://127.0.0.1:5/v1" in env and "1111" not in env and "2222" not in env
    hub.lock()
    assert all(r.stopped for r in relays)


def test_a_stopped_subsystem_stays_stopped_until_the_user_starts_it(make):
    hub = make()
    hub.create(NAME, PASS)
    hub.set_subsystem("reports", False)
    hub.lock()
    hub.unlock(NAME, PASS)
    assert hub._supervisor.stopped == {"reports"}
    hub.lock()
    hub = make()  # also after a restart of the hub
    hub.unlock(NAME, PASS)
    assert hub._supervisor.stopped == {"reports"}
    hub.set_subsystem("reports", True)
    hub.lock()
    hub.unlock(NAME, PASS)
    assert hub._supervisor.stopped == set()


# --- the stand-in model of the demo ---

@pytest.mark.parametrize("question,answer", [
    ("What is the bearing capacity?", "Allowable bearing capacity 150 kPa (si, p. 1)"),
    ("How deep is the groundwater?", "Depth to groundwater 2.4 m (si, p. 1)"),
    ("Was the slump measured?", "Slump measured on site was 75 mm. (cube, p. 2)"),
    ("Who won the football?", "Not found here")])
def test_the_demo_quotes_the_line_that_answers(question, answer):
    sys.path.insert(0, str(config.ROOT / "tools"))
    from demo_hub import quote_best
    user = ("Excerpts:\n[si | p. 1]\nSITE INVESTIGATION REPORT Illustrative sample. Summary of results Parameter Value "
            "Unit Allowable bearing capacity 150 kPa Depth to groundwater 2.4 m Number of boreholes 3 no.\n\n"
            "[cube | p. 2]\nConcrete Test Certificate. Slump measured on site was 75 mm. Mix grade C30.\n\n"
            f"Question: {question}")
    assert quote_best("reply with exactly: Not found here", user) == answer
