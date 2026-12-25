"""One wrapper for a model server on this computer (Ollama, llama.cpp, LM Studio...).

- local only: a remote address, or a local server that would pass the text on to a cloud model, is refused
- slots: PRIMARY, FALLBACK and (Task 3) CHECKER, each set by <SLOT>_BASE_URL / _API_KEY / _MODEL
- retries short rate limits, then moves to the next slot
- never returns an empty or cut-off answer as if it were complete
- logs every call, including failed ones, to data/usage.csv

Tests replace `llm.transport` with a function; nothing else needs mocking.
"""
import json
import re
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Type, TypeVar
from urllib.parse import urlsplit

import httpx
from openai import APIConnectionError, APIStatusError, OpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from .netguard import is_loopback
from .settings import SettingsError, get, get_int
from .usage import log_call

T = TypeVar("T", bound=BaseModel)
MAX_WAIT_S = 20  # a longer wait means a daily quota: move to the next provider instead
TIMEOUT = httpx.Timeout(300, connect=5)  # a local model can be slow, but a local connection is not


class LLMError(RuntimeError):
    """No provider gave a usable answer. Callers must treat this as a failure, never as a pass."""


class BadReplyError(LLMError):
    """The provider works, but the model kept returning JSON that doesn't fit. Retrying rarely helps."""


class _NotChecked(Exception):
    """The server would not say whether the model runs here, so nothing may be sent to it."""


@dataclass
class Provider:
    slot: str
    base_url: str
    api_key: str
    model: str


@dataclass
class Reply:
    text: str
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    finish_reason: str = "stop"


def provider(slot: str) -> Optional[Provider]:
    url, model = get(f"{slot}_BASE_URL"), get(f"{slot}_MODEL")
    return Provider(slot, url, get(f"{slot}_API_KEY", "none"), model) if url and model else None


def local_problem(base_url: str, model: str) -> str:
    """Why this model setting could send text off this computer, or "" when it is fine."""
    if re.search(r"[\x00-\x20\x7f\\]", base_url):  # URL parsers disagree about these
        return "the address contains characters that are not allowed"
    try:
        url = urlsplit(base_url)
        host, _ = url.hostname, url.port
    except ValueError:
        return "the address is not a valid URL"
    if url.scheme not in ("http", "https"):
        return "the address must start with http:// or https://"
    if "@" in url.netloc:
        return "the address must not contain a user name or password"
    if not is_loopback(host):
        return "the address must be on this computer (localhost or 127.0.0.1)"
    if model.strip().lower().endswith((":cloud", "-cloud")):
        return "the model runs in the cloud, not on this computer"
    return ""


_clients: dict = {}


def _refuse_remote(request: httpx.Request) -> None:
    """Last look at the address really being used, whatever parsed the URL before this."""
    if not is_loopback(request.url.host):
        raise SettingsError("A model request was about to leave this computer and was stopped")


def _http_client() -> httpx.Client:
    """No proxies from the environment and no redirects: both could carry the text elsewhere."""
    return httpx.Client(trust_env=False, follow_redirects=False, timeout=TIMEOUT,
                        event_hooks={"request": [_refuse_remote]})


def _refuse_cloud_model(http: httpx.Client, p: Provider) -> None:
    """Ollama can list a model as local while running it on a remote host. Asked every time: it can change."""
    url = urlsplit(p.base_url)
    try:
        r = http.post(f"{url.scheme}://{url.netloc}/api/show", json={"model": p.model}, timeout=10)
        if r.status_code in (404, 405, 501):
            return  # not Ollama, or no such model; the real request will tell
        info = r.json() if r.status_code == 200 else None
    except httpx.ConnectError:
        return  # nothing is listening; the real request will say so
    except (httpx.HTTPError, ValueError):
        info = None
    if not isinstance(info, dict):
        raise _NotChecked
    if info.get("remote_host") or info.get("remote_model"):
        raise SettingsError(f"{p.slot}_MODEL runs in the cloud, not on this computer. Choose a local model.")


def _openai_transport(p: Provider, system: str, user: str, max_tokens: int, json_mode: bool) -> Reply:
    key = (p.base_url, p.api_key)
    if key not in _clients:
        http = _http_client()
        _clients[key] = http, OpenAI(api_key=p.api_key, base_url=p.base_url, max_retries=0, timeout=TIMEOUT,
                                     http_client=http)
    http, client = _clients[key]
    _refuse_cloud_model(http, p)
    extra = {"response_format": {"type": "json_object"}} if json_mode else {}
    started = time.time()
    r = client.chat.completions.create(
        model=p.model, temperature=0, max_tokens=max_tokens,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], **extra)
    usage = getattr(r, "usage", None)
    choice = r.choices[0] if r.choices else None
    return Reply(
        text=((choice.message.content if choice else "") or "").strip(),
        provider=p.slot.lower(), model=p.model,
        prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
        completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
        latency_s=round(time.time() - started, 2),
        finish_reason=(choice.finish_reason if choice else "") or "stop")


transport: Callable[..., Reply] = _openai_transport
sleep = time.sleep  # tests replace this so retries are instant


def _wait_for(err: APIStatusError, attempt: int) -> float:
    try:
        return float(err.response.headers.get("retry-after", ""))
    except (TypeError, ValueError, AttributeError):
        return 2.0 * 2 ** attempt


def chat(system: str, user: str, *, label: str, slots: Sequence[str] = ("PRIMARY", "FALLBACK"),
         max_tokens: int = 0, json_mode: bool = False, retries: int = 3) -> Reply:
    """Ask the first configured slot, moving down the list on failure. Raises LLMError if all fail.

    SettingsError, before anything is sent, when any of the slots is not local."""
    providers = [p for p in map(provider, slots) if p]
    if not providers:
        raise LLMError(f"No model configured. Fill {slots[0]}_BASE_URL and {slots[0]}_MODEL in .env")
    for p in providers:
        problem = local_problem(p.base_url, p.model)
        if problem:
            raise SettingsError(f"{p.slot} model setting refused: {problem}")
    max_tokens = max_tokens or get_int("MAX_OUTPUT_TOKENS", 2000)
    last = ""
    for p in providers:
        for attempt in range(retries):
            wait = 0.0
            try:
                r = transport(p, system, user, max_tokens, json_mode)
                if r.text and r.finish_reason != "length":
                    log_call(label=label, provider=r.provider, model=r.model, prompt_tokens=r.prompt_tokens,
                             completion_tokens=r.completion_tokens, latency_s=r.latency_s, status="ok")
                    return r
                last = ("answer was cut off" if r.text else "empty answer") + "; raise MAX_OUTPUT_TOKENS"
                log_call(label=label, provider=r.provider, model=r.model, prompt_tokens=r.prompt_tokens,
                         completion_tokens=r.completion_tokens, latency_s=r.latency_s, status="error", note=last)
                break  # the same request would be cut off again
            except SettingsError:
                raise  # a remote model is a wrong setup, not a reason to try the next slot
            except _NotChecked:
                last, wait, give_up = "could not check that the model is local", 2.0 * 2 ** attempt, False
            except RateLimitError as e:
                last, wait = "rate limited (429)", _wait_for(e, attempt)
                give_up = wait > MAX_WAIT_S
            except APIStatusError as e:
                last, wait = f"provider returned HTTP {e.status_code}", _wait_for(e, attempt)
                give_up = e.status_code < 500 or wait > MAX_WAIT_S  # bad key or bad model name
            except APIConnectionError:
                last, wait, give_up = "could not reach the provider", 2.0 * 2 ** attempt, False
            except Exception as e:  # e.g. a wrong BASE_URL that answers with a web page
                last, give_up = f"unexpected reply ({type(e).__name__}); check {p.slot}_BASE_URL", True
            log_call(label=label, provider=p.slot.lower(), model=p.model, status="error", note=last)
            if give_up or attempt == retries - 1:
                break
            sleep(wait)
    raise LLMError(f"No usable answer from {', '.join(p.slot.lower() for p in providers)}. Last problem: {last}")


def parse_json(text: str) -> dict:
    """Read a JSON object from a reply, tolerating a ```json fence or a leading <think> block."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
    text = fence.group(1).strip() if fence else text
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in the reply")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj


def chat_json(system: str, user: str, schema: Type[T], *, label: str,
              slots: Sequence[str] = ("PRIMARY", "FALLBACK"), max_tokens: int = 0) -> T:
    """chat() whose reply must match a pydantic model. One repair attempt, then BadReplyError."""
    problem = ""
    for _ in range(2):
        ask = user if not problem else (
            f"{user}\n\nYour previous reply was rejected: {problem}\nReply again with only the JSON object.")
        reply = chat(system, ask, label=label, slots=slots, max_tokens=max_tokens, json_mode=True)
        try:
            return schema.model_validate(parse_json(reply.text))
        except ValidationError as e:
            problem = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])
        except ValueError as e:
            problem = str(e)[:200]
    # The details can quote the document, and this message is shown and logged
    raise BadReplyError(f"The model did not return valid JSON for {label}")
