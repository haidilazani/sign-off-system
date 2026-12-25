import os
import stat
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secure_hub import audit  # noqa: E402
from secure_hub.audit import AuditLog  # noqa: E402

KEY = b"k" * 32


@pytest.fixture
def path(tmp_path):
    return tmp_path / "audit.log"


@pytest.fixture
def log(path):
    made = AuditLog(path, KEY)
    for n in range(4):
        made.record("job_done", id=f"{n:032x}", count=n)
    return made


def head(path):
    return path.with_name("audit.log.head")


def test_intact_and_continues_after_reopening(log, path):
    assert log.verify() == (True, "4 entries, all intact")
    again = AuditLog(path, KEY)
    again.record("unlocked")
    assert again.verify() == (True, "5 entries, all intact")


def test_empty_log_is_fine(path):
    assert AuditLog(path, KEY).verify()[0]


def edit(lines):
    lines[1] = lines[1].replace(b'"count": 1', b'"count": 9')


ATTACKS = {
    "edited": edit,
    "first removed": lambda ls: ls.pop(0),
    "middle removed": lambda ls: ls.pop(2),
    "last removed": lambda ls: ls.pop(),
    "all removed": lambda ls: ls.clear(),
    "swapped": lambda ls: ls.reverse(),
    "repeated": lambda ls: ls.append(ls[-1]),
    "added": lambda ls: ls.append(b"0" * 64 + b' {"n": 5}\n'),
    "last cut short": lambda ls: ls.append(ls.pop()[:-10]),
    "newline added": lambda ls: ls.insert(1, b"\n"),
    "endless line": lambda ls: ls.append(b"x" * 1_000_000 + b"\n"),
}


@pytest.mark.parametrize("name", ATTACKS)
def test_damage_shows_and_stays_shown(log, path, name):
    lines = path.read_bytes().splitlines(keepends=True)
    ATTACKS[name](lines)
    path.write_bytes(b"".join(lines))
    assert not log.verify()[0]
    again = AuditLog(path, KEY)  # a restart must not repair the evidence
    assert not again.verify()[0]
    for _ in range(6):
        again.record("later")
    assert not again.verify()[0]
    assert not AuditLog(path, KEY).verify()[0]


def test_log_or_count_deleted(log, path):
    saved = head(path).read_bytes()
    head(path).unlink()
    assert not AuditLog(path, KEY).verify()[0]
    head(path).write_bytes(saved.replace(b"4 ", b"3 ", 1))
    assert not AuditLog(path, KEY).verify()[0]
    head(path).write_bytes(saved)
    assert AuditLog(path, KEY).verify()[0]
    path.unlink()
    assert not AuditLog(path, KEY).verify()[0]


def test_removed_while_running(log, path):
    path.write_bytes(b"")
    log.record("next")
    assert not log.verify()[0]


def test_other_key_fails(log, path):
    assert not AuditLog(path, b"x" * 32).verify()[0]


def test_crash_leftovers_are_not_tampering(log, path):
    """A line written but not yet counted, or half written, is what a power cut leaves."""
    old = head(path).read_bytes()
    log.record("fifth")
    head(path).write_bytes(old)
    assert AuditLog(path, KEY).verify() == (True, "5 entries, all intact")
    with open(path, "ab") as f:
        f.write(b"0123 half a li")
    again = AuditLog(path, KEY)
    again.record("after")
    assert again.verify()[0]


def test_failed_write_is_taken_back(log, path, monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left", str(path))
    monkeypatch.setattr(audit, "write_atomic", full)
    with pytest.raises(OSError) as e:
        log.record("lost")
    assert str(path) not in str(e.value)
    monkeypatch.undo()
    log.record("kept")
    assert log.verify() == (True, "5 entries, all intact")


def test_values_that_could_be_content_are_left_out(path):
    log = AuditLog(path, KEY)
    log.record("x", text="secret words " * 20, raw=b"secret", many=["secret"], ok="extraction")
    log.record("line\nbreak\x7f \u2028", note='"}\n' + "0" * 64)
    text = path.read_text(encoding="utf-8")
    assert "secret" not in text and "extraction" in text and text.count("\n") == 2
    assert log.verify()[0]


def test_threads(log):
    threads = [threading.Thread(target=lambda: [log.record("t") for _ in range(10)]) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert log.verify() == (True, "84 entries, all intact")


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_private_files(tmp_path):
    mask = os.umask(0)
    try:
        AuditLog(tmp_path / "audit.log", KEY).record("x")
    finally:
        os.umask(mask)
    assert {stat.S_IMODE(p.stat().st_mode) for p in tmp_path.iterdir()} == {0o600}
