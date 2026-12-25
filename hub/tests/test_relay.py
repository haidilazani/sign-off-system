"""What a subsystem that has been taken over could try through the one port it can reach."""
import json
import socket
import sys
import threading
import time
import tracemalloc
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secure_hub import relay  # noqa: E402
from secure_hub.relay import ModelRelay, llm  # noqa: E402

CHAT = "/v1/chat/completions"
ANSWER = {"id": "x", "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant",
          "content": "hello", "tool_calls": ["x"]}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4},
          "extra": "x"}


class ModelServer:
    """Stands in for Ollama and keeps every request. `chat` may be a function that waits."""

    def __init__(self):
        outer = self
        self.show, self.chat, self.seen = (200, {"details": {}}, {}), (200, ANSWER, {}), []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.seen.append((self.path, body, dict(self.headers)))
                reply = outer.show if self.path == "/api/show" else outer.chat
                status, out, headers = reply() if callable(reply) else reply
                raw = out if isinstance(out, bytes) else json.dumps(out).encode()
                self.send_response(status)
                for k, v in {"Content-Length": str(len(raw)), **headers}.items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass

            def log_message(self, *a):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads, self.http.block_on_close = True, False
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def chats(self):
        return [body for path, body, _ in self.seen if path == CHAT]


@pytest.fixture
def server():
    s = ModelServer()
    yield s
    s.http.shutdown()
    s.http.server_close()


@pytest.fixture
def link(server):
    r = ModelRelay(server.url, {"small"})
    r.start()
    yield r
    r.stop()


def send(link, path=CHAT, body=None, method="POST", headers=None, raw=None):
    c = HTTPConnection("127.0.0.1", link.port, timeout=10)
    data = raw if raw is not None else json.dumps(body).encode()
    c.request(method, path, data, {"Content-Type": "application/json", **(headers or {})})
    r = c.getresponse()
    out = r.status, r.read(), dict(r.headers)
    c.close()
    return out


def chat(**extra):
    return {"model": "small", "messages": [{"role": "user", "content": "PRIVATE"}], **extra}


def test_kcommon_llm_works_through_it(monkeypatch, tmp_path, server, link):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for slot in ("PRIMARY", "FALLBACK"):
        monkeypatch.delenv(f"{slot}_MODEL", raising=False)
    monkeypatch.setenv("PRIMARY_BASE_URL", link.start())
    monkeypatch.setenv("PRIMARY_MODEL", "small")
    monkeypatch.setenv("PRIMARY_API_KEY", "local-key")
    monkeypatch.setattr(llm, "sleep", lambda s: None)
    r = llm.chat("sys", "ask \u94a2", label="t", json_mode=True, max_tokens=50)
    assert (r.text, r.prompt_tokens, r.completion_tokens) == ("hello", 3, 4)
    assert server.chats() == [{"model": "small", "stream": False, "temperature": 0, "max_tokens": 50,
                               "messages": [{"role": "system", "content": "sys"},
                                            {"role": "user", "content": "ask \u94a2"}],
                               "response_format": {"type": "json_object"}}]
    assert server.seen[-1][2]["Authorization"] == "Bearer local-key"
    server.show = 200, {"remote_host": "https://ollama.com"}, {}
    with pytest.raises(relay.SettingsError, match="cloud"):
        llm.chat("s", "u", label="t")
    server.show, server.chat = (404, b"", {}), (500, b"PRIVATE", {})
    with pytest.raises(llm.LLMError, match="HTTP 500"):
        llm.chat("s", "u", label="t")


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS", "CONNECT", "PATCH"])
@pytest.mark.parametrize("path", ["/api/push", "/api/pull", "/api/create", "/api/copy", "/api/delete", "/api/generate",
                                  "/api/blobs/sha256:00", "/v1/models", "/v1/embeddings", "/", CHAT + "/",
                                  CHAT + "?x=1", "/v1/../api/push", "/V1/chat/completions",
                                  "/api/show/../push", "/v1/chat%2fcompletions", "http://evil.invalid/api/show"])
def test_nothing_else_is_passed_on(server, link, method, path):
    status, out, _ = send(link, path, chat(), method)
    assert status in (403, 404, 501) and server.seen == [] and b"evil" not in out


def test_other_methods_on_the_allowed_paths(server, link):
    for method in ("GET", "PUT", "DELETE", "HEAD"):
        assert send(link, CHAT, chat(), method)[0] == 501
    assert server.seen == []


@pytest.mark.parametrize("model", ["other", "", None, ["small"], {"small": 1}, "small ", "SMALL", "small:cloud",
                                   "registry.evil.invalid/x/small"])
@pytest.mark.parametrize("path", [CHAT, "/api/show"])
def test_only_configured_models(server, link, model, path):
    assert send(link, path, chat(model=model))[0] == 403 and server.seen == []


def test_unknown_fields_do_not_reach_the_server(server, link):
    extra = {"stream": True, "tools": [{"x": 1}], "options": {"a": 1}, "keep_alive": -1, "n": 50, "insecure": True,
             "response_format": {"type": "json_schema", "json_schema": {}}, "temperature": 1e999, "max_tokens": -5}
    body = chat(**extra)
    body["messages"][0] |= {"images": ["x"], "name": "x"}
    raw = json.dumps(body).replace("Infinity", "1e999").encode()
    status, out, _ = send(link, raw=raw, headers={"X-Extra": "x", "Authorization": "Basic abc"})
    assert status == 200
    assert server.chats() == [{"model": "small", "messages": [{"role": "user", "content": "PRIVATE"}],
                               "stream": False, "temperature": 0, "max_tokens": 2000}]
    assert "X-Extra" not in server.seen[-1][2] and "Authorization" not in server.seen[-1][2]
    assert b"extra" not in out and b"tool_calls" not in out


def test_broken_characters_still_pass(server, link):
    assert send(link, raw=json.dumps(chat()).replace("PRIVATE", "a\\ud800b").encode())[0] == 200
    assert server.chats()[0]["messages"][0]["content"] == "a?b"


@pytest.mark.parametrize("messages", [None, [], "x", [1], [{"role": "user"}], [{"role": "tool", "content": "x"}],
                                      [{"role": ["user"], "content": "x"}],
                                      [{"role": "user", "content": "x"}] * (relay.MAX_MESSAGES + 1),
                                      [{"role": "user", "content": [{"type": "image_url", "image_url": {
                                          "url": "http://evil.invalid/PRIVATE"}}]}]])
def test_messages_are_text_only(server, link, messages):
    assert send(link, body=chat(messages=messages))[0] == 400 and server.chats() == []


@pytest.mark.parametrize("raw", [b"", b"[]", b"null", b"{", b"\xff", b'{"model": NaN}', b"[" * 100_000])
def test_bad_json(server, link, raw):
    assert send(link, raw=raw)[0] == 400 and server.seen == []


@pytest.mark.parametrize("info", [{"remote_host": "https://ollama.com"}, {"remote_model": "big"}])
def test_model_that_runs_elsewhere(server, link, info):
    server.show = 200, info, {}
    status, out, _ = send(link, "/api/show", {"model": "small"})
    assert status == 200 and json.loads(out)["remote_host"]
    assert send(link, body=chat())[0] == 403 and server.chats() == []


@pytest.mark.parametrize("show", [(500, b"", {}), (200, b"junk", {}), (302, b"", {"Location": "/v1/x"})])
def test_nothing_is_sent_when_the_check_is_unclear(server, link, show):
    server.show = show
    assert send(link, body=chat())[0] == 502 and "PRIVATE" not in str(server.seen)


def test_no_details_of_the_model_are_given(server, link):
    server.show = 200, {"modelfile": "PRIVATE", "license": "x"}, {}
    assert send(link, "/api/show", {"model": "small", "verbose": True})[1] == b"{}"


@pytest.mark.parametrize("bad", [
    {"Host": "evil.invalid"}, {"Host": "localhost"}, {"Origin": "http://evil.invalid"}, {"Origin": "null"},
    {"Content-Type": "text/plain"}, {"Content-Type": "application/x-www-form-urlencoded"}])
def test_web_pages_cannot_use_it(server, link, bad):
    assert send(link, body=chat(), headers=bad)[0] == 403 and server.seen == []


def raw_request(link, head, body=b""):
    with socket.create_connection(("127.0.0.1", link.port), 10) as s:
        s.sendall(head.replace("HOST", f"127.0.0.1:{link.port}").encode() + body)
        return s.recv(200)


@pytest.mark.parametrize("lengths,status", [
    ("", b"411"), ("Content-Length: -1\r\n", b"411"), ("Content-Length: 5\r\nContent-Length: 6\r\n", b"411"),
    ("Content-Length: 99999999999999\r\n", b"411"), ("Content-Length: 999999999\r\n", b"413"),
    ("Content-Length: 5\r\nTransfer-Encoding: chunked\r\n", b"411")])
def test_lengths_are_checked_before_reading(server, link, lengths, status):
    got = raw_request(link, f"POST {CHAT} HTTP/1.1\r\nHost: HOST\r\nContent-Type: application/json\r\n{lengths}\r\n")
    assert status in got.split(b"\r\n")[0] and server.seen == []


def test_redirects_proxies_and_error_text(monkeypatch, server):
    other = ModelServer()
    try:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
            monkeypatch.setenv(name, other.url.removesuffix("/v1"))
        monkeypatch.setenv("NO_PROXY", "")
        monkeypatch.setenv("no_proxy", "")
        r = ModelRelay(server.url, {"small"})
        r.start()
        assert send(r, body=chat())[0] == 200
        server.chat = 307, b"PRIVATE", {"Location": other.url + "/chat/completions"}
        status, out, headers = send(r, body=chat())
        assert status == 502 and b"PRIVATE" not in out and "Location" not in headers
        server.chat = 429, b"PRIVATE", {"Retry-After": "7"}
        status, out, headers = send(r, body=chat())
        assert (status, headers["Retry-After"]) == (429, "7") and b"PRIVATE" not in out
        r.stop()
        assert other.seen == []
    finally:
        other.http.shutdown()
        other.http.server_close()


@pytest.mark.parametrize("answer", [b"junk", {}, {"choices": []}, {"choices": [1]}, [], b"[" * 100_000])
def test_unusable_answers(server, link, answer):
    server.chat = 200, answer, {}
    assert send(link, body=chat())[0] == 502


def test_endless_answer_is_cut_off(monkeypatch, server, link):
    monkeypatch.setattr(relay, "MAX_ANSWER", 100_000)
    server.chat = 200, b"x" * 5_000_000, {}
    assert send(link, body=chat())[0] == 502


@pytest.mark.parametrize("url,model", [("https://api.openai.com/v1", "m"), ("http://localhost.evil.com/v1", "m"),
                                       ("http://127.0.0.1:1/v1", "big:cloud"), ("http://127.0.0.1:1/v1", "big-cloud")])
def test_refuses_a_remote_upstream(url, model):
    with pytest.raises(ValueError) as e:
        ModelRelay(url, {model})
    assert "evil" not in str(e.value)


def test_flood_of_connections_is_turned_away_and_passes(monkeypatch, server, link):
    idle = [socket.create_connection(("127.0.0.1", link.port), 5) for _ in range(relay.MAX_AT_ONCE + 20)]
    try:
        time.sleep(0.3)
        assert sum(t.name.count("process_request_thread") for t in threading.enumerate()) <= relay.MAX_AT_ONCE
    finally:
        [s.close() for s in idle]
    time.sleep(0.3)
    assert send(link, body=chat())[0] == 200


def test_stop_closes_the_port_at_once_even_with_a_slow_model(server, link):
    go, started = threading.Event(), threading.Event()

    def slow():
        started.set()
        go.wait(10)
        return 200, ANSWER, {}
    server.chat = slow

    def attempt():
        try:
            send(link, body=chat())
        except OSError:
            pass
    waiting = threading.Thread(target=attempt, daemon=True)
    waiting.start()
    assert started.wait(5)
    before = time.monotonic()
    link.stop()
    link.stop()
    assert time.monotonic() - before < 2
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", link.port), 1)
    go.set()


def test_only_this_computer_can_connect(link):
    assert link._server.server_address[0] == "127.0.0.1"


def test_nothing_is_printed(server, link, capfd):
    send(link, "/PRIVATE", chat(), "GET")
    raw_request(link, "PRIVATE nonsense\r\n\r\n")
    server.chat = 200, b"PRIVATE junk", {}
    send(link, body=chat())
    assert capfd.readouterr() == ("", "")


@pytest.mark.parametrize("part", [b"{}", b"[]", b"0", b'{"a":[0]}'])
def test_many_small_parts_do_not_fill_the_memory(server, link, part):
    """8 MB of "{},{},..." took over 200 MB in the hub before it was refused."""
    count = (relay.MAX_REQUEST - 100) // (len(part) + 1)
    raw = b'{"model": "small", "messages": [' + b",".join([part] * count) + b"]}"
    assert len(raw) <= relay.MAX_REQUEST
    tracemalloc.start()
    try:
        status = send(link, raw=raw)[0]
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert status == 400 and server.seen == [] and peak < 40_000_000
    server.chat = 200, raw, {}
    assert send(link, body=chat())[0] == 502


def test_long_ordinary_text_still_passes(server, link):
    text = "Bearing capacity 150 kPa, checked on site (see table 4), " * 40_000
    assert send(link, body=chat(messages=[{"role": "user", "content": text}]))[0] == 200
    assert server.chats()[0]["messages"][0]["content"] == text
