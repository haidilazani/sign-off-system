"""The only model address a subsystem gets.

A model server can also download, upload and delete models, with a registry the caller names. A subsystem
that has been taken over could use that to send documents away, so it never reaches the server itself. This
relay passes on two harmless requests, for the configured models only, and builds both the request and the
answer anew from the few fields it knows.
"""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

_SHARED = str(Path(__file__).resolve().parents[2] / "shared")
if _SHARED not in sys.path:
    sys.path.append(_SHARED)
from kcommon import llm  # noqa: E402  the subsystems' own checks, so both sides refuse the same things
from kcommon.settings import SettingsError  # noqa: E402

MAX_REQUEST = 8 * 1024 * 1024
MAX_ANSWER = 8 * 1024 * 1024
MAX_MESSAGES = 64
MAX_PARTS = 100_000  # commas and brackets: parsing "{},{},..." takes 30 times its size in memory
MAX_AT_ONCE = 4  # a subsystem has its own relay and runs one job at a time; the rest is for calls it gave up on
READ_TIMEOUT_S = 30
ROLES = {"system", "user", "assistant"}


class _Refused(Exception):
    def __init__(self, status: int, message: str, retry_after: str = ""):
        super().__init__(message)
        self.status, self.message, self.retry_after = status, message, retry_after


def _no_constant(name: str):
    raise ValueError(name)


def _parse(raw: bytes):
    """ValueError when it would take far more memory than its size. Counted before anything is built."""
    if sum(raw.count(c) for c in b",[{") > MAX_PARTS:
        raise ValueError("too many parts")
    return json.loads(raw, parse_constant=_no_constant)


def _whole(value, default: int, limit: int) -> int:
    return min(value, limit) if type(value) is int and value > 0 else default


def _chat_request(body: dict, model: str) -> dict:
    """Text only: a picture address, a tool or an unknown option could make the server fetch something."""
    messages = body.get("messages")
    if not isinstance(messages, list) or not 0 < len(messages) <= MAX_MESSAGES:
        raise _Refused(400, "The messages are not valid")
    kept = []
    for m in messages:
        if not (isinstance(m, dict) and isinstance(m.get("role"), str) and m["role"] in ROLES
                and isinstance(m.get("content"), str)):
            raise _Refused(400, "The messages are not valid")
        kept.append({"role": m["role"], "content": m["content"].encode("utf-8", "replace").decode()})
    temperature = body.get("temperature")
    out = {"model": model, "messages": kept, "stream": False,
           "temperature": temperature if type(temperature) in (int, float) and 0 <= temperature <= 2 else 0,
           "max_tokens": _whole(body.get("max_tokens"), 2000, 1_000_000)}
    if body.get("response_format") == {"type": "json_object"}:
        out["response_format"] = {"type": "json_object"}
    return out


def _chat_answer(raw: bytes, model: str) -> dict:
    try:
        answer = _parse(raw)
        choice = answer["choices"][0]
        text, reason, usage = choice["message"]["content"], choice.get("finish_reason"), answer.get("usage")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        raise _Refused(502, "The model server gave an unusable answer") from None
    usage = usage if isinstance(usage, dict) else {}
    counts = {k: _whole(usage.get(k), 0, 10**9) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    return {"id": "relay", "object": "chat.completion", "created": 0, "model": model, "usage": counts,
            "choices": [{"index": 0, "finish_reason": reason if reason in ("stop", "length") else "stop",
                         "message": {"role": "assistant", "content": text if isinstance(text, str) else ""}}]}


class _Handler(BaseHTTPRequestHandler):
    timeout = READ_TIMEOUT_S
    server_version, sys_version = "relay", ""

    def do_POST(self) -> None:
        try:
            self._reply(200, self.server.relay.answer(self.path, self._body(), self.headers.get("Authorization", "")))
        except _Refused as e:
            self._reply(e.status, {"error": {"message": e.message}}, e.retry_after)
        except OSError:
            self.close_connection = True  # the caller went away
        except Exception:  # its text could quote the request
            self._reply(500, {"error": {"message": "The relay failed"}})

    def _body(self) -> dict:
        # A web page can send requests here too, but not without one of these giving it away
        if (self.headers.get_all("Host") != [f"127.0.0.1:{self.server.server_port}"] or "Origin" in self.headers
                or self.headers.get_content_type() != "application/json"):
            raise _Refused(403, "Not allowed")
        length = self.headers.get_all("Content-Length") or []
        if "Transfer-Encoding" in self.headers or len(length) != 1 or not re.fullmatch(r"[0-9]{1,10}", length[0]):
            raise _Refused(411, "The request needs one length")
        if int(length[0]) > MAX_REQUEST:
            raise _Refused(413, "The request is too large")
        raw = self.rfile.read(int(length[0]))
        try:
            body = _parse(raw)
        except (ValueError, RecursionError):
            body = None
        if len(raw) != int(length[0]) or not isinstance(body, dict):
            raise _Refused(400, "The request is not valid")
        return body

    def _reply(self, status: int, body: dict, retry_after: str = "") -> None:
        raw = json.dumps(body).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            if retry_after:
                self.send_header("Retry-After", retry_after)
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            self.close_connection = True

    def send_error(self, code, message=None, explain=None) -> None:
        """The usual error page repeats part of the request."""
        self.close_connection = True
        self._reply(code, {"error": {"message": "Not allowed"}})

    def log_message(self, *args) -> None:
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False  # stop() must not wait for a slow model

    def __init__(self, relay):
        self.relay, self._slots = relay, threading.BoundedSemaphore(MAX_AT_ONCE)
        super().__init__(("127.0.0.1", 0), _Handler)

    def process_request(self, request, client_address) -> None:
        """Turned away before it costs a thread: thousands of open connections would starve the hub of files."""
        if not self._slots.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address) -> None:
        pass  # the usual one prints a traceback


class ModelRelay:
    def __init__(self, upstream_base_url: str, models: set[str]):
        for model in ("", *models):
            problem = llm.local_problem(upstream_base_url, model)
            if problem:
                raise ValueError(f"Model setting refused: {problem}")
        self._upstream, self._models = upstream_base_url.rstrip("/"), frozenset(models)
        self.port = 0
        self._server = self._http = None

    def start(self) -> str:
        """Returns the base URL to hand to subsystems."""
        if self._server is None:
            self._http = llm._http_client()  # no proxies, no redirects, loopback only
            self._server = _Server(self)
            self.port = self._server.server_port
            threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()
        return f"http://127.0.0.1:{self.port}/v1"

    def stop(self) -> None:
        """Also cuts off requests that are still being answered."""
        server, self._server = self._server, None
        if server:
            server.shutdown()
            server.server_close()
            self._http.close()

    def answer(self, path: str, body: dict, authorization: str) -> dict:
        if path not in ("/v1/chat/completions", "/api/show"):
            raise _Refused(404, "Not allowed")
        model = body.get("model")
        if not isinstance(model, str) or model not in self._models:
            raise _Refused(403, "This model is not configured")
        remote = self._runs_elsewhere(model)
        if path == "/api/show":
            return {"remote_host": "refused"} if remote else {}  # the one thing kcommon.llm asks about
        if remote:
            raise _Refused(403, "This model runs in the cloud")
        return _chat_answer(self._ask(_chat_request(body, model), authorization), model)

    def _runs_elsewhere(self, model: str) -> bool:
        try:
            llm._refuse_cloud_model(self._http, llm.Provider("RELAY", self._upstream, "none", model))
        except SettingsError:
            return True
        except llm._NotChecked:
            raise _Refused(502, "Could not check that the model is local") from None
        return False

    def _ask(self, request: dict, authorization: str) -> bytes:
        # Some local servers want a key. It goes nowhere but to that server.
        key = {"Authorization": authorization} if re.fullmatch(r"Bearer [!-~]{1,500}", authorization) else {}
        try:
            with self._http.stream("POST", f"{self._upstream}/chat/completions", json=request,
                                   headers={"Accept-Encoding": "identity", **key}) as r:
                if r.status_code != 200:
                    wait = r.headers.get("Retry-After", "")
                    raise _Refused(r.status_code if 400 <= r.status_code < 600 else 502,
                                   "The model server refused the request",
                                   wait if re.fullmatch(r"[0-9]{1,6}", wait) else "")
                raw = bytearray()
                for chunk in r.iter_raw(65536):
                    raw += chunk
                    if len(raw) > MAX_ANSWER:
                        raise _Refused(502, "The answer is too large")
                return bytes(raw)
        except (httpx.HTTPError, RuntimeError):  # RuntimeError: stopped meanwhile
            raise _Refused(502, "The model server did not answer") from None
