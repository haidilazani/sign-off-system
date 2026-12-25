"""Real processes under the real sandbox. What an attacker would try, one attempt per test."""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secure_hub import sandbox  # noqa: E402

needs_sandbox = pytest.mark.skipif(not sandbox.available(), reason="no working sandbox-exec here")
DENIED = "PermissionError"

CONNECT = """
import socket, sys
for target in sys.argv[1:]:
    host, port = target.rsplit(":", 1)
    try:
        socket.create_connection((host, int(port)), 3)
        print("open")
    except OSError as e:
        print(type(e).__name__)
"""


class Box:
    """Runs Python code enclosed, with one writable and one hidden folder."""

    def __init__(self, root, writable="scratch", hidden="vault"):
        self.writable, self.hidden = root / writable, root / hidden
        self.writable.mkdir()
        self.hidden.mkdir()
        self.secret = self.hidden / "secret"
        self.secret.write_text("SECRET", encoding="utf-8")

    def run(self, code, *args, ports=(), internet=False, readable=(), hidden=None):
        argv = sandbox.wrap([sys.executable, "-B", "-c", code, *map(str, args)], model_ports=list(ports),
                            readable=list(readable),
                            writable=[self.writable], hidden=[hidden or self.hidden], internet=internet)
        assert argv[0] == sandbox.SANDBOX_EXEC
        r = subprocess.run(argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        lines = r.stderr.strip().splitlines()
        return r.stdout.split() if r.returncode == 0 else [lines[-1].split(":")[0] if lines else "failed"]


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


@pytest.fixture
def listener():
    made = []

    def listen(host="127.0.0.1", family=socket.AF_INET):
        s = socket.socket(family, socket.SOCK_STREAM)
        s.bind((host, 0))
        s.listen(16)
        made.append(s)
        return s.getsockname()[1]
    yield listen
    [s.close() for s in made]


def own_addresses():
    text = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True).stdout
    return [a for a in re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", text) if not a.startswith("127.")]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_there_is_a_sandbox_on_a_mac():
    """Otherwise every test below would be skipped, and a broken profile would look like a pass."""
    assert sandbox.available()


def test_unchanged_without_a_sandbox(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "available", lambda: False)
    assert sandbox.wrap(["a", "b"], model_ports=[1], readable=[], writable=[tmp_path], hidden=[]) == ["a", "b"]


def test_probe_notices_a_sandbox_that_does_nothing(monkeypatch, tmp_path):
    fake = tmp_path / "sandbox-exec"
    fake.write_text('#!/bin/sh\nwhile [ "$1" != "-p" ]; do shift; done\nshift 2\nexec "$@"\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", str(fake))
    monkeypatch.setattr(sandbox, "_works", False)
    assert not sandbox.available()


@needs_sandbox
@pytest.mark.parametrize("problem", [subprocess.TimeoutExpired("probe", 10), OSError("no more processes")])
def test_a_failed_probe_is_tried_again(monkeypatch, problem):
    def fail(*a, **k):
        raise problem
    monkeypatch.setattr(sandbox, "_works", False)
    with monkeypatch.context() as m:
        m.setattr(sandbox.subprocess, "run", fail)
        assert not sandbox.available()
    assert sandbox.available()
    monkeypatch.setattr(sandbox.subprocess, "run", fail)
    assert sandbox.available()  # success is remembered


def test_bad_port_cannot_become_a_rule(monkeypatch):
    monkeypatch.setattr(sandbox, "available", lambda: True)
    for port in ("*", '1") (allow default) ("', 0, 70000):
        with pytest.raises(ValueError):
            sandbox.wrap(["x"], model_ports=[port], readable=[], writable=[], hidden=[])


@needs_sandbox
def test_only_the_model_port_is_reachable(box, listener):
    model, other = listener(), listener()
    got = box.run(CONNECT, f"127.0.0.1:{model}", f"localhost:{model}", f"127.0.0.1:{other}", f"0.0.0.0:{other}",
                  f"::ffff:127.0.0.1:{other}", ports=[model])
    assert got == ["open", "open", DENIED, DENIED, DENIED]


@needs_sandbox
@pytest.mark.parametrize("ports", [False, True])
def test_internet_mode_opens_no_other_local_port(box, listener, ports):
    """Including the ways round it: the wildcard address, IPv4 inside IPv6, and this computer's own LAN address."""
    model, other, six = listener(), listener("0.0.0.0"), listener("::1", socket.AF_INET6)
    targets = [f"127.0.0.1:{other}", f"localhost:{other}", f"0.0.0.0:{other}", f"::ffff:127.0.0.1:{other}",
               f"::1:{six}", *(f"{a}:{other}" for a in own_addresses())]
    got = box.run(CONNECT, f"127.0.0.1:{model}", *targets, ports=[model] if ports else [], internet=True)
    assert got == ["open" if ports else DENIED] + [DENIED] * len(targets)


@needs_sandbox
@pytest.mark.parametrize("internet", [False, True])
def test_no_listening_no_udp(box, internet):
    listen = "import socket; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()"
    udp = "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('127.0.0.1', 9))"
    assert box.run(listen, internet=internet) == box.run(udp, internet=internet) == [DENIED]


@needs_sandbox
def test_no_name_lookup_and_no_socket_files_without_internet(box, tmp_path):
    assert box.run("import socket; socket.getaddrinfo('example.com', 443)") == ["socket.gaierror"]
    dns = "import socket; socket.socket(socket.AF_UNIX).connect('/private/var/run/mDNSResponder')"
    assert box.run(dns) == [DENIED]


READ = "import sys; print(open(sys.argv[1]).read())"


@needs_sandbox
def test_hidden_folder_cannot_be_read_by_any_route(box, tmp_path):
    outside = tmp_path / "plain"
    outside.write_text("fine", encoding="utf-8")
    assert box.run(READ, outside, readable=[tmp_path]) == ["fine"]
    assert box.run(READ, box.secret, readable=[tmp_path]) == [DENIED]  # hidden wins
    assert box.run(READ, box.secret) == [DENIED]
    assert box.run(READ, box.writable / ".." / "vault" / "secret") == [DENIED]
    assert box.run(READ, f"/System/Volumes/Data{box.secret.resolve()}") == [DENIED]
    assert box.run("import os, sys; os.listdir(sys.argv[1])", box.hidden) == [DENIED]
    assert box.run("import os, sys; os.stat(sys.argv[1])", box.secret) == [DENIED]
    link = "import os, sys; os.symlink(sys.argv[1], sys.argv[2]); print(open(sys.argv[2]).read())"
    assert box.run(link, box.secret, box.writable / "soft") == [DENIED]
    assert box.run("import os, sys; os.link(*sys.argv[1:])", box.secret, box.writable / "hard") == [DENIED]
    move = "import os, sys; os.rename(*sys.argv[1:])"
    assert box.run(move, box.hidden, box.writable / "moved") == [DENIED]
    assert box.run("import os, sys; os.execv('/bin/cat', ['cat', sys.argv[1]])", box.secret) == ["cat"]


@needs_sandbox
def test_hidden_rule_holds_when_the_setting_is_spelled_differently(box):
    """The disk ignores case, so HUB_HOME may be typed in the wrong case. The vault must still be hidden."""
    spelled = box.hidden.with_name("VAULT")
    if not spelled.exists():
        pytest.skip("this disk is case-sensitive")
    assert box.run(READ, box.secret, hidden=spelled) == [DENIED]


@needs_sandbox
def test_writes_stay_in_the_scratch_folder(box, tmp_path):
    write = "import sys; open(sys.argv[1], 'a').write('x'); print('written')"
    victim = tmp_path / "victim"
    victim.write_text("", encoding="utf-8")
    assert box.run(write, box.writable / "new") == ["written"]
    assert box.run(write, "/dev/null") == ["written"]
    for target in (victim, tmp_path / "new", box.hidden / "new", box.writable / ".." / "new2", "/tmp/kc-new"):
        assert box.run(write, target) == [DENIED]
    assert box.run("import os, sys; os.remove(sys.argv[1])", victim) == [DENIED]
    assert box.run("import os, sys; os.chmod(sys.argv[1], 0o777)", victim) == [DENIED]
    (box.writable / "out").symlink_to(victim)
    assert box.run(write, box.writable / "out") == [DENIED]
    assert victim.read_text(encoding="utf-8") == ""


@needs_sandbox
@pytest.mark.parametrize("name", ['a" (allow default) "b', "a) (allow file-read*) (b", "a=b", "a\\b", "a\nb",
                                  "\u00e9 #|", ";x", '")) (allow network*) ((x "'])
def test_folder_names_cannot_become_rules(tmp_path, listener, name):
    odd = Box(tmp_path, writable="w" + name, hidden="h" + name)
    write = "import sys; open(sys.argv[1], 'w').write('x'); print('written')"
    assert odd.run(write, odd.writable / "f") == ["written"]
    assert odd.run(write, tmp_path / "f") == [DENIED]
    assert odd.run(READ, odd.secret) == [DENIED]
    assert odd.run(CONNECT, f"127.0.0.1:{listener()}") == [DENIED]


@needs_sandbox
@pytest.mark.parametrize("internet", [False, True])
def test_cannot_get_another_program_to_act(box, internet):
    assert box.run("import subprocess; subprocess.run(['/usr/bin/true'])", internet=internet) == [DENIED]
    assert box.run("import os, sys; os.kill(int(sys.argv[1]), 0)", os.getpid(), internet=internet) == [DENIED]
    for argv in (["/usr/bin/open", "-g", "/tmp"], ["/bin/launchctl", "list"]):
        code = f"import os; os.execv({argv[0]!r}, {argv!r})"
        r = subprocess.run(sandbox.wrap([sys.executable, "-c", code], model_ports=[], readable=[], writable=[],
                                        hidden=[], internet=internet), capture_output=True, timeout=30)
        assert r.returncode != 0, argv


@needs_sandbox
def test_hidden_wins_inside_writable(tmp_path):
    outer = tmp_path / "outer"
    (outer / "vault").mkdir(parents=True)
    argv = sandbox.wrap([sys.executable, "-c", "import sys; open(sys.argv[1], 'w')", str(outer / "vault" / "x")],
                        model_ports=[], readable=[outer], writable=[outer], hidden=[outer / "vault"])
    assert subprocess.run(argv, capture_output=True, timeout=30).returncode != 0
    assert not (outer / "vault" / "x").exists()


@needs_sandbox
def test_reading_is_denied_unless_allowed(box, tmp_path):
    """The places the review could read: temporary folders, shared folders, the home folder, a task's .env."""
    allowed = tmp_path / "task"
    allowed.mkdir()
    (allowed / "code.py").write_text("code", encoding="utf-8")
    (allowed / ".env").write_text("KEY", encoding="utf-8")
    assert box.run(READ, allowed / "code.py", readable=[allowed]) == ["code"]
    assert box.run(READ, allowed / ".env", readable=[allowed], hidden=allowed / ".env") == [DENIED]
    assert box.run(READ, allowed / "code.py") == [DENIED]
    for folder in {tempfile.gettempdir(), "/private/tmp", "/Users/Shared", str(Path.home())}:
        with tempfile.NamedTemporaryFile("w", dir=folder, prefix=".kc-canary-") as canary:
            canary.write("CANARY")
            canary.flush()
            assert box.run(READ, canary.name) == [DENIED], folder
            assert box.run(READ, f"/System/Volumes/Data{Path(canary.name).resolve()}") == [DENIED], folder
            assert box.run("import os, sys; os.listdir(sys.argv[1])", folder) == [DENIED], folder
    xattr = "import os, sys; os.execv('/usr/bin/xattr', ['xattr', '-l', sys.argv[1]])"
    assert "Operation" not in box.run(xattr, box.writable) and box.run(xattr, allowed / "code.py") != []


@needs_sandbox
def test_scratch_folder_itself_cannot_be_removed_or_replaced(box, tmp_path):
    w = box.writable
    assert box.run("import os, sys; os.rmdir(sys.argv[1])", w) == [DENIED]
    assert box.run("import os, sys; os.rename(sys.argv[1], sys.argv[1] + 'x')", w) == [DENIED]
    assert box.run("import os, sys; os.rename(sys.argv[1], sys.argv[1] + '/in')", w)[0] in (DENIED, "OSError")
    assert box.run("import os, sys; os.chmod(sys.argv[1], 0o777)", w) == [DENIED]
    assert w.is_dir() and not w.is_symlink()
    normal = """
import os, shutil, sys, tempfile
os.chdir(sys.argv[1])
folder = tempfile.mkdtemp(dir=".")
open(folder + "/a", "w").write("x")
os.replace(folder + "/a", "b")
shutil.rmtree(folder)
os.remove("b")
print(os.listdir("."))
"""
    assert box.run(normal, w) == ["[]"]


@needs_sandbox
def test_planted_links_are_refused(tmp_path):
    target = tmp_path / "target"
    (target / "sub").mkdir(parents=True)
    link, dangling = tmp_path / "link", tmp_path / "dangling"
    link.symlink_to(target)
    dangling.symlink_to(tmp_path / "nowhere")
    for path in (link, link / "sub", dangling, link / "missing", target / ".." / "link"):
        for kind in ("readable", "writable", "hidden"):
            folders = {"readable": [], "writable": [], "hidden": [], kind: [path]}
            with pytest.raises(ValueError) as e:
                sandbox.wrap(["/usr/bin/true"], model_ports=[], **folders)
            assert str(tmp_path) not in str(e.value)
    sandbox.wrap(["/usr/bin/true"], model_ports=[], readable=[Path(sys.base_prefix)], writable=[Path("/tmp/x")],
                 hidden=[])  # links of Homebrew's Python and of macOS itself


INSPECT = """
import ctypes, sys
libc, pid = ctypes.CDLL(None), int(sys.argv[1])
def sysctl(*mib):
    size, out = ctypes.c_size_t(1 << 20), ctypes.create_string_buffer(1 << 20)
    failed = libc.sysctl((ctypes.c_int * len(mib))(*mib), len(mib), out, ctypes.byref(size), None, 0)
    return b"" if failed else out.raw[:size.value]
out = ctypes.create_string_buffer(4096)
print("args", b"CANA" + b"RY" in sysctl(1, 49, pid), b"CANA" + b"RY" in sysctl(1, 38, pid))
print("list", len(sysctl(1, 14, 0)) > 0, len(sysctl(1, 14, 1, pid)) > 0)
print("info", libc.proc_pidpath(pid, out, 4096) > 0, libc.proc_pidinfo(pid, 3, 0, out, 4096) > 0,
      libc.proc_listpids(1, 0, out, 4096) > 0)
"""


@needs_sandbox
def test_other_processes_cannot_be_inspected(box):
    """KERN_PROCARGS2 gives the arguments and environment of any process of the same user."""
    other = subprocess.Popen([sys.executable, "-c", "print(flush=True); input()", "CANARY-argument"],
                             env={**os.environ, "SECRET": "CANARY"}, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        other.stdout.readline()
        plain = subprocess.run([sys.executable, "-c", INSPECT, str(other.pid)], capture_output=True, text=True)
        assert plain.stdout.split()[1] == "True"  # the probe does work outside
        for internet in (False, True):
            assert box.run(INSPECT, other.pid, internet=internet) == [
                "args", "False", "False", "list", "False", "False", "info", "False", "False", "False"]
        ps = box.run("import os, sys; os.execv('/bin/ps', ['ps', '-Eww', '-p', sys.argv[1]])", other.pid)
        assert "CANARY" not in " ".join(ps)
    finally:
        other.communicate(b"\n")


LOCK_OUT = """
import ctypes, os, sys
libc, P = ctypes.CDLL(None), ctypes.c_void_p
libc.acl_from_text.restype = libc.filesec_init.restype = P
libc.acl_set_file.argtypes = [ctypes.c_char_p, ctypes.c_int, P]
libc.filesec_set_property.argtypes = [P, ctypes.c_int, P]
os.chdir(sys.argv[1])
everyone = b"group:ABCDEFAB-CDEF-ABCD-EFAB-CDEF0000000C:everyone:12:deny:"
acl = libc.acl_from_text(b"!#acl 1\\n" + everyone + b"delete,read,delete_child\\n")
security = libc.filesec_init()
assert acl and libc.filesec_set_property(security, 5, ctypes.byref(P(acl))) == 0
os.mkdir("d")
os.chmod("d", 0o700)
done = [libc.acl_set_file(b"d", 0x100, acl)]
for call, args in (("chmodx_np", [b"d"]), ("mkdirx_np", [b"m"]), ("mkfifox_np", [b"p"]), ("openx_np", [b"o", 0x201])):
    getattr(libc, call).argtypes = [ctypes.c_char_p, *[ctypes.c_int] * (len(args) - 1), P]
    done.append(getattr(libc, call)(*args, security))
libc.chflags.argtypes = [ctypes.c_char_p, ctypes.c_uint]
done.append(libc.chflags(b"d", 2))
print(*("refused" if r == -1 else "done" for r in done))
"""


@needs_sandbox
@pytest.mark.parametrize("internet", [False, True])
def test_scratch_files_cannot_be_made_undeletable(box, tmp_path, internet):
    """An access list that denies deleting, or a locked flag, kept the hub from emptying the folder."""
    plain = tmp_path / "plain"
    plain.mkdir()
    try:
        r = subprocess.run([sys.executable, "-c", LOCK_OUT, str(plain)], capture_output=True, text=True)
        assert r.stdout.split() == ["done"] * 6, r.stderr  # every one of these works outside the sandbox
    finally:
        subprocess.run(["/usr/bin/chflags", "-R", "nouchg", str(plain)], capture_output=True)
        for path in (plain / "d", plain / "m", plain / "p", plain / "o"):
            subprocess.run(["/bin/chmod", "-N", str(path)], capture_output=True)
    assert box.run(LOCK_OUT, box.writable, internet=internet) == ["refused"] * 6
    shutil.rmtree(box.writable)


# --- the real subsystems, by running their own tests with every process enclosed

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = """
import subprocess, sys
from pathlib import Path
sys.path.insert(0, {hub!r})
from secure_hub import sandbox
assert sandbox.available()
real = subprocess.Popen

import http.server, socket
free = [socket.create_server(("127.0.0.1", 0)) for _ in range(20)]
ports = [s.getsockname()[1] for s in free]
[s.close() for s in free]
allowed = tuple(ports)  # every server of the tests gets one of these: the web sites start after the subsystem

class Enclosed(real):
    def __init__(self, argv, **k):
        if "-m" in argv:
            task, scratch = Path(k["cwd"]), Path(k["env"]["DATA_DIR"])
            argv = sandbox.wrap(argv, readable=[task], writable=[scratch], hidden=[task / ".env", task / "data"],
                                model_ports=allowed,
                                internet="research" in argv[-1] or "spoke_local" in argv[-1])
            assert argv[0] == sandbox.SANDBOX_EXEC
            print("ENCLOSED", file=sys.__stderr__)
        super().__init__(argv, **k)

subprocess.Popen = Enclosed

make = http.server.HTTPServer.__init__
def on_allowed_port(self, address, *a, **k):
    make(self, (address[0], ports.pop()), *a, **k)
http.server.HTTPServer.__init__ = on_allowed_port
"""


@needs_sandbox
@pytest.mark.parametrize("task", ["task-1-guidelines-bot", "task-2-file-extraction", "task-3-report-drafter",
                                  "task-4-prospect-research"])
def test_real_subsystem_works_enclosed(task, tmp_path):
    (tmp_path / "enclose_plugin.py").write_text(PLUGIN.format(hub=str(ROOT / "hub")), encoding="utf-8")
    r = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-x", "-s", "-p", "no:cacheprovider",
                        "-p", "enclose_plugin", "tests/test_spoke.py"], cwd=ROOT / task, capture_output=True,
                       text=True, timeout=240, env={**os.environ, "PYTHONPATH": str(tmp_path)})
    assert r.returncode == 0, r.stdout[-3000:]
    assert "ENCLOSED" in r.stderr
