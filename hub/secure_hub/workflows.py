"""The hub itself: what happens to a document, a question and a prospect, and when the vault opens and closes.

One lock guards all vault work. Locking bumps an epoch under that lock, so a job that finishes at the same
moment is either stored completely before the vault closes or ignored and run again after the next unlock.
"""
import base64
import hashlib
import ipaddress
import json
import math
import os
import re
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from . import sandbox
from .audit import AuditLog
from .config import SUBSYSTEMS, Config, ConfigError, claim
from .relay import ModelRelay
from .supervisor import Outcome, Supervisor, allowed, clear_scratch, launches
from .vault import Locked, NotFound, Tampered, Vault, VaultError

from kcommon.records import COLUMNS, KeyValue  # config made shared/ importable

MAX_PDF = 20 * 1024 * 1024
MAX_QUESTION = 2000
SHOWN_MESSAGES = 200
SHOWN_PROSPECTS = 50
TRIES = 3
RETRY_DELAYS_S = (5, 20)  # a local model server that is restarting is usually back by then
CHECK_S = 60  # how old the audit and sandbox results in the overview may be
MAX_EXTRA_OPEN_S = 5 * 60  # how long a running job can put off the automatic lock
LABELS = {s.name: s.label for s in SUBSYSTEMS}
RUNS = {"chunk": "guidelines", "ask": "guidelines", "extract": "extraction", "report": "reports",
        "research": "research"}
REPORT_TYPES = (".docx", ".md")
BAD_RESULT = "The subsystem sent a result that does not fit or is too large"
RESEARCH_OFF = ("Prospect research is off, because it needs the internet. To allow it, set "
                "RESEARCH_ALLOW_INTERNET=1 in hub/.env and restart the hub.")


# Limits on what a subsystem may send back. Real results stay far below them.
MAX_MESSAGE = 20_000
MAX_CELL = 2000
MAX_CHUNKS, MAX_CHUNK, MAX_CHUNK_TEXT = 20_000, 20_000, 20_000_000
MAX_CITES = MAX_SKIPPED = 200
MAX_REPORTS, MAX_REPORT = 2, 10 * 1024 * 1024
MAX_PAGES = 100_000
SIGNALS = ("hiring", "project", "software", "team_size")
PROSPECT_COLUMNS = ("company", "url", "status", "subject", "opening",
                    *(c for s in SIGNALS for c in (s, f"{s}_url")),
                    "fact_used", "fact_url", "fit_score", "fit_reason", "note", "approved_by", "researched_at")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class HubError(Exception):
    """A request the hub refuses. The message is safe to show."""

    def __init__(self, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


def _text(value, limit: int = MAX_MESSAGE) -> str:
    """Text from a subsystem or a browser, without characters that cannot be stored or shown."""
    if not isinstance(value, str):
        raise TypeError("expected text")
    return CONTROL.sub("", value[:limit].encode("utf-8", "replace").decode("utf-8")).strip()


def _value(cell: str) -> dict:
    """One extracted value for the page. A cell that cannot be split is shown whole rather than left out."""
    try:
        return KeyValue.unpack(cell).model_dump()
    except ValueError:
        return {"name": cell, "value": "", "unit": ""}


def _file_name(value: str, default: str) -> str:
    """The last part of a path, without invisible characters that could disguise the file type."""
    name = _text(value, 1000).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C")).strip(" .")
    stem, dot, suffix = name.rpartition(".")
    return f"{stem[:150]}{dot}{suffix[:10]}" if stem else (name[:150] or default)


def _public_url(raw: str) -> str:
    """Only the shape is checked here. The subsystem checks where the name really leads."""
    url = _text(raw, 2001)
    url = url if "://" in url else f"https://{url}"
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname or "", parts.port
    except ValueError:
        host = ""
    try:
        public = ipaddress.ip_address(host).is_global
    except ValueError:
        public = "." in host.strip(".") and not host.endswith((".local", ".localhost", ".internal"))
    if not public or parts.scheme not in ("http", "https") or "@" in parts.netloc or len(url) > 2000 \
            or any(c.isspace() for c in url):
        raise HubError("Enter the address of a public website, for example https://example.com")
    return url


# --- replies: checked and bounded without holding any lock. Whatever is wrong with one raises some exception ---

def _whole(value) -> int:
    if type(value) is not int or not 0 <= value <= MAX_PAGES:
        raise ValueError("not a page number")
    return value


def _several(value, most: int) -> list:
    if not isinstance(value, list) or len(value) > most:
        raise ValueError("not a list, or too long")
    return value


def _one_of(value, *known: str) -> str:
    if value not in known:
        raise ValueError("unknown status")
    return value


def _check_chunk(data: dict) -> dict:
    chunks = _several(data["chunks"], MAX_CHUNKS)
    if any(len(c["text"]) > MAX_CHUNK for c in chunks) or sum(len(c["text"]) for c in chunks) > MAX_CHUNK_TEXT:
        raise ValueError("too much text")
    chunks = [{"page": _whole(c["page"]), "text": _text(c["text"])} for c in chunks]
    return {"doc": _text(data["doc"], 200) or "document", "pages": _whole(data["pages"]),
            "empty_pages": _whole(data["empty_pages"]), "count": len(chunks), "chunks": json.dumps(chunks).encode()}


def _check_ask(data: dict) -> dict:
    return {"text": _text(data["text"]), "found": data["found"] is True, "warning": _text(data["warning"]),
            "cited": {_text(c["doc"], 300) for c in _several(data["cites"], MAX_CITES)}}


def _check_extract(data: dict) -> dict:
    row = {c: _text(data["row"][c], MAX_CELL) for c in COLUMNS}
    _one_of(row["status"], "OK", "FLAGGED", "ERROR")
    return row


def _check_report(data: dict) -> dict:
    files = []
    for f in _several(data["files"], MAX_REPORTS):
        name, content = _file_name(f["name"], "report.docx"), f["content_b64"]
        if not name.lower().endswith(REPORT_TYPES) or len(content) > MAX_REPORT * 4 // 3 + 4:
            raise ValueError("unexpected file")
        files.append((name, base64.b64decode(content, validate=True)))
    return {"status": _one_of(data["status"], "Final", "Needs review", "FAILED"),
            "note": _text(data["note"], MAX_CELL), "files": files}


def _check_research(data: dict) -> dict:
    row = {c: _text(data["row"][c], MAX_CELL) for c in PROSPECT_COLUMNS}
    return {"row": row, "skipped": [{"url": _text(s["url"], MAX_CELL), "reason": _text(s["reason"], 500)}
                                    for s in _several(data["skipped"], MAX_SKIPPED)]}


CHECKS: dict[str, Callable[[dict], dict]] = {
    "chunk": _check_chunk, "ask": _check_ask, "extract": _check_extract, "report": _check_report,
    "research": _check_research}


class _Callbacks:
    """Ties a set of subsystems to the unlock they were started for. Late answers from an older one are ignored."""

    def __init__(self, hub: "Hub", epoch: int):
        self.hub, self.epoch = hub, epoch
        self._ops: dict[str, str] = {}  # job id -> op, so a reply can be checked before asking the vault

    def payload(self, name: str, job_id: str) -> Optional[tuple[str, dict]]:
        with self.hub._lock:
            request = self.hub._payload(job_id) if self.epoch == self.hub.epoch else None
        if request:
            self._ops[job_id] = request[0]
        return request

    def finished(self, name: str, job_id: str, outcome: Outcome) -> None:
        op, result = self._ops.pop(job_id, None), None
        if outcome.ok:
            try:
                result = CHECKS[op](outcome.data)
            except Exception:  # whatever a subsystem makes up, it only costs that job
                outcome = Outcome(False, error=BAD_RESULT)
        with self.hub._lock:
            if self.epoch == self.hub.epoch:
                self.hub._finished(job_id, outcome, result)

    def crashed(self, name: str, reason: str) -> None:
        with self.hub._lock:
            if self.epoch == self.hub.epoch:
                self.hub._note("subsystem.crashed", subsystem=name, reason=reason)


class Hub:
    def __init__(self, config: Config, vault: Optional[Vault] = None, *, clock: Callable[[], float] = time.time,
                 supervise: Callable[..., Supervisor] = Supervisor, relay: Callable[..., Any] = ModelRelay,
                 retry_delays=RETRY_DELAYS_S):
        self._claim = claim(config.home)
        try:
            self._empty_scratch(config.home)
        except OSError as e:
            self.close()
            raise ConfigError(f"The scratch folder in HUB_HOME cannot be used ({type(e).__name__})") from None
        self.config, self.clock = config, clock
        self.vault = vault or Vault(config.vault_dir)
        self.epoch = 0  # changes with every unlock and lock, so sessions and late answers can be told apart
        self._supervise, self._relay, self._retry_delays = supervise, relay, retry_delays
        self._relays: list = []
        self._lock = threading.RLock()       # vault work; never held while waiting for a subsystem
        self._switching = threading.Lock()   # one create, unlock or lock at a time
        self._supervisor: Optional[Supervisor] = None  # set exactly while the hub is open
        self._audit: Optional[AuditLog] = None
        self._audit_ok, self._audit_due = False, 0.0
        self._sandbox_ok, self._sandbox_due = False, 0.0
        self._unreadable: set[str] = set()  # objects whose data turned out to be damaged when it was needed
        self._lost: set[str] = set()        # jobs that failed while the vault could not even record that
        self._cache: Optional[dict] = None
        self._sent: dict[str, dict[str, str]] = {}  # question job -> {document label: id} it was asked about
        self._last_action = clock()

    @staticmethod
    def _empty_scratch(home: Path) -> None:
        """After a hard stop there may be a report left, in plain form. One that resists stops nobody else."""
        for folder in (home / "scratch", home / "trash"):
            if folder.is_symlink():
                folder.unlink()
            folder.mkdir(mode=0o700, exist_ok=True)
        for sub in SUBSYSTEMS:
            try:
                clear_scratch(home, sub.name)
            except OSError:
                print(f"Warning: a scratch folder of {sub.name} in {home} could not be emptied and may hold "
                      f"plaintext. {sub.label} will not start.", file=sys.stderr)

    # --- opening and closing ---

    def state(self) -> str:
        return "unlocked" if self._supervisor else "locked" if self.vault.exists else "none"

    def create(self, username: str, password: str) -> None:
        with self._switching:
            self.vault.create(username, password)
            self._open("vault.created")

    def unlock(self, username: str, password: str) -> int:
        """Checks the password even when already open: that is how a second browser signs in."""
        with self._switching:
            failed = self.vault.unlock(username, password)
            if self._supervisor is None:
                self._open("vault.unlocked", failed_attempts=failed)
            else:
                with self._lock:
                    self._note("session.replaced", failed_attempts=failed)
            self.touch()
            return failed

    def change_password(self, current: str, new: str) -> None:
        with self._switching:  # so the vault cannot be closed halfway
            self.vault.change_password(current, new)
            with self._lock:
                self._note("account.password_changed")

    def _open(self, event: str, **fields) -> None:
        try:
            with self._lock:
                self._audit = AuditLog(self.config.vault_dir / "audit.log", self.vault.derive_key("audit"))
                self._audit_due = 0.0
                self._check_audit()
                self._note(event, **fields)
                self.epoch += 1
                starts = launches(self.config, {s.name: self._start_relays() for s in allowed(self.config)})
                self._supervisor = self._supervise(starts, _Callbacks(self, self.epoch), self._stopped())
                self._resume_jobs()
                self.touch()
                self._supervisor.start()
        except BaseException:
            self._close()
            raise

    def _start_relays(self) -> tuple[dict[str, str], set[int]]:
        """For one subsystem: it gets these addresses and ports, never those of the model server itself.

        Relays are not shared, because a relay answers a limited number of requests at once.
        """
        env, ports, addresses = {}, set(), {}
        for base_url in {m.base_url for m in self.config.models.values()}:
            relay = self._relay(base_url, {m.name for m in self.config.models.values() if m.base_url == base_url})
            addresses[base_url] = relay.start()
            self._relays.append(relay)
            ports.add(relay.port)
        for slot, m in self.config.models.items():
            env |= {f"{slot}_BASE_URL": addresses[m.base_url], f"{slot}_MODEL": m.name,
                    f"{slot}_API_KEY": m.api_key}
        return env, ports

    def close(self) -> None:
        """Let another hub use this HUB_HOME."""
        if self._claim is not None:
            os.close(self._claim)
            self._claim = None

    def lock(self, reason: str = "user") -> None:
        with self._switching:
            if self._supervisor:
                with self._lock:
                    self._note("vault.locked", reason=reason)
            self._close()

    def _close(self) -> None:
        with self._lock:  # waits for a result that is being stored; every later one sees the new epoch
            self.epoch += 1
            supervisor, self._supervisor = self._supervisor, None
            relays, self._relays = self._relays, []
            self._audit, self._cache = None, None
            self._sent.clear(), self._unreadable.clear(), self._lost.clear()
        try:
            if supervisor:
                supervisor.close()
        finally:
            self.vault.lock()
            for relay in relays:
                try:
                    relay.stop()
                except Exception as e:  # the vault is locked by now, and nothing is left that could use it
                    print(f"A model relay did not stop ({type(e).__name__})", file=sys.stderr)

    def touch(self) -> None:
        """A person did something. Polling must not call this."""
        self._last_action = self.clock()

    def lock_if_idle(self) -> bool:
        """Uses the wall clock, which keeps counting while a laptop sleeps. A clock set back also counts as idle."""
        supervisor = self._supervisor
        over = abs(self.clock() - self._last_action) - self.config.idle_lock_minutes * 60
        if supervisor is None or over < 0 or (over < MAX_EXTRA_OPEN_S and supervisor.busy()):
            return False
        self.lock("idle")
        return True

    @contextmanager
    def _opened(self, *, changes: bool = True):
        with self._lock:
            if self._supervisor is None:
                raise Locked("The vault is locked")
            try:
                yield self._supervisor
            finally:
                if changes:
                    self._cache = None

    # --- audit ---

    def _note(self, event: str, **fields) -> None:
        """Ids, subsystem names and counts only. A log that cannot be written shows up as not ok."""
        try:
            self._audit.record(event, **fields)
        except Exception:
            self._audit_ok, self._audit_due = False, math.inf  # stays that way until the next unlock

    def _check_audit(self) -> None:
        """Reads the whole log, so not on every poll."""
        if time.monotonic() < self._audit_due:
            return
        try:
            self._audit_ok = self._audit.verify()[0]
        except Exception:
            self._audit_ok = False
        self._audit_due = time.monotonic() + CHECK_S

    # --- what the browser asks for ---

    def _sandboxed(self) -> bool:
        """Called without the lock: a probe that fails can take seconds and is not remembered by itself."""
        if time.monotonic() >= self._sandbox_due:
            self._sandbox_due = time.monotonic() + CHECK_S
            self._sandbox_ok = sandbox.available()
        return self._sandbox_ok

    def overview(self) -> dict:
        sandboxed = self._sandboxed()
        damaged = self.vault.damaged()  # may read the whole vault, so not while others wait for the lock
        with self._opened(changes=False) as supervisor:
            if self._cache is None:
                self._cache = {"documents": self._documents(), "messages": self._messages(),
                               "prospects": self._prospects()}
            self._check_audit()
            return {"hub": {"account": self.vault.owner, "sandbox": sandboxed,
                            "research_internet": self.config.research_internet, "audit_ok": self._audit_ok,
                            "idle_lock_minutes": self.config.idle_lock_minutes,
                            "damaged": len(self._unreadable.union(damaged))},
                    "model": {"configured": bool(self.config.model_name), "name": self.config.model_name},
                    "subsystems": supervisor.status(), **self._cache}

    def _documents(self) -> list[dict]:
        chunks = {c["document"]: c["count"] for c in self.vault.list("chunks")}
        rows = {r["document"]: r for r in self.vault.list("row")}
        files, working, failed = {}, {}, {}
        for f in self.vault.list("report"):
            files.setdefault(f["document"], []).append({"id": f["id"], "name": f["name"]})
        for job in self.vault.list("job"):
            if job["document"]:
                (working if self._waiting(job) else failed).setdefault(job["document"], set()).add(
                    RUNS[job["op"]])
        out = []
        for d in self.vault.list("document"):
            row, busy = rows.get(d["id"], {}), working.get(d["id"], set())
            wrong = set(failed.get(d["id"], ()))
            # These two finished, but with a result that is worth another try
            wrong |= {"extraction"} if row.get("status") == "ERROR" else set()
            wrong |= {"reports"} if row.get("report_status") == "FAILED" else set()
            # No result and no job: the stored result was damaged. Trying again brings it back
            wrong |= set() if row else {"extraction"}
            wrong |= set() if d["id"] in chunks else {"guidelines"}
            out.append({"id": d["id"], "name": d["name"], "size": d["size"], "uploaded": d["created"],
                        "indexed": bool(chunks.get(d["id"])), "extraction": row.get("status"),
                        "report": row.get("report_status"), "working": sorted(busy),
                        "failed": sorted(wrong - busy), "files": files.get(d["id"], []),
                        "result": self._result(row)})
        return out

    def _result(self, row: dict) -> Optional[dict]:
        """What was read from a document, or None when there is no row or it is damaged."""
        data = self._read(row["id"]) if row else None
        if data is None:
            return None
        cells = json.loads(data)
        return {**{c: cells[c] for c in ("project_name", "report_date", "doc_type", "confidence", "flags")},
                "values": [_value(v) for c, v in cells.items() if c.startswith("value_") and v],
                "report_note": row["report_note"]}

    def _prospects(self) -> list[dict]:
        """Newest first."""
        out = []
        for p in reversed(self.vault.list("prospect")[-SHOWN_PROSPECTS:]):
            data = self._read(p["id"])
            if data is not None:
                out.append({"id": p["id"], "url": p["url"], "created": p["created"], **json.loads(data)})
        return out

    def _messages(self) -> list[dict]:
        out = []
        for m in self.vault.list("message")[-SHOWN_MESSAGES:]:
            text = self._read(m["id"])
            out.append({"id": m["id"], "topic": m["topic"], "role": m["role"], "source": m["source"],
                        "kind": "error" if text is None else m["tone"], "created": m["created"], "files": m["files"],
                        "text": "This message is damaged and cannot be shown." if text is None else text.decode()})
        return out

    def remove_damaged(self) -> int:
        """Delete what cannot be read any more, and what belonged to a document that is lost with it."""
        with self._opened():
            damaged = self._unreadable.union(self.vault.damaged())
            for obj_id in damaged:
                info = self._find(obj_id)
                if info and info["kind"] == "document":  # only its content is damaged
                    self.delete_document(obj_id)
                self.vault.delete(obj_id)
            self._unreadable.clear()
            here, messages = self._here(), {m["id"] for m in self.vault.list("message")}
            for info in self.vault.list():
                about = [*info.get("documents", ()), *filter(None, [info.get("document")])]
                lost_question = info["kind"] == "job" and info["message"] and info["message"] not in messages
                if lost_question or not set(about) <= here:
                    self.vault.delete(info["id"])
            self._note("damaged.removed", count=len(damaged))
            return len(damaged)

    def upload(self, name: str, pdf: bytes) -> str:
        if not pdf.startswith(b"%PDF-"):
            raise HubError("This is not a PDF file")
        if len(pdf) > MAX_PDF:
            raise HubError("The file is larger than 20 MB", 413)
        name, sha = _file_name(name, "document.pdf"), hashlib.sha256(pdf).hexdigest()
        with self._opened():
            for d in self.vault.list("document"):
                if d["sha256"] == sha:
                    raise HubError("This document is already here", 409, id=d["id"])
            doc_id = self.vault.put("document", pdf, {"name": name, "size": len(pdf), "sha256": sha})
            self._note("document.added", document=doc_id, size=len(pdf))
            self._post("document", f"Uploaded {name}", role="user", documents=[doc_id])
            self._enqueue("chunk", document=doc_id)
            self._enqueue("extract", document=doc_id)
            return doc_id

    def delete_document(self, doc_id: str) -> None:
        with self._opened() as supervisor:
            self._info(doc_id, "document")
            for job in self.vault.list("job"):
                if job["document"] == doc_id:
                    supervisor.cancel(RUNS[job["op"]], job["id"])
                    self.vault.delete(job["id"])
            for kind in ("report", "row", "chunks"):
                self._delete_all(kind, doc_id)
            for m in self.vault.list("message"):
                if doc_id in m["documents"]:
                    self.vault.delete(m["id"])
            self.vault.delete(doc_id)  # last, so an interrupted deletion can be repeated
            self._note("document.deleted", document=doc_id)

    def retry(self, doc_id: str) -> None:
        with self._opened() as supervisor:
            self._info(doc_id, "document")
            pending = set()
            for job in self.vault.list("job"):
                if job["document"] != doc_id:
                    continue
                pending.add(job["op"])
                if not self._waiting(job):
                    self._lost.discard(job["id"])
                    self.vault.update(job["id"], meta={"state": "queued", "attempts": 0})
                    supervisor.submit(RUNS[job["op"]], job["id"])
            row = self._row_of(doc_id)
            if (row is None or row["status"] == "ERROR") and "extract" not in pending:
                self._enqueue("extract", document=doc_id)
            elif row and row["report_status"] == "FAILED" and not pending & {"extract", "report"}:
                self._enqueue("report", document=doc_id)
            if "chunk" not in pending and not any(c["document"] == doc_id for c in self.vault.list("chunks")):
                self._enqueue("chunk", document=doc_id)

    def ask(self, question: str) -> None:
        if len(question) > MAX_QUESTION:
            raise HubError(f"A question can have at most {MAX_QUESTION} characters")
        question = _text(question, MAX_QUESTION)
        if not question:
            raise HubError("Type a question first")
        with self._opened():
            message = self._post("question", question, role="user")
            if self._searchable():
                self._enqueue("ask", message=message)
            elif any(j["op"] == "chunk" and self._waiting(j) for j in self.vault.list("job")):
                self._post("question", "Your document is still being read. Ask again when it is ready.")
            else:
                self._post("question", "There is no document to search yet. Upload a PDF first.")

    def research(self, url: str) -> None:
        url = _public_url(url)
        with self._opened() as supervisor:
            if not supervisor.runs("research"):
                raise HubError(RESEARCH_OFF, 409)
            message = self._post("research", f"Research {url}", role="user", url=url)
            self._enqueue("research", message=message)

    def clear_messages(self) -> None:
        """Also drops waiting questions and stored research: both came from the chat."""
        with self._opened() as supervisor:
            for job in self.vault.list("job"):
                if job["message"]:
                    supervisor.cancel(RUNS[job["op"]], job["id"])
                    self.vault.delete(job["id"])
            for kind in ("message", "prospect"):
                for info in self.vault.list(kind):
                    self.vault.delete(info["id"])
            self._note("messages.cleared")

    def file(self, file_id: str) -> tuple[str, bytes]:
        with self._opened(changes=False):
            info = self._info(file_id, "document", "report")
            self._note("file.downloaded", file=file_id)
            return info["name"], self.vault.get(file_id)

    def set_subsystem(self, name: str, running: bool) -> None:
        if name not in LABELS:
            raise HubError("There is no such subsystem", 404)
        with self._opened(changes=False) as supervisor:
            if not supervisor.runs(name):
                raise HubError(RESEARCH_OFF, 409)
            supervisor.resume(name) if running else supervisor.halt(name)
            self._remember_stopped(self._stopped() - {name} if running else self._stopped() | {name})
            self._note("subsystem.started" if running else "subsystem.stopped", subsystem=name)

    # --- vault helpers, all called with the lock held ---

    def _find(self, obj_id: str) -> Optional[dict]:
        """Its info, or None when it was deleted or is damaged beyond that."""
        try:
            return self.vault.info(obj_id)
        except (NotFound, Tampered):
            return None

    def _info(self, obj_id: str, *kinds: str) -> dict:
        info = self._find(obj_id)
        if info is None or info["kind"] not in kinds:
            raise HubError("It is not here any more", 404)
        return info

    def _read(self, obj_id: str) -> Optional[bytes]:
        """Its data, or None when that is damaged, which is then counted in the overview."""
        try:
            return self.vault.get(obj_id)
        except Tampered:
            self._unreadable.add(obj_id)
            return None

    def _here(self) -> set[str]:
        return {d["id"] for d in self.vault.list("document")}

    def _searchable(self) -> list[dict]:
        here = self._here()
        return [c for c in self.vault.list("chunks") if c["count"] and c["document"] in here]

    def _stopped(self) -> set[str]:
        """Subsystems the user stopped, which stay stopped until the user starts them."""
        return {name for s in self.vault.list("setting") for name in s["stopped"]}

    def _remember_stopped(self, names: set[str]) -> None:
        old = self.vault.list("setting")
        self.vault.put("setting", b"", {"stopped": sorted(names)})
        for s in old:
            self.vault.delete(s["id"])

    def _row_of(self, doc_id: str) -> Optional[dict]:
        return next((r for r in self.vault.list("row") if r["document"] == doc_id), None)

    def _delete_all(self, kind: str, doc_id: str) -> None:
        for info in self.vault.list(kind):
            if info["document"] == doc_id:
                self.vault.delete(info["id"])

    def _post(self, topic: str, text: str, *, role: str = "hub", source: Optional[str] = None,
              tone: str = "info", documents=(), files=(), url: str = "") -> str:
        """`topic` is question, research or document: the part of the page the message belongs to.
        `documents` are those the text says something about: deleting one takes the message along."""
        return self.vault.put("message", text.encode("utf-8"), {
            "topic": topic, "role": role, "source": source, "tone": tone, "documents": list(documents), "files": list(files),
            "url": url})

    # --- jobs ---

    def _enqueue(self, op: str, *, document: Optional[str] = None, message: Optional[str] = None) -> None:
        job_id = self.vault.put("job", b"", {"op": op, "document": document, "message": message, "attempts": 0,
                                             "state": "queued"})
        self._supervisor.submit(RUNS[op], job_id)

    def _resume_jobs(self) -> None:
        for job in self.vault.list("job"):
            if not self._waiting(job):
                continue
            if self._supervisor.runs(RUNS[job["op"]]):
                self._supervisor.submit(RUNS[job["op"]], job["id"])
            else:  # research was switched off in the meantime
                self.vault.delete(job["id"])
                self._post("research", RESEARCH_OFF, tone="warning")

    def _waiting(self, job: dict) -> bool:
        return job["state"] == "queued" and job["id"] not in self._lost

    def _payload(self, job_id: str) -> Optional[tuple[str, dict]]:
        job = self._find(job_id)
        if job is None:
            return None  # deleted together with its document or the chat
        try:
            return job["op"], getattr(self, f"_payload_{job['op']}")(job)
        except VaultError as e:
            self._give_up(job, str(e))
        except Exception as e:
            self._give_up(job, f"Its data could not be read ({type(e).__name__})")
        return None

    def _content(self, obj_id: str) -> bytes:
        data = self._read(obj_id)
        if data is None:
            raise Tampered("A stored item was altered or damaged")
        return data

    def _payload_chunk(self, job: dict) -> dict:
        return {"name": self.vault.info(job["document"])["name"],
                "pdf_b64": base64.b64encode(self._content(job["document"])).decode("ascii")}

    _payload_extract = _payload_chunk

    def _payload_report(self, job: dict) -> dict:
        row = self._row_of(job["document"])
        if row is None:
            raise NotFound("The extracted row is missing")
        return {"row": json.loads(self._content(row["id"]))}

    def _payload_ask(self, job: dict) -> dict:
        found = [(c, self._read(c["id"])) for c in self._searchable()]
        found = [(c, data) for c, data in found if data is not None]  # the others show up as damaged
        if not found:
            raise NotFound("There is no readable document to search")
        self._sent[job["id"]] = {c["doc"]: c["document"] for c, _ in found}
        return {"question": self._content(job["message"]).decode("utf-8"),
                "documents": [{"doc": c["doc"], "chunks": json.loads(data)} for c, data in found]}

    def _payload_research(self, job: dict) -> dict:
        return {"url": self.vault.info(job["message"])["url"], "name": ""}

    def _finished(self, job_id: str, outcome: Outcome, result: Optional[dict]) -> None:
        job = self._find(job_id)
        if job is None:
            self._sent.pop(job_id, None)
            return
        self._cache = None
        try:
            if not outcome.ok:
                self._failed(job, outcome)
            elif getattr(self, f"_done_{job['op']}")(job, result):
                self.vault.delete(job_id)
                self._note("job.done", op=job["op"], job=job_id)
        except Exception as e:  # a full disk, for example. The job must not stay behind as if it were waiting
            self._give_up(job, f"The result could not be stored ({type(e).__name__})")

    def _failed(self, job: dict, outcome: Outcome) -> None:
        attempts = job["attempts"] + 1
        if outcome.retry and attempts < TRIES:
            self.vault.update(job["id"], meta={"attempts": attempts})
            self._supervisor.submit(RUNS[job["op"]], job["id"], self._retry_delays[attempts - 1])
        else:
            self._give_up(job, _text(outcome.error, 500))

    def _give_up(self, job: dict, error: str) -> None:
        self._cache = None
        self._sent.pop(job["id"], None)
        self._note("job.failed", op=job["op"], job=job["id"])
        self._lost.add(job["id"])
        try:
            self._record_failure(job, error, RUNS[job["op"]])
        except Exception as e:  # nothing can be written, so it counts as failed until the next unlock
            print(f"A failed job could not be recorded ({type(e).__name__})", file=sys.stderr)
        else:
            self._lost.discard(job["id"])

    def _record_failure(self, job: dict, error: str, source: str) -> None:
        if job["document"]:
            self.vault.update(job["id"], meta={"state": "failed"})
            name = (self._find(job["document"]) or {"name": "a document"})["name"]
            self._post("document", f"{LABELS[source]} failed for {name}. {error}", source=source,
                       role="subsystem", tone="error", documents=[job["document"]])
        else:  # a question or an address: asking again is the retry
            self.vault.delete(job["id"])
            topic, what = ("question", "The question could not be answered.") if job["op"] == "ask" else (
                "research", "The research failed.")
            self._post(topic, f"{what} {error}", source=source, role="subsystem", tone="error")

    # Each _done_ method gets a checked result. They return False when the job has to run again.

    def _done_chunk(self, job: dict, result: dict) -> bool:
        doc_id, pages, empty, label = job["document"], result["pages"], result["empty_pages"], result["doc"]
        # Two different files may share a name, and a citation has to point at one of them
        taken = {c["doc"].casefold() for c in self.vault.list("chunks") if c["document"] != doc_id}
        doc, n = label, 2
        while doc.casefold() in taken:
            doc, n = f"{label}-{n}", n + 1
        self._delete_all("chunks", doc_id)
        self.vault.put("chunks", result["chunks"], {"document": doc_id, "doc": doc, "count": result["count"]})
        name = self.vault.info(doc_id)["name"]
        if not result["count"]:
            text = f"{name} has no text that can be read. It may be a scan, so questions cannot use it."
        else:
            text = f"{name} is ready for questions ({pages} page{'s' if pages != 1 else ''})."
            if doc != label:
                text += f" Another document has the same name, so answers cite this one as {doc}."
            if empty:
                text += f" Pages without readable text: {empty}. Answers cannot use those."
        self._post("document", text, role="subsystem", source="guidelines", documents=[doc_id],
                   tone="warning" if empty or not result["count"] else "info")
        return True

    def _done_extract(self, job: dict, row: dict) -> bool:
        doc_id, status = job["document"], row["status"]
        lines = [f"Extraction of {self.vault.info(doc_id)['name']}: {status}"]
        if status == "ERROR":
            lines.append(row["flags"])
        else:
            lines.append(" | ".join(row[c] or "?" for c in ("project_name", "doc_type", "report_date")))
            lines += [v for k, v in row.items() if k.startswith("value_") and v]
            lines += ["Nothing flagged. The report is next."] if status == "OK" else [
                f"Please check: {row['flags']}", "No report is drafted from a flagged document."]
        self._delete_all("report", doc_id)
        self._delete_all("row", doc_id)
        self.vault.put("row", json.dumps(row).encode(), {"document": doc_id, "status": status,
                                                         "report_status": None, "report_note": ""})
        self._post("document", "\n".join(lines), role="subsystem", source="extraction", documents=[doc_id],
                   tone={"OK": "info", "FLAGGED": "warning", "ERROR": "error"}[status])
        if status == "OK" and not any(j["op"] == "report" and j["document"] == doc_id
                                      for j in self.vault.list("job")):
            self._enqueue("report", document=doc_id)
        return True

    def _done_report(self, job: dict, result: dict) -> bool:
        doc_id, status = job["document"], result["status"]
        row = self._row_of(doc_id)
        if row is None:
            raise NotFound("The extracted row is missing")
        self._delete_all("report", doc_id)
        saved = [{"id": self.vault.put("report", content, {"document": doc_id, "name": name}), "name": name}
                 for name, content in result["files"]]
        self.vault.update(row["id"], meta={"report_status": status, "report_note": result["note"]})
        text = f"Report for {self.vault.info(doc_id)['name']}: {status}\n{result['note']}"
        self._post("document", text.strip(), role="subsystem", source="reports", documents=[doc_id],
                   files=saved, tone={"Final": "info", "Needs review": "warning", "FAILED": "error"}[status])
        return True

    def _done_ask(self, job: dict, result: dict) -> bool:
        sent = self._sent.pop(job["id"], {})
        if not set(sent.values()) <= self._here():  # the answer may quote a document deleted while it was written
            self._supervisor.submit("guidelines", job["id"])
            return False
        # Without clean citations the text could come from any of them
        about = {sent[d] for d in result["cited"] if d in sent}
        about = sorted(about if about and not result["warning"] else sent.values()) if result["found"] else []
        self._post("question", result["text"], role="subsystem", source="guidelines", documents=about,
                   tone="warning" if result["warning"] else "answer")
        return True

    def _done_research(self, job: dict, result: dict) -> bool:
        row, url = result["row"], self.vault.info(job["message"])["url"]
        lines = [f"{row['company'] or url}: {row['status']}"]
        if row["fit_score"]:
            lines.append(f"Fit: {row['fit_score']}. {row['fit_reason']}")
        if row["subject"] or row["opening"]:
            lines += ["", f"Draft subject: {row['subject']}", f"Draft opening: {row['opening']}"]
        for k in SIGNALS:
            if row[k] and row[k] != "Not stated":
                lines += ["", f"{k.replace('_', ' ').capitalize()}: {row[k]}", row[f"{k}_url"]]
        if row["note"]:
            lines += ["", row["note"]]
        if result["skipped"]:
            lines.append(f"Pages skipped: {len(result['skipped'])}")
        lines += ["", "Nothing was sent to anyone."]
        self.vault.put("prospect", json.dumps(result).encode(), {"url": url})
        self._post("research", "\n".join(lines), role="subsystem", source="research",
                   tone="info" if row["status"] == "Needs approval" else "warning")
        return True
