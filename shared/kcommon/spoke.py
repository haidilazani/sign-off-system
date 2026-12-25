"""How an enclosed subsystem talks to the hub: one JSON object per line over its own stdin and stdout.

There is no network port and no shared file, so a subsystem sees only what one job hands it.
"""
import json
import os
import sys
from typing import Callable, Dict, Optional

from . import netguard
from .llm import LLMError
from .settings import SettingsError

MAX_LINE = 64 * 1024 * 1024
Handler = Callable[[dict], dict]


class JobError(Exception):
    """This job failed for a reason that is safe to show. retry: the same job may work later."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def _private_stdout():
    """The real stdout, for the protocol only. Everyone else's prints go to stderr, C libraries included."""
    sys.stdout.flush()
    channel = os.fdopen(os.dup(1), "wb")  # a duplicate is not inherited by child processes
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return channel


def _line(message: dict) -> bytes:
    """PDF text can hold broken characters that UTF-8 cannot carry; they become '?' instead of an error."""
    return json.dumps(message, ensure_ascii=False).encode("utf-8", "replace") + b"\n"


def _failure(job_id: Optional[str], error: str, retry: bool = False) -> bytes:
    return _line({"id": job_id, "ok": False, "error": error, "retry": retry})


def _answer(line: bytes, handlers: Dict[str, Handler]) -> bytes:
    job_id = None
    try:
        job = json.loads(line)
        job_id = job["id"]
        op, data = job["op"], job.get("data") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return _failure(job_id, "The request is not valid")
    if op != "ping" and op not in handlers:
        return _failure(job_id, "Unknown operation")
    try:
        reply = _line({"id": job_id, "ok": True, "data": {} if op == "ping" else handlers[op](data)})
    except JobError as e:
        return _failure(job_id, str(e), e.retry)
    except LLMError as e:
        return _failure(job_id, str(e), retry=True)
    except SettingsError as e:
        return _failure(job_id, str(e))
    except Exception as e:  # its text may quote the document, so only the type is reported
        return _failure(job_id, f"Unexpected problem ({type(e).__name__})")
    return reply if len(reply) <= MAX_LINE else _failure(job_id, "The result is too large")


def serve(name: str, handlers: Dict[str, Handler], *, allow_internet: bool = False) -> int:
    """Answer jobs one at a time until stdin closes. Returns the exit code."""
    channel = _private_stdout()
    netguard.lock_down(allow_internet=allow_internet)

    def send(line: bytes) -> None:
        channel.write(line)
        channel.flush()

    send(_line({"ready": name, "ops": list(handlers)}))
    while line := sys.stdin.buffer.readline(MAX_LINE + 1):
        if len(line) > MAX_LINE:
            return 1  # the rest of the line would be read as new jobs
        send(_answer(line, handlers))
    return 0
