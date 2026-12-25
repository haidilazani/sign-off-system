"""Runs each subsystem as its own process, with its own queue and thread, so trouble in one stays in one.

Nothing a subsystem does is trusted: silence, a flood, nonsense or a sudden exit all end in the process being
killed and started again later, while the hub and the other subsystems carry on.
"""
import ctypes
import heapq
import itertools
import json
import math
import os
import queue
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Callable, Collection, Mapping, Optional, Protocol

from . import sandbox
from .config import HUB_ROOT, ROOT, SUBSYSTEMS, Config, Subsystem

MAX_LINE = 64 * 1024 * 1024
START_TIMEOUT_S = 60
MAX_BACKOFF_S = 60
MAX_MEMORY = 1536 * 1024 * 1024
MEMORY_CHECK_S = 0.25
IDLE_CHECK_S = 2
MAX_PARTS = 1_000_000  # commas and brackets in one reply: parsing "[[],[],..." takes 30 times its size in memory
NOT_EMPTIED = ("Its scratch folder could not be emptied and may hold plaintext. Delete it by hand from "
               "the scratch or trash folder in HUB_HOME, then start this again.")
NO_SANDBOX = "was not started: the macOS sandbox is not working and ALLOW_NO_SANDBOX is not set"
_PASSED_ON = ("PATH", "LANG", "LC_ALL", "LC_CTYPE",
              # Python does not start on Windows without these
              "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT")


@dataclass(frozen=True)
class Launch:
    name: str
    label: str
    command: Callable[[Path], list[str]]  # for a scratch folder, which is a new one at every start
    cwd: Path
    env: dict[str, str]
    home: Path
    job_timeout_s: float

    def environment(self, scratch: Path) -> dict[str, str]:
        return {**self.env, **dict.fromkeys(("DATA_DIR", "TMPDIR", "TEMP", "TMP"), str(scratch))}


@dataclass(frozen=True)
class Outcome:
    ok: bool
    data: dict = field(default_factory=dict)
    error: str = ""
    retry: bool = False


class Handler(Protocol):
    """What the hub does with jobs. Called from the subsystem's own thread, with no supervisor lock held."""

    def payload(self, name: str, job_id: str) -> Optional[tuple[str, dict]]: ...  # None: the job is gone
    def finished(self, name: str, job_id: str, outcome: Outcome) -> None: ...
    def crashed(self, name: str, reason: str) -> None: ...


class Broken(Exception):
    """The process can no longer be used. The text says why and never quotes what it sent."""

    def __init__(self, reason: str, retry: bool = True):
        super().__init__(reason)
        self.retry = retry


class NotEmptied(Exception):
    """What an earlier run left in the scratch folder is still there, so nothing new may start in it."""


def _enclosed(config: Config, sub: Subsystem, ports: Collection[int], scratch: Path) -> list[str]:
    plain, folder = [sys.executable, "-B", "-m", sub.module], ROOT / sub.folder
    argv = sandbox.wrap(
        plain, model_ports=sorted(ports), writable=[scratch],
        readable=[folder, Path(sys.prefix), Path(sys.base_prefix), scratch],
        hidden=[config.vault_dir, HUB_ROOT / ".env", *(folder / own for own in sub.own_files)],
        internet=sub.name == "research")
    # Judged by the command itself: asking available() separately could get a different answer
    if argv == plain and sys.platform == "darwin" and not config.allow_no_sandbox:
        raise Broken(NO_SANDBOX)
    return argv


def allowed(config: Config) -> list[Subsystem]:
    return [s for s in SUBSYSTEMS if s.name != "research" or config.research_internet]


def launches(config: Config, models: Mapping[str, tuple[dict[str, str], set[int]]]) -> list[Launch]:
    """How to start every allowed subsystem. `models` holds each one's model settings and the ports they use."""
    out = []
    for sub in allowed(config):
        model_env, ports = models[sub.name]
        command = partial(_enclosed, config, sub, ports)
        env = {k: os.environ[k] for k in _PASSED_ON if k in os.environ}
        env |= {"PYTHONUTF8": "1", "KCOMMON_NO_DOTENV": "1", **config.spoke_env, **model_env}
        out.append(Launch(sub.name, sub.label, command, ROOT / sub.folder, env, config.home, sub.job_timeout_s))
    return out


# --- scratch folders ---
# After a hard stop of the hub, a subsystem that was taken over may still be running and changing its folder.
# Its sandbox knows that folder by path. So every start gets a new name, and an old folder is first moved to
# trash/, which no subsystem may write. It is deleted there through folder handles, which never follow a link.

def new_scratch(home: Path, name: str) -> Path:
    """An empty folder for one start of a subsystem. Raises OSError when an older one cannot be deleted."""
    clear_scratch(home, name)
    folder = home / "scratch" / f"{name}-{secrets.token_hex(8)}"
    folder.mkdir(mode=0o700)
    return folder


def clear_scratch(home: Path, name: str) -> None:
    """Delete everything this subsystem left. One item that resists does not keep the others."""
    scratch, trash = home / "scratch", home / "trash"
    problem = None
    for place in (scratch, trash):
        if place.is_symlink():
            raise OSError("a folder of the hub is a link")
        place.mkdir(mode=0o700, exist_ok=True)
    for place in (scratch, trash):
        for entry in os.listdir(place):
            if entry != name and not entry.startswith(f"{name}-"):
                continue
            try:
                if place == scratch:
                    _move_away(scratch, trash, entry, f"{name}-{secrets.token_hex(8)}")
                else:
                    _delete(trash, entry)
            except OSError as e:
                problem = e
    if problem:
        raise problem


def _open_folder(name, parent: Optional[int] = None) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def _move_away(scratch: Path, trash: Path, old: str, new: str) -> None:
    if os.rename not in os.supports_dir_fd:  # Windows
        os.rename(scratch / old, trash / new)
        return
    source, target = _open_folder(scratch), _open_folder(trash)
    try:
        _insist(lambda: os.rename(old, new, src_dir_fd=source, dst_dir_fd=target), source, old)
    finally:
        os.close(source)
        os.close(target)


def _delete(trash: Path, name: str) -> None:
    """Delete a tree of any depth with three handles: inner folders are moved to its top, never descended into."""
    if os.rename not in os.supports_dir_fd:  # Windows
        shutil.rmtree(trash / name)
        return
    parent = _open_folder(trash)
    try:
        if not _is_folder(name, parent):
            return _insist(lambda: os.unlink(name, dir_fd=parent), parent, name)
        root = _insist(lambda: _open_folder(name, parent), parent, name)
        try:
            while entries := os.listdir(root):
                for entry in entries:
                    _delete_entry(entry, root)
        finally:
            os.close(root)
        _insist(lambda: os.rmdir(name, dir_fd=parent), parent, name)
    finally:
        os.close(parent)


def _delete_entry(entry: str, root: int) -> None:
    if not _is_folder(entry, root):
        return _insist(lambda: os.unlink(entry, dir_fd=root), root, entry)
    folder = _insist(lambda: _open_folder(entry, root), root, entry)
    try:
        for inner in os.listdir(folder):
            def remove() -> None:
                if _is_folder(inner, folder):
                    os.rename(inner, secrets.token_hex(16), src_dir_fd=folder, dst_dir_fd=root)
                else:
                    os.unlink(inner, dir_fd=folder)
            _insist(remove, folder, inner)
    finally:
        os.close(folder)
    _insist(lambda: os.rmdir(entry, dir_fd=root), root, entry)


def _is_folder(name: str, parent: int) -> bool:
    def look() -> bool:
        return stat.S_ISDIR(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode)
    return _insist(look, parent)


def _insist(action: Callable, parent: int, name: Optional[str] = None):
    """Do it, and when that is forbidden, once more after taking the protection off the folder and the item."""
    try:
        return action()
    except PermissionError:
        _unprotect(parent)
        if name is not None:
            _unprotect(parent, name)
        return action()


def _unprotect(parent: int, name: Optional[str] = None) -> None:
    """Undo permissions, locked flags and macOS access lists, of `name` in the folder or of the folder itself."""
    info = os.fstat(parent) if name is None else os.stat(name, dir_fd=parent, follow_symlinks=False)
    folder = stat.S_ISDIR(info.st_mode)
    if sys.platform == "darwin":
        path = f"/.vol/{info.st_dev}/{info.st_ino}"  # the item itself, whatever its name points to by now
        _drop_access_list(path)
        if info.st_flags:
            os.chflags(path, 0, follow_symlinks=False)
            _drop_access_list(path)  # a locked file kept its list until now
        if folder:
            os.chmod(path, 0o700, follow_symlinks=False)
    elif name is None:
        os.fchmod(parent, 0o700)
    elif folder:
        handle = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
        try:
            os.chmod(f"/proc/self/fd/{handle}", 0o700)
        finally:
            os.close(handle)


def _drop_access_list(path: str) -> None:
    """macOS lets an access list forbid even the owner to delete. `chmod -N` is no use here: it follows links."""
    system = ctypes.CDLL(None)
    system.acl_init.restype = ctypes.c_void_p
    empty = ctypes.c_void_p(system.acl_init(1))
    try:
        # 0x100 is ACL_TYPE_EXTENDED. A failure shows when the deletion fails
        system.acl_set_link_np(os.fsencode(path), 0x100, empty)
    finally:
        system.acl_free(empty)


class _RUsage(ctypes.Structure):
    """rusage_info_v0 from <sys/resource.h>"""
    _fields_ = [("uuid", ctypes.c_uint8 * 16), *((name, ctypes.c_uint64) for name in (
        "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins", "wired_size",
        "resident_size", "phys_footprint", "proc_start_abstime", "proc_exit_abstime"))]


def memory_of(pid: int) -> int:
    """Bytes in use, or 0 when the process is gone or this system has no simple way to ask (Windows)."""
    if sys.platform == "darwin":
        usage = _RUsage()
        if ctypes.CDLL(None).proc_pid_rusage(pid, 0, ctypes.byref(usage)):
            return 0
        return max(usage.resident_size, usage.phys_footprint)  # the second includes compressed memory
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        return 0


def _finite(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("not a finite number")
    return number


def _parse(line: bytes) -> dict:
    """Strict JSON: no NaN or Infinity, also not written as 1e999. Raises ValueError or RecursionError."""
    if sum(line.count(c) for c in b",[{") > MAX_PARTS:
        raise ValueError("too many parts")
    message = json.loads(line.decode("utf-8"), parse_float=_finite, parse_constant=_finite)
    if not isinstance(message, dict):
        raise ValueError("not an object")
    return message


class _Link:
    """One running process. Pipes are read and written on side threads, so no call outlasts its deadline."""

    def __init__(self, launch: Launch, scratch: Path, wake):
        self.deliberate = False  # killed by us on purpose, so not a crash
        self.broken = False
        self._too_big = False
        self._reason = "stopped unexpectedly"
        self._wake = wake
        self._inbox: queue.Queue = queue.Queue(maxsize=2)
        self._ids = itertools.count(1)
        self._proc = subprocess.Popen(launch.command(scratch), cwd=launch.cwd, env=launch.environment(scratch),
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      start_new_session=os.name == "posix")
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        with self._proc.stdout as out:
            while True:
                try:
                    line = out.readline(MAX_LINE + 1)
                    if not line:
                        return self._fail("stopped unexpectedly")
                    if not line.endswith(b"\n"):
                        return self._fail("sent something unreadable")
                    self._inbox.put_nowait(_parse(line))
                except OSError:
                    return self._fail("stopped unexpectedly")
                except (ValueError, RecursionError):
                    return self._fail("sent something unreadable")
                except queue.Full:  # it talks without being asked
                    return self._fail("sent more than it was asked for")

    def _fail(self, reason: str) -> None:
        if not self.broken:
            self._reason = reason
        self.kill()

    def kill(self) -> None:
        """Safe from any thread and never blocks."""
        self.broken = True
        if self._proc.returncode is None:  # not reaped yet, so the pid is still ours
            try:
                if os.name == "posix":
                    os.killpg(self._proc.pid, signal.SIGKILL)  # and anything it started
                else:
                    self._proc.kill()
            except OSError:
                self._proc.kill()
        try:
            self._inbox.put_nowait(None)
        except queue.Full:
            pass  # whoever waits has something to wake up for already
        self._wake()

    def _write(self, line: bytes) -> None:
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except (OSError, ValueError):
            self._fail("stopped unexpectedly")

    def _receive(self, timeout: float) -> dict:
        end = time.monotonic() + timeout
        while True:
            try:
                message = self._inbox.get(timeout=max(0.0, min(MEMORY_CHECK_S, end - time.monotonic())))
                break
            except queue.Empty:
                self.check_memory()
                if time.monotonic() >= end:
                    self._fail("took too long")
        if message is None or self.deliberate:
            raise self.problem()
        return message

    def problem(self) -> Broken:
        return Broken(self._reason, retry=not self._too_big)

    def check_memory(self) -> None:
        if not self.broken and memory_of(self._proc.pid) > MAX_MEMORY:
            self._too_big = True  # the same input would do it again
            self._fail("used too much memory")

    def wait_ready(self, name: str) -> None:
        if self._receive(START_TIMEOUT_S).get("ready") != name:
            self._fail("did not start correctly")
            raise self.problem()

    def ask(self, op: str, data: dict, timeout: float) -> Outcome:
        # The hub's own job id stays in the hub
        call = f"j{next(self._ids)}"
        line = json.dumps({"id": call, "op": op, "data": data}).encode() + b"\n"
        if len(line) > MAX_LINE:
            return Outcome(False, error="This is too large to process")
        if self.broken or not self._inbox.empty():
            self._fail("sent more than it was asked for")
            raise self.problem()
        threading.Thread(target=self._write, args=(line,), daemon=True).start()
        reply = self._receive(timeout)
        ok, result, error = reply.get("ok"), reply.get("data"), reply.get("error")
        if reply.get("id") == call and ok is True and isinstance(result, dict):
            return Outcome(True, data=result)
        if reply.get("id") == call and ok is False and isinstance(error, str):
            return Outcome(False, error=error, retry=reply.get("retry") is True)
        self._fail("sent something unreadable")
        raise self.problem()

    def close(self) -> None:
        self.kill()
        try:
            self._proc.wait(timeout=5)
            self._proc.stdin.close()
        except (OSError, subprocess.TimeoutExpired):
            pass


class _Worker(threading.Thread):
    """Owns one subsystem: its process, its queue and its state."""

    def __init__(self, launch: Launch, handler: Handler, wanted: bool):
        super().__init__(name=f"hub-{launch.name}", daemon=True)
        self.launch, self.handler = launch, handler
        self.state, self.detail = "starting" if wanted else "stopped", ""
        self._cond = threading.Condition()  # never held while calling the handler
        self._jobs: list[tuple[float, int, str]] = []  # (not before, order, job id)
        self._order = itertools.count()
        self._running: Optional[str] = None
        self._cancelled: set[str] = set()
        self._link: Optional[_Link] = None
        self._wanted, self._closed = wanted, False
        self._blocked = False  # its scratch folder could not be emptied
        self._failures, self._restart_at = 0, 0.0

    # --- called from other threads ---

    def submit(self, job_id: str, delay_s: float = 0) -> None:
        with self._cond:
            heapq.heappush(self._jobs, (time.monotonic() + delay_s, next(self._order), job_id))
            self._cond.notify_all()

    def cancel(self, job_id: str) -> None:
        with self._cond:
            self._jobs = [j for j in self._jobs if j[2] != job_id]
            heapq.heapify(self._jobs)
            if self._running == job_id:
                self._cancelled.add(job_id)
                self._drop_link()

    def halt(self) -> None:
        with self._cond:
            self._wanted, self.state, self.detail = False, "stopped", ""
            self._drop_link()

    def resume(self) -> None:
        """Also cuts short the wait after a crash."""
        with self._cond:
            if self._wanted and self.state not in ("down", "disabled"):
                return
            self._blocked = False
            self._wanted, self.state, self.detail = True, "starting", ""
            self._failures, self._restart_at = 0, 0.0
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed, self.state, self.detail = True, "stopped", ""
            self._drop_link()

    def status(self) -> dict:
        with self._cond:
            return {"name": self.launch.name, "label": self.launch.label, "state": self.state,
                    "queued": len(self._jobs) + (self._running is not None), "detail": self.detail}

    def busy(self) -> bool:
        with self._cond:
            return self._running is not None

    def _drop_link(self) -> None:
        if self._link:
            self._link.deliberate = True
            self._link.kill()
        self._cond.notify_all()

    def _wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    # --- this thread ---

    def run(self) -> None:
        while self._wait_for_turn():
            reason, link = "could not be started", None
            try:
                try:
                    scratch = new_scratch(self.launch.home, self.launch.name)
                except OSError:
                    raise NotEmptied from None
                link = _Link(self.launch, scratch, self._wake)
                if self._adopt(link):
                    link.wait_ready(self.launch.name)
                    self._set("up")
                    self._serve(link)
            except NotEmptied:
                self._disable()
                continue
            except Broken as e:
                reason = str(e)
            except Exception:  # whatever it was, this thread is the only one that can restart the subsystem
                pass
            deliberate = self._retire(link)
            if not deliberate:
                self._crash(reason)

    def _wait_for_turn(self) -> bool:
        """Block until a process should be started. False when the hub is locking."""
        with self._cond:
            while not self._closed:
                left = self._restart_at - time.monotonic()
                ready = self._wanted and not self._blocked
                if ready and left <= 0:
                    self.state, self.detail = "starting", ""
                    return True
                self._cond.wait(left if ready else None)
            return False

    def _set(self, state: str, detail: str = "") -> None:
        with self._cond:
            if self._wanted and not self._closed:
                self.state, self.detail = state, detail

    def _adopt(self, link: _Link) -> bool:
        with self._cond:
            self._link = link
            if self._closed or not self._wanted:  # stopped while it was starting
                self._drop_link()
            return not link.broken

    def _retire(self, link: Optional[_Link]) -> bool:
        """Clean up after a process. True when it ended because we wanted it to."""
        if link:
            link.close()
        with self._cond:
            self._link = None
            deliberate = bool(link and link.deliberate)
        try:
            clear_scratch(self.launch.home, self.launch.name)
        except OSError:
            pass  # tried again before the next start, which does not happen if it still cannot be emptied
        return deliberate

    def _disable(self) -> None:
        """No more tries by itself: only a person can clear this up. Start, or the next unlock, looks again."""
        with self._cond:
            self._blocked = True
            if self._wanted and not self._closed:
                self.state, self.detail = "disabled", NOT_EMPTIED
        try:
            self.handler.crashed(self.launch.name, "scratch folder could not be emptied")
        except Exception:
            pass  # only a note in the audit log

    def _crash(self, reason: str) -> None:
        with self._cond:
            wait = min(2 ** self._failures, MAX_BACKOFF_S)
            self._failures = min(self._failures + 1, 10)
            self._restart_at = time.monotonic() + wait
            if self._wanted and not self._closed:
                self.state, self.detail = "down", f"It {reason}. Trying again within {wait} s."
        try:
            self.handler.crashed(self.launch.name, reason)
        except Exception:
            pass  # only a note in the audit log

    def _next_job(self, link: _Link) -> str:
        with self._cond:
            while True:
                if link.broken:
                    raise link.problem()
                left = self._jobs[0][0] - time.monotonic() if self._jobs else None
                if left is not None and left <= 0:
                    self._running = heapq.heappop(self._jobs)[2]
                    return self._running
                self._cond.wait(IDLE_CHECK_S if left is None else min(left, IDLE_CHECK_S))
                link.check_memory()

    def _serve(self, link: _Link) -> None:
        while True:
            job_id = self._next_job(link)
            try:
                self._do(link, job_id)
            finally:
                with self._cond:
                    self._running = None
                    self._cancelled.discard(job_id)

    def _do(self, link: _Link, job_id: str) -> None:
        request = self.handler.payload(self.launch.name, job_id)
        if request is None:
            return
        broken = None
        try:
            outcome = link.ask(*request, self.launch.job_timeout_s)
            with self._cond:
                self._failures = 0  # it can do its work, so the next crash is a new problem
        except Broken as e:
            with self._cond:
                if link.deliberate:  # not the job's fault: first in line again, unless it was cancelled
                    if job_id not in self._cancelled:
                        heapq.heappush(self._jobs, (0.0, next(self._order), job_id))
                    raise
            broken, outcome = e, Outcome(False, error=f"The subsystem {e}", retry=e.retry)
        self.handler.finished(self.launch.name, job_id, outcome)
        if broken:
            raise broken


class Supervisor:
    """All the subsystems of one unlocked session."""

    def __init__(self, starts: list[Launch], handler: Handler, stopped: Collection[str] = ()):
        self._workers = {s.name: _Worker(s, handler, s.name not in stopped) for s in starts}

    def start(self) -> None:
        for worker in self._workers.values():
            worker.start()

    def runs(self, name: str) -> bool:
        return name in self._workers

    def submit(self, name: str, job_id: str, delay_s: float = 0) -> None:
        self._workers[name].submit(job_id, delay_s)

    def cancel(self, name: str, job_id: str) -> None:
        if name in self._workers:
            self._workers[name].cancel(job_id)

    def halt(self, name: str) -> None:
        self._workers[name].halt()

    def resume(self, name: str) -> None:
        self._workers[name].resume()

    def busy(self) -> bool:
        return any(w.busy() for w in self._workers.values())

    def status(self) -> list[dict]:
        return [self._workers[s.name].status() if s.name in self._workers else
                {"name": s.name, "label": s.label, "state": "disabled", "queued": 0, "detail": ""}
                for s in SUBSYSTEMS]

    def close(self) -> None:
        """Kill every process first, then wait for the threads, so one slow exit does not keep the others alive."""
        for worker in self._workers.values():
            worker.close()
        deadline = time.monotonic() + 10
        for worker in self._workers.values():
            if worker.is_alive():
                worker.join(max(0.0, deadline - time.monotonic()))
