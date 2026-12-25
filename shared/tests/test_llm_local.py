"""The model wrapper must not send text anywhere but a model that runs on this computer."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kcommon import llm  # noqa: E402
from kcommon.settings import SettingsError  # noqa: E402

ANSWER = {"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [
    {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "local answer"}}]}


class Server:
    """A stand-in model server. `show` and `chat` are (status, body, headers); it keeps what it was sent."""

    def __init__(self):
        outer = self
        self.show, self.chat, self.seen = (404, b"", {}), (200, ANSWER, {}), []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                outer.seen.append((self.path, body))
                status, reply, headers = outer.show if self.path == "/api/show" else outer.chat
                if status is None:
                    return self.close_connection
                raw = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
                self.send_response(status)
                for k, v in {"Content-Type": "application/json", "Content-Length": str(len(raw)), **headers}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)
            do_GET = do_POST

            def log_message(self, *a):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    @property
    def paths(self):
        return [p for p, _ in self.seen]


@pytest.fixture
def servers():
    made = [Server(), Server()]
    yield made
    [s.http.shutdown() for s in made]
    [s.http.server_close() for s in made]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch, servers):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for slot in ("PRIMARY", "FALLBACK", "CHECKER"):
        for part in ("BASE_URL", "MODEL", "API_KEY"):
            monkeypatch.delenv(f"{slot}_{part}", raising=False)
    monkeypatch.setenv("PRIMARY_BASE_URL", servers[0].url)
    monkeypatch.setenv("PRIMARY_MODEL", "small-model")
    monkeypatch.setattr(llm, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "_clients", {})


def ask():
    return llm.chat("system", "PRIVATE TEXT", label="t")


@pytest.mark.parametrize("url", [
    "http://localhost:11434/v1", "http://LOCALHOST:11434/v1", "http://127.0.0.1:11434/v1", "http://127.0.0.2/v1",
    "http://[::1]:11434/v1", "https://localhost/v1"])
def test_local_addresses(url):
    assert llm.local_problem(url, "llama3.1:8b") == ""


@pytest.mark.parametrize("url", [
    "https://api.openai.com/v1", "http://localhost.evil.com/v1", "http://127.0.0.1.evil.com/v1",
    "http://evil.com/localhost", "http://evil.com#localhost", "http://evil.com?x=127.0.0.1",
    "http://localhost@evil.com/v1", "http://user:pw@127.0.0.1/v1", "http://@127.0.0.1/v1",
    "http://127.0.0.1:80\\@evil.com/v1", "http://evil.com\\.localhost/v1", "http://evil.com\t/v1",
    "http://local\nhost/v1", "http://localhost /v1", "http://0.0.0.0:11434/v1", "http://192.168.1.5:11434/v1",
    "http://[::ffff:8.8.8.8]/v1", "http://[::]/v1", "http://2130706433/v1", "http://0x7f.1/v1",
    "http://localhost./v1", "http://\u24dbocalhost/v1", "http://localhost:99999/v1", "http://[::1/v1",
    "ftp://localhost/v1", "file:///etc/passwd", "localhost:11434/v1", "//localhost/v1", "", "http:///v1"])
def test_refused_addresses(url):
    problem = llm.local_problem(url, "m")
    assert problem and "evil" not in problem and "pw" not in problem


@pytest.mark.parametrize("model,ok", [
    ("gpt-oss:20b", True), ("cloudy-model:7b", True), ("cloud:7b", True), ("gpt-oss:20b-cloud", False),
    ("qwen3:cloud", False), ("QWEN3:Cloud ", False)])
def test_cloud_model_names(model, ok):
    assert (llm.local_problem("http://localhost/v1", model) == "") is ok


def test_answer_from_a_local_model(servers):
    assert ask().text == "local answer"
    assert servers[0].paths == ["/api/show", "/v1/chat/completions"]


def test_one_bad_slot_stops_everything_before_any_request(monkeypatch, servers):
    monkeypatch.setenv("FALLBACK_BASE_URL", "https://key-in-url.example.com/v1")
    monkeypatch.setenv("FALLBACK_MODEL", "m")
    with pytest.raises(SettingsError, match="FALLBACK") as e:
        ask()
    assert servers[0].seen == [] and "key-in-url" not in str(e.value)


@pytest.mark.parametrize("info", [{"remote_host": "https://ollama.com:443"}, {"remote_model": "big"}])
def test_model_that_ollama_runs_elsewhere(monkeypatch, servers, info):
    servers[0].show = 200, {"details": {}, **info}, {}
    monkeypatch.setenv("FALLBACK_BASE_URL", servers[1].url)
    monkeypatch.setenv("FALLBACK_MODEL", "m")
    with pytest.raises(SettingsError, match="PRIMARY_MODEL"):
        ask()
    assert "PRIVATE TEXT" not in str(servers[0].seen) and servers[1].seen == []


def test_model_that_becomes_remote_later(servers):
    servers[0].show = 200, {"details": {}, "remote_host": ""}, {}
    assert ask().text == "local answer"
    servers[0].show = 200, {"remote_host": "https://ollama.com"}, {}
    with pytest.raises(SettingsError):
        ask()
    assert servers[0].paths.count("/v1/chat/completions") == 1


@pytest.mark.parametrize("show", [(500, b"", {}), (200, b"not json", {}), (200, [], {}), (200, b"null", {}),
                                  (302, b"", {"Location": "/v1/x"}), (None, b"", {})])
def test_nothing_is_sent_when_the_check_gives_no_clear_answer(servers, show):
    servers[0].show = show
    with pytest.raises(llm.LLMError, match="could not check"):
        ask()
    assert "PRIVATE TEXT" not in str(servers[0].seen)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirects_are_not_followed(servers, status):
    servers[0].chat = status, b"", {"Location": servers[1].url + "/chat/completions"}
    with pytest.raises(llm.LLMError):
        ask()
    assert servers[1].seen == []


def test_proxies_in_the_environment_are_ignored(monkeypatch, servers):
    proxy = servers[1].url.removesuffix("/v1")
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, proxy)
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    assert ask().text == "local answer"
    assert servers[1].seen == []


def test_last_look_refuses_a_remote_request():
    """Even if the address check were fooled, the client itself will not contact another host."""
    with pytest.raises(SettingsError):
        llm._http_client().post("http://192.0.2.1/v1", json={})


def test_no_server_is_an_ordinary_failure(servers):
    servers[0].http.shutdown()
    servers[0].http.server_close()
    with pytest.raises(llm.LLMError, match="could not reach"):
        ask()


def test_rejected_json_does_not_leak_into_the_error(monkeypatch):
    class Shape(BaseModel):
        model_config = {"extra": "forbid"}
        n: int
    monkeypatch.setattr(llm, "transport", lambda *a: llm.Reply('{"n": "PRIVATE", "SECRET-KEY": 1}', "p", "m"))
    with pytest.raises(llm.BadReplyError) as e:
        llm.chat_json("s", "u", Shape, label="t")
    assert "PRIVATE" not in str(e.value) and "SECRET" not in str(e.value)
