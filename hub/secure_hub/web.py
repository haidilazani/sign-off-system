"""The local web page and its API. It trusts the browser as little as it trusts the subsystems.

Any website the person visits can make their browser send requests to 127.0.0.1. So every request is checked
for the right Host (stops DNS rebinding) and carries a token that only our page knows. There are no cookies:
browsers send those to every port of 127.0.0.1, so any other local server would receive them.
"""
import asyncio
import hmac
import json
import re
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote, unquote

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.routing import Route

from .vault import MIN_PASSWORD, Locked, NotFound, TooManyAttempts, VaultError, WrongPassword
from .workflows import MAX_PDF, Hub, HubError

STATIC = Path(__file__).resolve().parent / "static"
PAGES = {"/": ("index.html", "text/html"), "/static/app.js": ("app.js", "text/javascript"),
         "/static/style.css": ("style.css", "text/css"), "/static/inter.woff2": ("inter.woff2", "font/woff2")}
MAX_JSON = 64 * 1024
IDLE_CHECK_S = 5
OBJECT_ID = re.compile(r"[0-9a-f]{32}")
CRASHED = "Something went wrong inside the hub"
SIGN_IN = ("/api/vault/create", "/api/vault/unlock")  # these need the launch key, everything else a token
# The hash of an empty string. The page's animation library adds an empty <style> element and fills it from
# script, which this lets through. A <style> with any text in it, and every style attribute, is still refused.
EMPTY_STYLE = "'sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU='"
HEADERS = {
    "Content-Security-Policy": f"default-src 'none'; script-src 'self'; style-src 'self' {EMPTY_STYLE}; "
                               "font-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                               "form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "X-Frame-Options": "DENY", "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin"}


def _reply(data: Any, status: int = 200) -> Response:
    return Response(json.dumps(data), status, media_type="application/json")


def _error(message: str, status: int, **extra) -> Response:
    return _reply({"error": message, **extra}, status)


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8", "replace"), b.encode("utf-8", "replace"))


class Sessions:
    """At most one. It belongs to one unlock, so locking ends it wherever the lock came from."""

    def __init__(self, hub: Hub):
        self.hub = hub
        self._current: Optional[tuple[str, int]] = None  # token, epoch

    def open(self) -> str:
        token = secrets.token_urlsafe(32)
        self._current = token, self.hub.epoch
        return token

    def valid(self, token: str) -> bool:
        current = self._current
        return bool(current) and current[1] == self.hub.epoch and _same(token, current[0])


class Guard:
    """Outermost layer: refuses foreign requests, adds the headers to every reply and hides internal errors."""

    def __init__(self, app: Starlette, hub: Hub, sessions: Sessions):
        self.app, self.sessions, self.state = app, sessions, app.state
        self.hosts = {f"127.0.0.1:{hub.config.port}", f"localhost:{hub.config.port}"}

    def _problem(self, scope) -> Optional[Response]:
        headers, path, method = Headers(scope=scope), scope["path"], scope["method"]
        host = headers.get("host", "").lower()
        if host not in self.hosts:
            return _error("This address is not allowed", 403)
        reading = method in ("GET", "HEAD")
        origin, site = headers.get("origin"), headers.get("sec-fetch-site")
        if not reading and (origin is not None and origin.lower() != f"http://{host}"
                            or site not in (None, "same-origin")):
            return _error("Requests from other pages are not allowed", 403)
        if path in SIGN_IN:
            # Checked before any password, so nobody else can use up the attempts or claim an empty vault
            if not _same(headers.get("x-launch-key", ""), self.state.launch_key):
                return _error("Open the address that the hub printed when it started", 403)
        elif (path.startswith("/api/") and path != "/api/state") or not reading:
            if not self.sessions.valid(headers.get("x-session-token", "")):
                return _error("Unlock the vault first", 401)
        return None

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def send_with_headers(message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message).update(HEADERS)
            await send(message)

        try:
            await (self._problem(scope) or self.app)(scope, receive, send_with_headers)
        except ClientDisconnect:
            pass
        except Exception as e:  # its text may hold document content, so only the type is printed
            print(f"Internal error ({type(e).__name__}) in {scope['method']} request", file=sys.stderr)
            if not started:
                await _error(CRASHED, 500)(scope, receive, send_with_headers)


async def _body(request: Request, limit: int) -> bytes:
    """Counts while reading: Content-Length can be missing or untrue."""
    too_large = HubError(f"This is too large. The limit is {limit // 1024 // 1024 or 1} MB.", 413)
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared[:20]) > limit:
        raise too_large
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise too_large
        data += chunk
    return bytes(data)


async def _fields(request: Request, *names: str) -> list[str]:
    try:
        body = json.loads(await _body(request, MAX_JSON))
        values = [body[name] for name in names]
    except (ValueError, KeyError, TypeError, RecursionError):
        values = [None]
    if not all(isinstance(v, str) for v in values):
        raise HubError(f"The request needs text for: {', '.join(names)}")
    return values


def _object_id(request: Request) -> str:
    value = request.path_params["id"]
    if not OBJECT_ID.fullmatch(value):
        raise HubError("It is not here any more", 404)
    return value


def create_app(hub: Hub) -> Callable:
    sessions = Sessions(hub)

    def on_problem(request: Request, e: Exception) -> Response:
        if isinstance(e, HubError):
            return _error(str(e), e.status, **e.extra)
        if isinstance(e, HTTPException):
            return _error({404: "Not found", 405: "Not allowed"}.get(e.status_code, "Refused"), e.status_code)
        if isinstance(e, TooManyAttempts):
            return _error(str(e), 429, wait_s=e.wait_s)
        status = 401 if isinstance(e, (WrongPassword, Locked)) else 404 if isinstance(e, NotFound) else 500
        return _error(str(e), status)

    def on_crash(request: Request, e: Exception) -> Response:
        return _error(CRASHED, 500)  # Starlette raises it again afterwards, and Guard ends it there

    def action(work: Callable) -> Callable:
        """An endpoint that stands for something the person did, which is what keeps the vault open."""
        async def endpoint(request: Request) -> Response:
            hub.touch()
            return await work(request)
        return endpoint

    async def page(request: Request) -> Response:
        name, media_type = PAGES[request.url.path]
        try:
            return Response(await run_in_threadpool((STATIC / name).read_bytes), media_type=media_type)
        except FileNotFoundError:
            return _error("The page is missing from this installation", 404)

    async def state(request: Request) -> Response:
        return _reply({"vault": hub.state(), "min_password": MIN_PASSWORD})

    async def create(request: Request) -> Response:
        username, password = await _fields(request, "username", "password")
        try:
            await run_in_threadpool(hub.create, username, password)
        except VaultError as e:
            raise HubError(str(e)) from None
        return _reply({"token": sessions.open()})

    async def unlock(request: Request) -> Response:
        username, password = await _fields(request, "username", "password")
        if hub.state() == "none":
            raise HubError("There is no vault yet")
        failed = await run_in_threadpool(hub.unlock, username, password)
        return _reply({"token": sessions.open(), "failed_attempts": failed})

    async def change_password(request: Request) -> Response:
        current, new = await _fields(request, "current", "new")
        try:
            await run_in_threadpool(hub.change_password, current, new)
        except (Locked, TooManyAttempts):
            raise
        except WrongPassword:  # not 401, which tells the page that its session is over
            raise HubError("The current password is wrong") from None
        except VaultError as e:
            raise HubError(str(e)) from None
        return _reply({})

    async def lock(request: Request) -> Response:
        await run_in_threadpool(hub.lock)
        return _reply({})

    async def overview(request: Request) -> Response:
        return _reply(await run_in_threadpool(hub.overview))

    async def upload(request: Request) -> Response:
        pdf = await _body(request, MAX_PDF)
        name = unquote(request.headers.get("x-file-name", ""), errors="replace")
        return _reply({"id": await run_in_threadpool(hub.upload, name, pdf)}, 201)

    async def delete_document(request: Request) -> Response:
        await run_in_threadpool(hub.delete_document, _object_id(request))
        return _reply({})

    async def retry(request: Request) -> Response:
        await run_in_threadpool(hub.retry, _object_id(request))
        return _reply({})

    async def ask(request: Request) -> Response:
        await run_in_threadpool(hub.ask, *await _fields(request, "question"))
        return _reply({}, 202)

    async def research(request: Request) -> Response:
        await run_in_threadpool(hub.research, *await _fields(request, "url"))
        return _reply({}, 202)

    async def clear_messages(request: Request) -> Response:
        await run_in_threadpool(hub.clear_messages)
        return _reply({})

    async def remove_damaged(request: Request) -> Response:
        return _reply({"removed": await run_in_threadpool(hub.remove_damaged)})

    async def subsystem(request: Request) -> Response:
        name, wish = request.path_params["name"], request.path_params["wish"]
        if wish not in ("start", "stop"):
            raise HTTPException(404)
        await run_in_threadpool(hub.set_subsystem, name, wish == "start")
        return _reply({})

    async def file(request: Request) -> Response:
        name, content = await run_in_threadpool(hub.file, _object_id(request))
        plain = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
        return Response(content, media_type="application/octet-stream", headers={
            "Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"})

    async def lock_when_idle() -> None:
        while True:
            await asyncio.sleep(IDLE_CHECK_S)
            try:
                await run_in_threadpool(hub.lock_if_idle)
            except Exception as e:  # keep checking: a vault that stays open is worse
                print(f"Auto-lock problem ({type(e).__name__}), trying again", file=sys.stderr)

    @asynccontextmanager
    async def lifespan(app):
        watcher = asyncio.create_task(lock_when_idle())
        try:
            yield
        finally:
            watcher.cancel()
            await run_in_threadpool(hub.lock, "shutdown")
            hub.close()

    app = Starlette(lifespan=lifespan, exception_handlers={
        HubError: on_problem, VaultError: on_problem, HTTPException: on_problem,
        Exception: on_crash}, routes=[
        *(Route(path, page) for path in PAGES),
        Route("/api/state", state),
        Route("/api/vault/create", create, methods=["POST"]),
        Route("/api/vault/unlock", unlock, methods=["POST"]),
        Route("/api/account/password", action(change_password), methods=["POST"]),
        Route("/api/lock", lock, methods=["POST"]),
        Route("/api/overview", overview),
        Route("/api/documents", action(upload), methods=["POST"]),
        Route("/api/documents/{id}", action(delete_document), methods=["DELETE"]),
        Route("/api/documents/{id}/retry", action(retry), methods=["POST"]),
        Route("/api/ask", action(ask), methods=["POST"]),
        Route("/api/research", action(research), methods=["POST"]),
        Route("/api/messages", action(clear_messages), methods=["DELETE"]),
        Route("/api/damaged", action(remove_damaged), methods=["DELETE"]),
        Route("/api/subsystems/{name}/{wish}", action(subsystem), methods=["POST"]),
        Route("/api/files/{id}", action(file))])
    app.state.launch_key = secrets.token_urlsafe(32)
    return Guard(app, hub, sessions)
