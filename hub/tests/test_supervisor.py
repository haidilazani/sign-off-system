"""Real processes speaking the bus protocol, some of them badly. No real subsystem and no model is used."""
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secure_hub import sandbox  # noqa: E402
from secure_hub import supervisor as sup  # noqa: E402
from secure_hub.supervisor import Launch, Supervisor  # noqa: E402

NAMES = ("guidelines", "extraction", "reports", "research")
NO_MODELS = dict.fromkeys(NAMES, ({}, set()))

FAKE = r'''
import json, os, sys, time
name = sys.argv[1]
out = sys.stdout.buffer
def raw(b):
    out.write(b); out.flush()
def say(o):
    raw(json.dumps(o).encode() + b"\n")
if "mute" in sys.argv: time.sleep(60)
say({"ready": "someone else" if "liar" in sys.argv else name, "ops": ["echo"]})
for line in sys.stdin.buffer:
    job = json.loads(line)
    op, d = job["op"], job["data"]
    ok = {"id": job["id"], "ok": True, "data": d}
    if op == "echo": say(ok)
    elif op == "pid": say({**ok, "data": {"pid": os.getpid()}})
    elif op == "env": say({**ok, "data": dict(os.environ)})
    elif op == "size": say({**ok, "data": {"n": len(d["blob"])}})
    elif op == "slow": time.sleep(d["s"]); say(ok)
    elif op == "refuse": say({"id": job["id"], "ok": False, "error": "no", "retry": d["retry"]})
    elif op == "crash": print("SECRET", file=sys.stderr); os._exit(3)
    elif op == "hang": time.sleep(60)
    elif op == "deaf": sys.stdin.close(); time.sleep(60)
    elif op == "garbage": raw(b"SECRET this is not json\n")
    elif op == "binary": raw(b"\xff\xfe\x00\n")
    elif op == "deep": raw(b"[" * 200000 + b"\n")
    elif op == "array": raw(b"[1]\n")
    elif op == "wrongid": say({**ok, "id": "j999"})
    elif op == "badshape": say({"id": job["id"], "ok": True, "data": "text"})
    elif op == "infinity": raw(b'{"id": "%s", "ok": true, "data": {"pages": Infinity}}\n' % job["id"].encode())
    elif op == "overflow": raw(b'{"id": "%s", "ok": true, "data": {"pages": 1e999}}\n' % job["id"].encode())
    elif op == "parts": raw(b"[" + b"[]," * 1000000 + b"[]]\n")
    elif op == "hog": keep = [bytearray(os.urandom(1 << 20)) for _ in range(d["mb"])]; time.sleep(60)
    elif op == "hog_later": say(ok); keep = [bytearray(os.urandom(1 << 20)) for _ in range(d["mb"])]
    elif op == "plant":
        import shutil; s = os.environ["DATA_DIR"]; shutil.rmtree(s); os.symlink(d["target"], s); os._exit(1)
    elif op == "nest":
        s = os.environ["DATA_DIR"]; os.symlink(d["target"], s + "/link"); os.mkdir(s + "/shut"); open(s + "/shut/f", "w")
        os.chmod(s + "/shut", 0); os._exit(1)
    elif op == "flood":
        while True: say(ok)
    elif op == "endless":
        while True: raw(b"x" * 65536)
    elif op == "answer_and_die": say(ok); os._exit(0)
    elif op == "litter":
        open(os.path.join(os.environ["DATA_DIR"], "left.docx"), "w").write("SECRET"); os._exit(1)
'''


class Recorder:
    """Stands in for the hub: jobs are given as {id: (op, data)}."""

    def __init__(self):
        self.jobs, self.results, self.crashes = {}, [], []
        self.cond = threading.Condition()

    def payload(self, name, job_id):
        return self.jobs.get(job_id)

    def finished(self, name, job_id, outcome):
        with self.cond:
            self.results.append((name, job_id, outcome))
            self.cond.notify_all()

    def crashed(self, name, reason):
        self.crashes.append((name, reason))

    def wait(self, count, timeout=15):
        with self.cond:
            assert self.cond.wait_for(lambda: len(self.results) >= count, timeout), self.results
        return self.results


def until(check, timeout=15):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.01)


@pytest.fixture
def bus(tmp_path, monkeypatch):
    monkeypatch.setattr(sup, "MAX_BACKOFF_S", 0.2)
    monkeypatch.setattr(sup, "MAX_LINE", 4 * 1024 * 1024)
    script = tmp_path / "fake.py"
    script.write_text(FAKE, encoding="utf-8")
    made = []

    def make(timeout=5.0, stopped=(), **flags):
        (tmp_path / "scratch").mkdir(exist_ok=True)
        rec = Recorder()
        starts = []
        for name in ("guidelines", "extraction"):
            argv = [sys.executable, "-B", str(script), name, *flags.get(name, [])]
            starts.append(Launch(name, name, lambda scratch, argv=argv: argv, tmp_path,
                                 {"PATH": os.environ["PATH"]}, tmp_path, timeout))
        s = Supervisor(starts, rec, stopped)
        made.append(s)
        s.start()

        def send(op, data=None, name="guidelines"):
            job_id = f"job{len(rec.jobs)}"
            rec.jobs[job_id] = (op, data or {})
            s.submit(name, job_id)
            return job_id
        return s, rec, send

    yield make
    for s in made:
        s.close()


def state(s, name="guidelines"):
    return next(x for x in s.status() if x["name"] == name)


def test_a_job_is_answered(bus):
    s, rec, send = bus()
    send("echo", {"x": "é"})
    outcome = rec.wait(1)[0][2]
    assert outcome.ok and outcome.data == {"x": "é"}
    until(lambda: state(s) == {"name": "guidelines", "label": "guidelines", "state": "up", "queued": 0, "detail": ""})
    assert state(s, "research")["state"] == "disabled"


def test_a_payload_larger_than_the_pipe_buffer(bus):
    _, rec, send = bus()
    send("size", {"blob": "a" * 3_000_000})
    assert rec.wait(1)[0][2].data == {"n": 3_000_000}


def test_a_payload_over_the_line_limit_is_refused_without_a_crash(bus):
    s, rec, send = bus()
    send("size", {"blob": "a" * 5_000_000})
    outcome = rec.wait(1)[0][2]
    assert not outcome.ok and not outcome.retry and not rec.crashes


def test_refusals_keep_their_message(bus):
    _, rec, send = bus()
    send("refuse", {"retry": True})
    send("refuse", {"retry": False})
    assert [(r[2].error, r[2].retry) for r in rec.wait(2)] == [("no", True), ("no", False)]


@pytest.mark.parametrize("op", ["crash", "garbage", "binary", "deep", "array", "wrongid", "badshape", "endless",
                                "infinity", "overflow", "parts"])
def test_bad_behaviour_costs_only_that_job(bus, op):
    s, rec, send = bus()
    until(lambda: state(s, "extraction")["state"] == "up")
    send("slow", {"s": 0.5}, name="extraction")
    send(op)
    send("echo", {"after": 1})
    results = {job: outcome for _, job, outcome in rec.wait(3)}
    assert not results["job1"].ok and results["job1"].retry
    assert "SECRET" not in results["job1"].error
    assert results["job2"].data == {"after": 1}     # the same subsystem came back
    assert results["job0"].ok                       # the other one never noticed
    assert [name for name, _ in rec.crashes] == ["guidelines"]


@pytest.mark.parametrize("op", ["hang", "deaf"])
def test_a_job_that_takes_too_long_is_killed(bus, op):
    _, rec, send = bus(timeout=0.5)
    send(op, {"blob": "a" * 3_000_000})
    send("echo")
    results = rec.wait(2)
    assert "too long" in results[0][2].error and results[0][2].retry
    assert results[1][2].ok


def test_a_flood_of_valid_answers_is_a_crash(bus):
    s, rec, send = bus()
    send("flood")
    until(lambda: rec.crashes)
    send("echo", {"after": 1})
    assert rec.wait(2)[-1][2].data == {"after": 1}


def test_dying_right_after_an_answer_keeps_the_answer(bus):
    _, rec, send = bus()
    send("answer_and_die", {"x": 1})
    assert rec.wait(1)[0][2].data == {"x": 1}
    until(lambda: rec.crashes)


def test_killed_from_outside_while_idle_restarts(bus):
    _, rec, send = bus()
    send("pid")
    pid = rec.wait(1)[0][2].data["pid"]
    os.kill(pid, signal.SIGTERM)
    until(lambda: rec.crashes)
    send("pid")
    assert rec.wait(2)[1][2].data["pid"] != pid


def test_the_wait_between_restarts_grows_and_shows(bus, monkeypatch):
    monkeypatch.setattr(sup, "MAX_BACKOFF_S", 60)
    s, rec, _ = bus(guidelines=["liar"])
    until(lambda: len(rec.crashes) >= 2)
    until(lambda: "within 2 s" in state(s)["detail"])
    assert state(s)["state"] == "down" and rec.crashes[0][1] == "did not start correctly"
    assert state(s, "extraction")["state"] == "up"


def test_never_getting_ready_counts_as_a_crash(bus, monkeypatch):
    monkeypatch.setattr(sup, "START_TIMEOUT_S", 0.3)
    _, rec, _ = bus(guidelines=["mute"])
    until(lambda: ("guidelines", "took too long") in rec.crashes)


def test_stopped_by_the_user_keeps_the_running_job(bus):
    s, rec, send = bus()
    send("slow", {"s": 1})
    send("echo")
    until(lambda: s.busy())
    s.halt("guidelines")
    until(lambda: not s.busy())
    time.sleep(0.2)
    assert state(s) == {**state(s), "state": "stopped", "queued": 2}
    assert not rec.results and not rec.crashes
    s.resume("guidelines")
    assert [job for _, job, _ in rec.wait(2)] == ["job0", "job1"]


def test_stop_then_start_at_once_is_not_a_crash(bus):
    s, rec, send = bus()
    send("slow", {"s": 0.3})
    until(lambda: s.busy())
    s.halt("guidelines")
    s.resume("guidelines")
    assert rec.wait(1)[0][2].ok and not rec.crashes


def test_a_cancelled_job_is_dropped_and_the_next_one_runs(bus):
    s, rec, send = bus()
    first, second, third = send("hang"), send("echo"), send("echo", {"x": 3})
    until(lambda: s.busy())
    s.cancel("guidelines", second)
    s.cancel("guidelines", first)
    assert rec.wait(1)[0][1] == third
    assert not rec.crashes and len(rec.results) == 1


def test_a_deleted_job_is_skipped(bus):
    s, rec, send = bus()
    s.submit("guidelines", "unknown")
    send("echo")
    assert len(rec.wait(1)) == 1


def test_close_kills_everything_quickly(bus):
    s, rec, send = bus()
    send("pid")
    pid = rec.wait(1)[0][2].data["pid"]
    send("hang")
    until(lambda: s.busy())
    started = time.monotonic()
    s.close()
    assert time.monotonic() - started < 3
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert len(rec.results) == 1


def test_scratch_is_emptied_after_a_crash(bus, tmp_path):
    _, rec, send = bus()
    send("litter")
    send("echo")
    rec.wait(2)
    [folder] = (tmp_path / "scratch").glob("guidelines-*")
    assert list(folder.iterdir()) == [] and list((tmp_path / "trash").iterdir()) == []


def test_every_start_gets_a_folder_with_a_new_name(bus):
    _, rec, send = bus()
    for op in ("env", "crash", "env"):
        send(op)
    first, _, second = (outcome.data for _, _, outcome in rec.wait(3))
    assert first["DATA_DIR"] == first["TMPDIR"] != second["DATA_DIR"]


@pytest.mark.parametrize("op", ["plant", "nest"])
def test_links_planted_in_scratch_are_removed_and_not_followed(bus, tmp_path, op):
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "precious").write_text("x", encoding="utf-8")
    _, rec, send = bus()
    send(op, {"target": str(victim)})
    send("echo")
    assert rec.wait(2)[1][2].ok
    [folder] = (tmp_path / "scratch").glob("guidelines-*")
    assert not folder.is_symlink() and list(folder.iterdir()) == [] and (victim / "precious").exists()


def nest(folder, depth):
    """Deeper than any path may be, so it can only be made (and removed) step by step."""
    fd = os.open(folder, os.O_RDONLY)
    for _ in range(depth):
        os.mkdir("d" * 200, dir_fd=fd)
        inner = os.open("d" * 200, os.O_RDONLY, dir_fd=fd)
        os.close(fd)
        fd = inner
    os.close(os.open("left.docx", os.O_CREAT | os.O_WRONLY, dir_fd=fd))
    os.close(fd)


@pytest.fixture
def home(tmp_path):
    """A HUB_HOME that is taken apart afterwards, even when the code under test could not."""
    yield tmp_path
    if sys.platform == "darwin":
        chmod, chflags = ["!", "-type", "l", "-exec", "/bin/chmod"], ["-exec", "/usr/bin/chflags", "-h", "0"]
        for undo in ([*chmod, "-N"], chflags, [*chmod, "-N"], [*chmod, "700"]):  # chmod -N would follow links
            subprocess.run(["/usr/bin/find", str(tmp_path), "-maxdepth", "5", *undo, "{}", ";"],
                           stderr=subprocess.DEVNULL)
    if sys.platform != "win32":
        subprocess.run(["/bin/rm", "-rf", *map(str, tmp_path.iterdir())], check=True)


def left_in(home):
    return [*(home / "scratch").iterdir(), *(home / "trash").iterdir()]


@pytest.mark.skipif(sys.platform == "win32", reason="needs dir_fd")
def test_a_scratch_folder_nested_past_the_path_limit_is_emptied(home):
    folder = home / "scratch" / "reports-old"
    folder.mkdir(parents=True)
    nest(folder, 1500)
    sup.clear_scratch(home, "reports")
    assert left_in(home) == []


@pytest.mark.skipif(sys.platform == "win32", reason="permissions work differently")
def test_folders_without_permissions_are_emptied(home):
    folder = home / "scratch" / "reports-old"
    (folder / "a" / "b").mkdir(parents=True)
    (folder / "a" / "b" / "left").touch()
    for path in (folder / "a" / "b", folder / "a", folder):
        path.chmod(0)
    sup.clear_scratch(home, "reports")
    assert left_in(home) == []


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS access control lists")
def test_access_lists_and_locks_do_not_protect_leftovers_and_links_stay_unfollowed(home):
    folder, victim = home / "scratch" / "reports-old", home / "victim"
    inner = folder / "in"
    inner.mkdir(parents=True)
    victim.write_text("x", encoding="utf-8")
    (inner / "link").symlink_to(victim)
    (inner / "locked").write_text("x", encoding="utf-8")
    rule = "everyone deny delete,delete_child,list,search,writeattr,chown"
    for path in (victim, inner / "locked"):
        subprocess.run(["/bin/chmod", "+a", rule, str(path)], check=True)
    for path in (inner / "locked", inner / "link"):
        os.chflags(path, stat.UF_IMMUTABLE, follow_symlinks=False)
    for path in (inner, folder):
        subprocess.run(["/bin/chmod", "+a", rule, str(path)], check=True)
    with pytest.raises(OSError):
        shutil.rmtree(folder)  # so all this really is in the way
    sup.clear_scratch(home, "reports")
    assert left_in(home) == []
    assert "deny" in subprocess.run(["/bin/ls", "-le", str(victim)], capture_output=True, text=True).stdout


SWAP = r'''
import os, sys, time
folder, canary = sys.argv[1:]
held = os.open(folder, os.O_RDONLY)  # still leads to the folder after it was moved
os.chdir(folder)
print("ready", flush=True)
n = 0
end = time.monotonic() + 30
while time.monotonic() < end:
    for where in (None, held):
        try: names = os.listdir(folder if where is None else where)
        except OSError: names = []
        for name in names:
            n += 1
            base = folder + "/" if where is None else ""
            try:
                os.rename(base + name, f"{base}away{n}", src_dir_fd=where, dst_dir_fd=where)
                os.symlink(canary, base + name, dir_fd=where)
            except OSError: pass
    for path in (folder, folder + "/back", "back"):
        try: os.mkdir(path)
        except OSError: pass
'''


@pytest.mark.skipif(not sandbox.available(), reason="needs the macOS sandbox")
def test_a_surviving_subsystem_that_swaps_links_during_the_cleanup_reaches_nothing(home):
    canary = home / "canary"
    canary.mkdir()
    (canary / "precious").write_text("x", encoding="utf-8")
    canary.chmod(0o750)
    (home / "scratch").mkdir()
    for _ in range(5):
        folder = sup.new_scratch(home, "reports")
        for i in range(300):
            (folder / f"d{i}" / "in").mkdir(parents=True)
            (folder / f"d{i}" / "precious").touch()
        argv = sandbox.wrap([sys.executable, "-c", SWAP, str(folder), str(canary)], model_ports=[],
                            readable=[Path(sys.prefix), Path(sys.base_prefix), folder], writable=[folder], hidden=[])
        attacker = subprocess.Popen(argv, stdout=subprocess.PIPE)
        try:
            assert attacker.stdout.readline() == b"ready\n"
            until(lambda: any(p.is_symlink() for p in folder.iterdir()))  # the attack is under way
            new = sup.new_scratch(home, "reports")
            time.sleep(0.1)
            assert attacker.poll() is None
            assert (canary / "precious").exists() and stat.S_IMODE(canary.stat().st_mode) == 0o750
            sup.clear_scratch(home, "reports")  # also what it may have put back under the old name
            assert new != folder and left_in(home) == []
        finally:
            attacker.kill()
            attacker.wait()
            attacker.stdout.close()


def test_a_scratch_folder_that_resists_disables_only_its_subsystem(bus, monkeypatch):
    real, stuck = sup.clear_scratch, [True]

    def clear(home, name):
        if stuck[0] and name == "guidelines":
            raise PermissionError
        real(home, name)
    monkeypatch.setattr(sup, "clear_scratch", clear)
    s, rec, send = bus()
    send("echo")
    send("echo", name="extraction")
    assert rec.wait(1)[0][0] == "extraction"
    until(lambda: state(s)["state"] == "disabled")
    assert "may hold plaintext" in state(s)["detail"] and state(s)["queued"] == 1
    stuck[0] = False
    s.resume("guidelines")
    assert rec.wait(2)[1][2].ok and state(s)["state"] == "up"


def test_scratch_below_a_link_is_refused(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "guidelines-1").mkdir()
    (tmp_path / "scratch").symlink_to(tmp_path / "real")
    with pytest.raises(OSError):
        sup.new_scratch(tmp_path, "guidelines")
    assert [p.name for p in (tmp_path / "real").iterdir()] == ["guidelines-1"]


@pytest.mark.skipif(sys.platform == "win32", reason="no memory limit on Windows")
def test_a_subsystem_that_eats_memory_is_killed_and_the_job_not_repeated(bus, monkeypatch):
    monkeypatch.setattr(sup, "MAX_MEMORY", 100 * 1024 * 1024)
    _, rec, send = bus()
    send("hog", {"mb": 200})
    send("echo")
    results = rec.wait(2)
    assert results[0][2] == sup.Outcome(False, error="The subsystem used too much memory", retry=False)
    assert results[1][2].ok


@pytest.mark.skipif(sys.platform == "win32", reason="no memory limit on Windows")
def test_memory_is_watched_between_jobs_too(bus, monkeypatch):
    monkeypatch.setattr(sup, "MAX_MEMORY", 100 * 1024 * 1024)
    monkeypatch.setattr(sup, "IDLE_CHECK_S", 0.1)
    _, rec, send = bus()
    send("hog_later", {"mb": 200})
    until(lambda: ("guidelines", "used too much memory") in rec.crashes)


@pytest.mark.skipif(sys.platform == "win32", reason="not measured on Windows")
def test_memory_is_measured():
    before = sup.memory_of(os.getpid())
    held = bytearray(os.urandom(50 << 20))
    assert 1 << 20 < before < sup.memory_of(os.getpid()) - (len(held) >> 1)


def test_a_subsystem_stopped_earlier_is_not_started(bus):
    s, rec, send = bus(stopped={"guidelines"})
    send("echo")
    until(lambda: state(s, "extraction")["state"] == "up")
    assert state(s) == {**state(s), "state": "stopped", "queued": 1} and not rec.results
    s.resume("guidelines")
    assert rec.wait(1)[0][2].ok


def test_macos_without_a_sandbox_starts_nothing_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setattr(sup.sys, "platform", "darwin")
    monkeypatch.setattr(sup.sandbox, "wrap", lambda argv, **k: argv)
    monkeypatch.setattr(sup.subprocess, "Popen", lambda *a, **k: pytest.fail("something was started"))
    (tmp_path / "scratch").mkdir()
    from secure_hub import config
    s = Supervisor(sup.launches(config.load({"HUB_HOME": str(tmp_path)}), NO_MODELS), Recorder())
    s.start()
    try:
        until(lambda: all(x["state"] in ("down", "disabled") for x in s.status()))
        assert "ALLOW_NO_SANDBOX" in state(s)["detail"]
    finally:
        s.close()
    allowed = sup.launches(config.load({"HUB_HOME": str(tmp_path), "ALLOW_NO_SANDBOX": "1"}), NO_MODELS)
    assert allowed[0].command(tmp_path) == [sys.executable, "-B", "-m", "guidelines_bot.spoke"]


def test_a_handler_that_fails_does_not_end_the_thread(bus):
    s, rec, send = bus()
    good = rec.payload
    rec.payload = lambda name, job: 1 / 0
    send("echo")
    until(lambda: rec.crashes)
    rec.payload = good
    send("echo", {"x": 1})
    assert rec.wait(1)[0][2].data == {"x": 1}


def test_the_subsystem_environment_is_built_from_scratch(tmp_path, monkeypatch):
    from secure_hub import config
    monkeypatch.setenv("MY_CLOUD_TOKEN", "SECRET")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")
    settings = config.load({"HUB_HOME": str(tmp_path), "PRIMARY_MODEL": "m", "RESEARCH_ALLOW_INTERNET": "0"})
    starts = sup.launches(settings, dict.fromkeys(NAMES, ({"PRIMARY_BASE_URL": "http://127.0.0.1:5/v1"}, {5})))
    assert [s.name for s in starts] == ["guidelines", "extraction", "reports"]
    for s in starts:
        assert "SECRET" not in str(s.env) and not {"HTTPS_PROXY", "HOME", "HUB_HOME"} & s.env.keys()
        assert s.env["KCOMMON_NO_DOTENV"] == "1" and s.environment(tmp_path / "x")["TMPDIR"] == str(tmp_path / "x")
        assert s.env["PRIMARY_BASE_URL"] == "http://127.0.0.1:5/v1" and "11434" not in str(s.env)


@pytest.mark.skipif(not sandbox.available(), reason="needs the macOS sandbox")
def test_the_enclosure_each_subsystem_really_gets(tmp_path):
    """The rules are tested with the sandbox itself. This checks that the hub asks for the right ones."""
    from secure_hub import config
    settings = config.load({"HUB_HOME": str(tmp_path / "home"), "RESEARCH_ALLOW_INTERNET": "1"})
    settings.vault_dir.mkdir(parents=True)
    (settings.vault_dir / "key.json").write_text("x", encoding="utf-8")
    starts = {s.name: s for s in sup.launches(settings, NO_MODELS)}
    scratch = {name: sup.new_scratch(settings.home, name) for name in starts}
    for folder in scratch.values():
        (folder / "own").write_text("x", encoding="utf-8")

    elsewhere = tmp_path / "private.txt"
    elsewhere.write_text("x", encoding="utf-8")

    def allowed(s, code, *args):
        argv = s.command(scratch[s.name])
        argv = [*argv[:argv.index(sys.executable)], sys.executable, "-c", code, *map(str, args)]
        return subprocess.run(argv, env=s.env, capture_output=True, timeout=20).returncode == 0

    read, write = "import sys; open(sys.argv[1]).read()", "import sys; open(sys.argv[1], 'w')"
    for name, s in starts.items():
        own, other = scratch[name], scratch["reports" if name != "reports" else "research"]
        assert allowed(s, read, own / "own") and allowed(s, write, own / "new")
        assert not allowed(s, write, settings.home / "trash" / "new")
        assert not allowed(s, read, settings.vault_dir / "key.json")
        assert not allowed(s, read, other / "own") and not allowed(s, write, other / "own")
        assert not allowed(s, write, tmp_path / "elsewhere")
        assert not allowed(s, read, elsewhere)
        assert allowed(s, read, s.cwd / "README.md")
        ready = subprocess.run(s.command(own), cwd=s.cwd, env=s.environment(own), input=b"", capture_output=True, timeout=60)
        assert ready.returncode == 0 and json.loads(ready.stdout)["ready"] == name


@pytest.mark.skipif(not sandbox.available(), reason="needs the macOS sandbox")
def test_documents_kept_for_standalone_use_are_hidden(tmp_path, monkeypatch):
    from secure_hub import config
    monkeypatch.setattr(sup, "ROOT", tmp_path / "project")
    (tmp_path / "home").mkdir()
    settings = config.load({"HUB_HOME": str(tmp_path / "home"), "RESEARCH_ALLOW_INTERNET": "1"})
    private = {"guidelines": "docs", "extraction": "inbox", "reports": "data", "research": "data"}
    for s in sup.launches(settings, NO_MODELS):
        for place in (private[s.name], "code"):
            (s.cwd / place).mkdir(parents=True)
            (s.cwd / place / "real.pdf").write_text("x", encoding="utf-8")
        argv = s.command(sup.new_scratch(settings.home, s.name))
        argv = argv[:argv.index(sys.executable)]
        for place, readable in ((private[s.name], False), ("code", True)):
            run = subprocess.run([*argv, "/bin/cat", str(s.cwd / place / "real.pdf")], capture_output=True)
            assert (run.returncode == 0) is readable


@pytest.mark.parametrize("bad", [{"PRIMARY_BASE_URL": "https://api.example.com/v1", "PRIMARY_MODEL": "m"},
                                 {"CHECKER_MODEL": "big:cloud"}, {"HUB_PORT": "0"}, {"HUB_PORT": "x"},
                                 {"RESEARCH_ALLOW_INTERNET": "yes"}, {"IDLE_LOCK_MINUTES": "0"},
                                 {"ALLOW_NO_SANDBOX": "true"}])
def test_unsafe_settings_are_refused(bad):
    from secure_hub import config
    with pytest.raises(config.ConfigError) as e:
        config.load(bad)
    assert "example.com" not in str(e.value)
