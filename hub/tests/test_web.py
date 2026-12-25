"""The page's API, mostly from the point of view of someone who should not be using it."""
import base64
import contextlib
import hashlib
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secure_hub import config, web  # noqa: E402
from secure_hub.vault import KdfParams, Vault  # noqa: E402
from secure_hub.web import HEADERS, create_app  # noqa: E402
from secure_hub.workflows import MAX_PDF, Hub  # noqa: E402
from tests.test_workflows import Bench, NoRelay  # noqa: E402

NAME = "Test Owner"
PASS = "correct horse battery"
OWNER = {"username": NAME, "password": PASS}
PDF = b"%PDF-1.7 made-up"
BASE = "http://127.0.0.1:8765"
READS = ["/api/overview", "/api/files/" + "0" * 32]
WRITES = [("POST", "/api/lock"), ("POST", "/api/documents"), ("DELETE", "/api/documents/" + "0" * 32),
          ("POST", "/api/documents/" + "0" * 32 + "/retry"), ("POST", "/api/ask"), ("POST", "/api/research"),
          ("DELETE", "/api/messages"), ("DELETE", "/api/damaged"), ("POST", "/api/subsystems/reports/stop"),
          ("POST", "/api/account/password")]


def build(tmp_path, port=8765, **kwargs):
    settings = config.load({"HUB_HOME": str(tmp_path / "home"), "PRIMARY_MODEL": "m", "HUB_PORT": str(port)})
    return Hub(settings, Vault(settings.vault_dir, KdfParams(1, 1, 64)), supervise=Bench, relay=NoRelay, **kwargs)


@pytest.fixture
def now():
    return [1_800_000_000.0]


@pytest.fixture
def hub(tmp_path, now):
    return build(tmp_path, clock=lambda: now[0])


@pytest.fixture
def client(hub):
    """The page opened from the printed address, before signing in."""
    app = create_app(hub)
    with TestClient(app, base_url=BASE, headers={"X-Launch-Key": app.state.launch_key}) as c:
        yield c


@pytest.fixture
def user(client):
    """Signed in, and sending what the real page sends."""
    token = client.post("/api/vault/create", json=OWNER).json()["token"]
    client.headers.update({"X-Session-Token": token, "Origin": BASE, "Sec-Fetch-Site": "same-origin"})
    return client


def upload(client, name="a.pdf", content=PDF):
    return client.post("/api/documents", content=content, headers={"X-File-Name": name})


def test_first_visit_create_lock_unlock(client):
    assert client.get("/api/state").json() == {"vault": "none", "min_password": 10}
    assert client.post("/api/vault/unlock", json=OWNER).status_code == 400
    assert client.post("/api/vault/create", json={**OWNER, "password": "short"}).status_code == 400
    made = client.post("/api/vault/create", json=OWNER)
    assert set(made.json()) == {"token"} and "set-cookie" not in made.headers
    session = {"X-Session-Token": made.json()["token"]}
    assert client.post("/api/vault/create", json=OWNER).status_code == 400
    assert client.get("/api/overview", headers=session).status_code == 200
    assert client.post("/api/lock", headers=session).json() == {}
    assert client.get("/api/state").json() == {"vault": "locked", "min_password": 10}
    assert client.get("/api/overview", headers=session).status_code == 401
    assert client.post("/api/vault/unlock", json={**OWNER, "password": "wrong wrong wrong"}).status_code == 401
    again = client.post("/api/vault/unlock", json=OWNER).json()
    assert again["failed_attempts"] == 1 and set(again) == {"token", "failed_attempts"}
    assert client.get("/api/overview", headers=session).status_code == 401  # the token of the time before
    assert client.get("/api/overview", headers={"X-Session-Token": again["token"]}).status_code == 200


def test_guessing_is_slowed_down(user):
    codes = [user.post("/api/vault/unlock", json={**OWNER, "password": f"wrong guess {i}"}) for i in range(5)]
    assert codes[0].status_code == 401 and codes[-1].status_code == 429 and codes[-1].json()["wait_s"] > 0


@pytest.mark.parametrize("key", [{}, {"X-Launch-Key": ""}, {"X-Launch-Key": "guess"}, {"X-Launch-Key": b"\xe9"}])
def test_without_the_launch_key_nobody_can_claim_or_lock_out_the_vault(client, hub, key):
    launch = client.headers.pop("X-Launch-Key")
    assert client.post("/api/vault/create", json=OWNER, headers=key).status_code == 403
    assert hub.state() == "none"
    hub.create(NAME, PASS)
    hub.lock()
    for _ in range(10):
        guess = client.post("/api/vault/unlock", json={**OWNER, "password": "a wrong guess"}, headers=key)
        assert guess.status_code == 403
    owner = client.post("/api/vault/unlock", json=OWNER, headers={"X-Launch-Key": launch})
    assert owner.status_code == 200 and owner.json()["failed_attempts"] == 0


def test_the_launch_key_alone_opens_nothing_and_is_never_sent_back(user):
    launch = user.headers["X-Launch-Key"]
    user.headers.pop("X-Session-Token")
    assert user.get("/api/overview").status_code == 401
    assert user.get("/api/overview", headers={"X-Session-Token": launch}).status_code == 401
    for path in ("/", "/api/state", "/static/app.js"):
        assert launch not in user.get(path).text


def test_a_document_over_http(user, hub):
    made = upload(user, "Pr%C3%BCfung%20%22x%22.pdf")
    assert made.status_code == 201
    doc_id = made.json()["id"]
    again = upload(user)
    assert again.status_code == 409 and again.json()["id"] == doc_id
    view = user.get("/api/overview").json()
    assert set(view) == {"hub", "model", "subsystems", "documents", "messages", "prospects"}
    assert view["documents"][0]["name"] == 'Prüfung "x".pdf' and view["model"] == {"configured": True, "name": "m"}
    got = user.get(f"/api/files/{doc_id}")
    assert got.content == PDF
    assert got.headers["content-disposition"] == ("attachment; filename=\"Pr_fung _x_.pdf\"; "
                                                  "filename*=UTF-8''Pr%C3%BCfung%20%22x%22.pdf")
    assert user.post(f"/api/documents/{doc_id}/retry").status_code == 200
    assert user.delete(f"/api/documents/{doc_id}").status_code == 200
    assert user.get(f"/api/files/{doc_id}").status_code == 404


def test_asking_and_the_subsystem_switches(user):
    assert user.post("/api/ask", json={"question": "Flow?"}).status_code == 202
    assert user.get("/api/overview").json()["messages"][0]["text"] == "Flow?"
    assert user.post("/api/ask", json={"question": "x" * 2001}).status_code == 400
    assert user.post("/api/research", json={"url": "https://example.com"}).status_code == 409
    assert user.post("/api/subsystems/reports/stop").status_code == 200
    assert user.post("/api/subsystems/reports/start").status_code == 200
    assert user.post("/api/subsystems/research/start").status_code == 409
    assert user.post("/api/subsystems/nothing/stop").status_code == 404
    assert user.post("/api/subsystems/reports/explode").status_code == 404
    assert user.delete("/api/messages").status_code == 200


def test_messages_never_leave_as_files(user, hub):
    upload(user)
    message = user.get("/api/overview").json()["messages"][0]["id"]
    assert user.get(f"/api/files/{message}").status_code == 404


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8765", "127.0.0.1", "127.0.0.1:80", "localhost",
                                  "127.0.0.1:8765.evil.example", "[::1]:8765", "0.0.0.0:8765", ""])
def test_other_hosts_are_refused_everywhere(user, host):
    for path in ("/", "/api/state", "/api/overview"):
        assert user.get(path, headers={"Host": host}).status_code == 403


def test_localhost_works_too(client):
    assert client.get("/api/state", headers={"Host": "localhost:8765"}).status_code == 200


@pytest.mark.parametrize("token", [{}, {"X-Session-Token": ""}, {"X-Session-Token": "guess"},
                                   {"X-Session-Token": b"\xe9"}, {"Cookie": "session=guess"}])
def test_nothing_works_without_the_session_token(client, hub, token):
    hub.create(NAME, PASS)
    for method, path in [*(("GET", r) for r in READS), *WRITES]:
        assert client.request(method, path, headers=token).status_code == 401
    assert hub.state() == "unlocked"


@pytest.mark.parametrize("method,path", WRITES + [("POST", "/api/vault/create"), ("POST", "/api/vault/unlock")])
@pytest.mark.parametrize("hostile", [
    {"Origin": "http://evil.example"}, {"Origin": "null"}, {"Origin": "http://127.0.0.1:3000"},
    {"Origin": "http://localhost:8765"}, {"Origin": "https://127.0.0.1:8765"},
    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "none"}])
def test_writes_from_other_pages_are_refused(user, hub, method, path, hostile):
    assert user.request(method, path, headers=hostile).status_code == 403
    assert hub.state() == "unlocked"


def test_removing_damaged_items(user, hub):
    upload(user)
    message = hub.vault.list("message")[0]["id"]
    (hub.config.vault_dir / "objects" / message).write_bytes(b"nonsense")
    user.post("/api/ask", json={"question": "x"})
    assert user.get("/api/overview").json()["hub"]["damaged"] == 1
    assert user.delete("/api/damaged").json() == {"removed": 1}
    assert user.get("/api/overview").json()["hub"]["damaged"] == 0


def test_a_second_browser_replaces_the_first(user, hub):
    second = TestClient(user.app, base_url=BASE, headers={"X-Launch-Key": user.headers["X-Launch-Key"]})
    assert second.post("/api/vault/unlock", json={**OWNER, "password": "not this one"}).status_code == 401
    assert user.get("/api/overview").status_code == 200
    second.headers["X-Session-Token"] = second.post("/api/vault/unlock", json=OWNER).json()["token"]
    assert user.get("/api/overview").status_code == 401 and second.get("/api/overview").status_code == 200


def test_polling_does_not_keep_the_vault_open(user, hub, now):
    now[0] += 16 * 60
    for _ in range(3):
        user.get("/api/overview"), user.get("/api/state")
    assert hub.lock_if_idle() and user.get("/api/overview").status_code == 401


def test_an_action_keeps_the_vault_open(user, hub, now):
    now[0] += 14 * 60
    user.post("/api/ask", json={"question": "x"})
    now[0] += 14 * 60
    assert not hub.lock_if_idle()


def test_size_limits(user):
    too_big = b"%PDF-" + b"0" * MAX_PDF
    assert upload(user, content=too_big).status_code == 413
    assert upload(user, content=iter([too_big[:MAX_PDF], b"0" * 6])).status_code == 413  # no Content-Length
    assert upload(user, content=too_big[:MAX_PDF]).status_code == 201
    assert user.post("/api/ask", content=b'{"question": "' + b"x" * 70_000 + b'"}').status_code == 413


@pytest.mark.parametrize("body", [b"", b"null", b"[]", b"{", b'{"question": 5}', b"\xff", b"[" * 60_000, b'"question"'])
def test_malformed_json(user, body):
    r = user.post("/api/ask", content=body)
    assert r.status_code == 400 and set(r.json()) == {"error"}


def test_an_unusable_name_or_password_is_a_plain_error(client):
    broken = b'{"username": "Test Owner", "password": "\\ud800 long enough text"}'
    assert client.post("/api/vault/create", content=broken).status_code == 400
    for name, password in ((NAME, "x" * 5000), ("", PASS), ("x" * 65, PASS), ("a\nb", PASS), (NAME, "x" * 9)):
        r = client.post("/api/vault/create", json={"username": name, "password": password})
        assert r.status_code == 400 and set(r.json()) == {"error"}
    for part in ({"username": NAME}, {"password": PASS}, {"username": NAME, "password": 5}):
        assert client.post("/api/vault/create", json=part).status_code == 400
    assert client.get("/api/state").json()["vault"] == "none"


def test_a_wrong_username_looks_exactly_like_a_wrong_password(client, hub):
    hub.create(NAME, PASS)
    hub.lock()
    replies = [client.post("/api/vault/unlock", json={"username": name, "password": password})
               for name, password in ((NAME, "wrong wrong wrong"), ("Someone Else", PASS))]
    assert [(r.status_code, r.json()) for r in replies] == [(401, {"error": "Wrong username or password"})] * 2
    again = client.post("/api/vault/unlock", json={**OWNER, "username": f" {NAME.upper()} "})
    assert again.status_code == 200 and again.json()["failed_attempts"] == 2


def test_there_is_only_one_account(user):
    r = user.post("/api/vault/create", json={"username": "Someone Else", "password": "another good one"})
    assert r.status_code == 400 and r.json() == {"error": "There is already a vault here"}
    assert user.get("/api/overview").json()["hub"]["account"] == NAME


def change(client, current, new="a brand new secret"):
    return client.post("/api/account/password", json={"current": current, "new": new})


def test_changing_the_password(user):
    doc_id = upload(user).json()["id"]
    wrong = change(user, "wrong wrong wrong")
    assert wrong.status_code == 400 and wrong.json() == {"error": "The current password is wrong"}
    short = change(user, PASS, "x" * 9)
    assert short.status_code == 400 and "at least 10" in short.json()["error"]
    done = change(user, PASS)
    assert done.status_code == 200 and done.json() == {}
    assert user.get(f"/api/files/{doc_id}").content == PDF  # the same session
    user.post("/api/lock")
    assert change(user, "a brand new secret").status_code == 401
    old = user.post("/api/vault/unlock", json=OWNER)
    new = user.post("/api/vault/unlock", json={**OWNER, "password": "a brand new secret"})
    assert (old.status_code, new.status_code) == (401, 200)


def test_guessing_the_current_password_is_slowed_down(user):
    replies = [change(user, f"wrong guess {i}") for i in range(4)]
    assert [r.status_code for r in replies] == [400, 400, 400, 429] and replies[-1].json()["wait_s"] > 0
    assert user.get("/api/overview").status_code == 200


def test_changing_the_password_keeps_the_vault_open(user, hub, now):
    now[0] += 14 * 60
    change(user, PASS)
    now[0] += 14 * 60
    assert not hub.lock_if_idle()


def test_headers_on_every_kind_of_reply(user, hub, capfd):
    hub.overview = lambda: (_ for _ in ()).throw(RuntimeError("SECRET document text"))
    replies = {200: user.get("/api/state"), 404: user.get("/nothing"), 405: user.put("/api/ask"),
               403: user.get("/", headers={"Host": "evil"}), 500: user.get("/api/overview")}
    for status, r in replies.items():
        assert r.status_code == status
        assert {k: r.headers[k] for k in HEADERS} == HEADERS
        if status != 200:
            assert set(r.json()) == {"error"}
    out, err = capfd.readouterr()
    assert "SECRET" not in out + err + replies[500].text and "RuntimeError" in err


def test_the_content_security_policy_is_exactly_this(client):
    empty = base64.b64encode(hashlib.sha256(b"").digest()).decode()  # an empty <style>, and no other inline CSS
    assert client.get("/").headers["content-security-policy"] == (
        f"default-src 'none'; script-src 'self'; style-src 'self' 'sha256-{empty}'; font-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


@pytest.mark.parametrize("path,media_type", [
    ("/", "text/html; charset=utf-8"), ("/static/app.js", "text/javascript; charset=utf-8"),
    ("/static/style.css", "text/css; charset=utf-8"), ("/static/inter.woff2", "font/woff2")])
def test_the_files_of_the_page(client, path, media_type):
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"] == media_type and r.content


@pytest.mark.parametrize("path", ["/static/../config.py", "/static/%2e%2e/config.py", "/static/", "/.env",
                                  "/api/files/..%2f..%2fkey.json", "/api/files/" + "G" * 32])
def test_no_other_file_is_served(user, path):
    assert user.get(path).status_code == 404


def test_stopping_the_server_locks_the_vault(hub):
    with TestClient(create_app(hub), base_url=BASE):
        hub.create(NAME, PASS)
        bench = hub._supervisor
    assert hub.state() == "locked" and bench.closed and not hub.vault.unlocked


def test_the_idle_watcher_locks_by_itself(hub, now, monkeypatch):
    monkeypatch.setattr(web, "IDLE_CHECK_S", 0.02)
    with TestClient(create_app(hub), base_url=BASE):
        hub.create(NAME, PASS)
        now[0] += 16 * 60
        end = time.monotonic() + 5
        while hub.state() != "locked":
            assert time.monotonic() < end
            time.sleep(0.02)


# --- through a real server and a raw socket, because a client library tidies hostile requests up ---

@pytest.fixture
def server(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    hub = build(tmp_path, port)
    srv = uvicorn.Server(uvicorn.Config(create_app(hub), host="127.0.0.1", port=port, access_log=False,
                                        server_header=False, proxy_headers=False, ws="none", log_level="warning"))
    thread = threading.Thread(target=srv.run)
    thread.start()
    while not srv.started:
        time.sleep(0.01)
    yield port
    srv.should_exit = True
    thread.join(10)


def raw(port, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(request)
        out = b""
        with contextlib.suppress(ConnectionError):
            while part := s.recv(65536):
                out += part
        return out


def test_the_printed_address_holds_the_key(tmp_path, monkeypatch, capsys):
    from secure_hub import __main__ as main
    seen = {}
    monkeypatch.setattr(main.uvicorn, "run", lambda app, **k: seen.update(k, app=app))
    monkeypatch.setattr(main.os, "umask", lambda mask: None)
    main.run(config.load({"HUB_HOME": str(tmp_path / "home")}))
    assert f"http://127.0.0.1:8765/#key={seen['app'].state.launch_key}" in capsys.readouterr().out
    assert seen["host"] == "127.0.0.1" and seen["access_log"] is False


def test_raw_hostile_requests(server):
    host = f"Host: 127.0.0.1:{server}\r\nConnection: close\r\n".encode()
    fine = raw(server, b"GET /api/state HTTP/1.1\r\n" + host + b"\r\n")
    assert fine.startswith(b"HTTP/1.1 200") and b"server:" not in fine.lower()
    assert b" 403 " in raw(server, b"GET /api/state HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
    assert b" 200 " not in raw(server, b"GET /api/state HTTP/1.1\r\nHost: evil.example\r\n" + host + b"\r\n")
    assert b" 403 " in raw(server, b"GET /api/state HTTP/1.0\r\n\r\n")
    assert b" 403 " in raw(server, b"GET /api/state HTTP/1.1\r\nHost: evil\r\nX-Forwarded-Host: 127.0.0.1:%d\r\n"
                                   b"Connection: close\r\n\r\n" % server)
    absolute = raw(server, b"GET http://evil.example/api/state HTTP/1.1\r\nHost: evil.example\r\n"
                           b"Connection: close\r\n\r\n")
    assert b" 403 " in absolute


def test_only_this_computer_can_connect(server):
    others = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}
    for address in others:
        with pytest.raises(OSError):
            socket.create_connection((address, server), timeout=1)
