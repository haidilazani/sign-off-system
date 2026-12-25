"""The guard cannot be taken off again, so each check runs in its own process."""
import subprocess
import sys
from pathlib import Path

import pytest

SHARED = str(Path(__file__).resolve().parents[1])
START = """
import socket, sys
sys.path.insert(0, sys.argv[1])
from kcommon.netguard import NetworkBlocked, lock_down
tcp = lambda f=socket.AF_INET: socket.socket(f, socket.SOCK_STREAM)
udp = lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
"""


def run(code):
    r = subprocess.run([sys.executable, "-B", "-c", START + code, SHARED], capture_output=True, text=True,
                       timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


BLOCKED = [
    "tcp().connect(('192.0.2.1', 80))", "tcp().connect_ex(('192.0.2.1', 80))",
    "tcp().connect(('0.0.0.0', 80))", "tcp().connect(('', 80))",
    "tcp().connect(('localhost.evil.invalid', 80))",
    "tcp(socket.AF_INET6).connect(('2001:db8::1', 80))",
    "tcp(socket.AF_INET6).connect(('::ffff:192.0.2.1', 80))",
    "udp().sendto(b'x', ('192.0.2.1', 53))", "udp().sendto(b'x', 0, ('evil.invalid', 53))",
    "udp().sendmsg([b'x'], [], 0, ('192.0.2.1', 53))",
    "socket.create_connection(('evil.invalid', 80), 2)",
    "socket.getaddrinfo('evil.invalid', 80)", "socket.getaddrinfo(b'evil.invalid', 80)",
    "socket.getaddrinfo('localhost.', 80)", "socket.gethostbyname('localhost.evil.invalid')",
    "socket.gethostbyname_ex('evil.invalid')", "socket.gethostbyaddr('192.0.2.1')",
    "socket.getnameinfo(('192.0.2.1', 80), 0)",
    "__import__('_socket').socket(socket.AF_INET, socket.SOCK_STREAM).connect(('192.0.2.1', 80))",
    "__import__('urllib.request').request.urlopen('http://evil.invalid/', timeout=2)",
    "__import__('httpx').get('http://192.0.2.1/', timeout=2)",
    "__import__('asyncio').run(__import__('asyncio').open_connection('192.0.2.1', 80))",
]


@pytest.mark.parametrize("attempt", BLOCKED)
def test_blocked(attempt):
    out = run(f"""
lock_down()
try:
    {attempt}
    print("went through")
except Exception as e:
    seen = []
    while e is not None and e not in seen:
        seen.append(e)
        e = getattr(e, "reason", None) or e.__cause__ or e.__context__
    print(any(isinstance(x, NetworkBlocked) or "is blocked" in str(x) for x in seen))
    print(any(isinstance(x, NetworkBlocked) and ("evil" in str(x) or "192" in str(x)) for x in seen))
""")
    assert out.split() == ["True", "False"]  # blocked by us, and the message does not say where to


def test_names_are_stopped_before_the_lookup():
    """connect() looks a name up by itself, which would already send it out."""
    assert run("""
lock_down()
import time
started = time.time()
sys.addaudithook(lambda e, a: print("too late") if e == "socket.connect" else None)
try:
    tcp().connect(("evil.invalid", 80))
except NetworkBlocked:
    print("stopped")
""") == "stopped"


def test_loopback_works():
    assert run("""
lock_down()
lock_down()
server = tcp()
server.bind(("127.0.0.1", 0))
server.listen()
port = server.getsockname()[1]
for host in ("127.0.0.1", "localhost"):
    socket.create_connection((host, port), 5).sendall(b"hi")
print(server.accept()[0].recv(2))
receiver = udp()
receiver.bind(("127.0.0.1", 0))
udp().sendto(b"dgram", receiver.getsockname())
print(receiver.recv(9))
a, b = socket.socketpair()
a.sendall(b"pair")
print(b.recv(9))
socket.getaddrinfo("::1", 80), socket.getaddrinfo(None, 80)
""").split("\n") == ["b'hi'", "b'dgram'", "b'pair'"]


def test_internet_leaves_everything_open_until_locked():
    assert run("""
before = socket.socket.connect
lock_down(allow_internet=True)
print(socket.socket.connect is before)
lock_down()
try:
    tcp().connect(("192.0.2.1", 80))
except NetworkBlocked:
    print("blocked")
""").split() == ["True", "blocked"]


@pytest.mark.parametrize("host,local", [
    ("localhost", True), ("LOCALHOST", True), ("127.0.0.1", True), ("127.9.9.9", True), ("::1", True),
    ("::ffff:127.0.0.1", True), (b"127.0.0.1", True),
    ("", False), (None, False), (2130706433, False), ("2130706433", False), ("0.0.0.0", False), ("::", False),
    ("localhost.evil.com", False), ("127.0.0.1.evil.com", False), ("evil-localhost", False), ("localhost.", False),
    ("localhost\0.evil.com", False), ("::ffff:8.8.8.8", False), ("10.0.0.1", False), ("169.254.169.254", False),
    ("\u24dbocalhost", False), ("127.0.0.1 ", False)])
def test_is_loopback(host, local):
    sys.path.insert(0, SHARED)
    from kcommon.netguard import is_loopback
    assert is_loopback(host) is local
