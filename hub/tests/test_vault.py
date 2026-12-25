import json
import os
import stat
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secure_hub import vault as v  # noqa: E402

FAST = v.KdfParams(iterations=1, lanes=1, memory_kib=64)
NAME = "Test Owner"
GOOD = "correct horse battery"
WRONG = "wrong horse battery!"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def box(tmp_path, clock):
    b = v.Vault(tmp_path / "vault", FAST, clock)
    b.create(NAME, GOOD)
    return b


def path_of(box, obj_id):
    return box._folder / "objects" / obj_id


def parts(raw):
    """(header fields, sealed meta, sealed data) of an object file."""
    head = list(v.HEAD.unpack(raw[:v.HEAD.size]))
    cut = v.HEAD.size + head[4]
    return head, raw[v.HEAD.size:cut], raw[cut:]


def test_round_trip_survives_lock_and_a_new_process(box, clock):
    a = box.put("document", b"alpha", {"name": "a.pdf"})
    empty = box.put("row", b"")
    key = box.derive_key("audit")
    box.lock()
    again = v.Vault(box._folder, FAST, clock)
    assert again.exists and not again.unlocked
    assert again.unlock(NAME, GOOD) == 0
    assert again.get(a) == b"alpha" and again.get(empty) == b""
    assert again.info(a) == {"name": "a.pdf", "id": a, "kind": "document", "created": clock.now}
    assert again.derive_key("audit") == key != again.derive_key("other") and len(key) == 32


def test_update_merges_meta_and_keeps_identity(box):
    a = box.put("document", b"one", {"x": 1, "y": 1})
    before = box.info(a)
    box.update(a, meta={"y": 2})
    assert box.get(a) == b"one" and box.info(a) == {**before, "y": 2}
    box.update(a, data=b"two")
    assert box.get(a) == b"two" and box.info(a) == {**before, "y": 2}
    with pytest.raises(v.VaultError):
        box.update(a, meta={"kind": "report"})


def test_list_is_oldest_first_even_in_one_clock_tick(box):
    ids = [box.put("message", b"", {"n": n}) for n in range(20)]
    box.put("job", b"")
    assert [i["id"] for i in box.list("message")] == ids
    assert len(box.list()) == 21


def test_delete(box):
    a = box.put("row", b"x")
    box.delete(a)
    box.delete(a)
    with pytest.raises(v.NotFound):
        box.get(a)
    assert box.list() == [] and not path_of(box, a).exists()


def test_nothing_readable_on_disk(box):
    box.put("document", b"SECRET-DATA", {"name": "SECRET-NAME"})
    box.lock()
    everything = b"".join(p.read_bytes() for p in box._folder.rglob("*") if p.is_file())
    for word in (b"SECRET-DATA", b"SECRET-NAME", b"document", GOOD.encode()):
        assert word not in everything


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_only_the_owner_can_read_and_no_temp_files_stay(box):
    old_mask = os.umask(0)
    try:
        a = box.put("row", b"x")
        box.update(a, meta={"n": 1})
    finally:
        os.umask(old_mask)
    for p in [box._folder, *box._folder.rglob("*")]:
        assert stat.S_IMODE(p.stat().st_mode) == (0o700 if p.is_dir() else 0o600), p.name
        assert not p.name.startswith(".tmp-")


def test_every_seal_uses_a_new_nonce_and_new_data_a_new_key(box):
    a = box.put("row", b"same", {"m": 1})
    seen = [parts(path_of(box, a).read_bytes())]
    for change in ({"meta": {"m": 1}}, {"data": b"same"}, {"data": b"same"}):
        box.update(a, **change)
        seen.append(parts(path_of(box, a).read_bytes()))
    assert len({s[0][3] for s in seen}) == 4                    # meta nonce, every write
    assert seen[0][0][5] == seen[1][0][5] and seen[0][2] == seen[1][2]  # data untouched by a meta update
    assert len({s[0][5] for s in seen}) == len({s[0][2] for s in seen}) == 3  # data nonce and object key
    assert len({s[2] for s in seen}) == 3


# --- attacks on the files

def test_any_flipped_byte_is_caught(box):
    a = box.put("row", b"some data", {"name": "n"})
    raw = path_of(box, a).read_bytes()
    for i in range(len(raw)):
        path_of(box, a).write_bytes(raw[:i] + bytes([raw[i] ^ 1]) + raw[i + 1:])
        with pytest.raises(v.Tampered):
            box.get(a)
    path_of(box, a).write_bytes(raw)
    assert box.get(a) == b"some data"


def test_objects_and_parts_cannot_be_swapped(box):
    a, b = box.put("row", b"data-a", {"n": "a"}), box.put("row", b"data-b", {"n": "b"})
    raw_a, raw_b = path_of(box, a).read_bytes(), path_of(box, b).read_bytes()
    path_of(box, a).write_bytes(raw_b)  # whole file
    with pytest.raises(v.Tampered):
        box.info(a)
    head_a, meta_a, data_a = parts(raw_a)
    head_b, _, data_b = parts(raw_b)
    mixed = head_a[:5] + head_b[5:]  # b's data under a's key and meta
    path_of(box, a).write_bytes(v.HEAD.pack(*mixed) + meta_a + data_b)
    with pytest.raises(v.Tampered):
        box.info(a)
    path_of(box, a).write_bytes(v.HEAD.pack(*head_a[:5], *head_a[5:]) + data_a + meta_a)  # parts traded
    with pytest.raises(v.Tampered):
        box.info(a)


def test_old_data_cannot_return_under_new_meta(box):
    """Same object, same id: the meta names the one data seal it belongs to."""
    a = box.put("row", b"old!", {"status": "draft"})
    old_head, _, old_data = parts(path_of(box, a).read_bytes())
    box.update(a, data=b"new!", meta={"status": "final"})
    head, meta, _ = parts(path_of(box, a).read_bytes())
    path_of(box, a).write_bytes(v.HEAD.pack(*head[:5], *old_head[5:]) + meta + old_data)
    with pytest.raises(v.Tampered):
        box.info(a)


def test_wrong_lengths_are_refused_without_allocating(box, monkeypatch):
    a = box.put("row", b"data")
    raw = path_of(box, a).read_bytes()
    head, meta, data = parts(raw)
    huge_meta, huge_data = list(head), list(head)
    huge_meta[4], huge_data[6] = 2**32 - 1, 2**64 - 1
    cases = [b"", raw[:3], raw[:v.HEAD.size - 1], raw[:v.HEAD.size], raw[:-1], raw + b"\0",
             v.HEAD.pack(*huge_meta) + meta + data, v.HEAD.pack(*huge_data) + meta + data]
    real_open, asked = open, []

    def spy(*args, **kw):
        f = real_open(*args, **kw)
        if args[1:2] == ("rb",):
            class Reader:
                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    f.close()

                def read(self, n):
                    asked.append(n)
                    return f.read(n)
            return Reader()
        return f
    for case in cases:
        path_of(box, a).write_bytes(case)
        monkeypatch.setattr(v, "open", spy, raising=False)
        for call in (box.get, box.info):
            with pytest.raises(v.Tampered):
                call(a)
        assert box.list() == [] and box.damaged() == [a]
        monkeypatch.undo()
    assert max(asked) <= v.HEAD.size


@pytest.mark.skipif(os.name == "nt", reason="needs links and pipes")
def test_a_link_or_pipe_in_place_of_a_file(box, tmp_path):
    a = box.put("row", b"data")
    real = tmp_path / "moved"
    path_of(box, a).rename(real)
    path_of(box, a).symlink_to(real)
    with pytest.raises(v.Tampered):
        box.get(a)
    path_of(box, a).unlink()
    os.mkfifo(path_of(box, a))  # opening it would hang for ever
    with pytest.raises(v.Tampered):
        box.get(a)


@pytest.mark.parametrize("bad", ["../key.json", "..", "", "/etc/passwd", "A" * 32, "a" * 31, "a" * 32 + "\n",
                                 "a" * 32 + "\0", "a" * 30 + "/.", "\u0661" * 32, None, 7, b"a" * 32])
def test_ids_cannot_be_paths(box, bad):
    for call in (box.get, box.info, lambda i: box.update(i, data=b"x")):
        with pytest.raises(v.NotFound) as e:
            call(bad)
        assert str(e.value) == "No such item"
    box.delete(bad)
    assert box.exists


@pytest.mark.parametrize("change", [
    {"memory_kib": 2**40}, {"memory_kib": 2**21}, {"memory_kib": 1}, {"memory_kib": "64"}, {"memory_kib": 64.0},
    {"iterations": 2**31}, {"iterations": 0}, {"iterations": True}, {"lanes": -1}, {"lanes": 2**24},
    {"salt": ""}, {"salt": "00" * 1000}, {"nonce": "zz"}, {"key": None}, {"version": 1}, {"version": 3}, {"key": "00" * 48}])
def test_altered_key_file_never_reaches_the_kdf(box, monkeypatch, change):
    path = box._folder / "key.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
    monkeypatch.setattr(v, "Argon2id", lambda **k: pytest.fail("the KDF ran"))
    with pytest.raises(v.Tampered):
        box.unlock(NAME, GOOD)


@pytest.mark.parametrize("raw", [b"", b"[]", b"{}", b"\xff\xfe", b"[" * 4000, b" " * 10_000_000, b"9" * 5000])
def test_garbage_key_file(box, raw):
    (box._folder / "key.json").write_bytes(raw)
    with pytest.raises(v.Tampered):
        box.unlock(NAME, GOOD)


def test_weakened_kdf_settings_do_not_unlock(tmp_path, clock):
    b = v.Vault(tmp_path / "w", v.KdfParams(2, 1, 128), clock)
    b.create(NAME, GOOD)
    b.lock()
    path = b._folder / "key.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "iterations": 1}))
    with pytest.raises(v.WrongPassword):
        b.unlock(NAME, GOOD)


# --- the account

def test_create_rules(tmp_path, box):
    fresh = v.Vault(tmp_path / "new", FAST)
    for bad in ("short", "x" * 9, "e\u0301" * 9, "x" * 2000, "secret-\ud800-password"):
        with pytest.raises(v.VaultError) as e:
            fresh.create(NAME, bad)
        assert bad not in str(e.value) and not fresh.exists
    with pytest.raises(v.VaultError):
        fresh.unlock(NAME, GOOD)
    with pytest.raises(v.VaultError):
        box.create(NAME, GOOD)


@pytest.mark.parametrize("bad", ["", "   ", "x" * 65, "SECRET\nname", "SECRET\0name", "SECRET\u200bname",
                                 "SECRET\ud800name"])
def test_usernames_that_are_refused(tmp_path, bad):
    fresh = v.Vault(tmp_path / "new", FAST)
    with pytest.raises(v.VaultError) as e:
        fresh.create(bad, GOOD)
    assert "SECRET" not in str(e.value) and not fresh.exists and fresh.owner is None


@pytest.mark.parametrize("name", ["x", "x" * 64, "\U0001f600" * 64])
def test_shortest_and_longest_username(tmp_path, clock, name):
    fresh = v.Vault(tmp_path / "new", FAST, clock)
    fresh.create(name, "x" * v.MIN_PASSWORD)
    fresh.lock()
    assert fresh.unlock(name, "x" * v.MIN_PASSWORD) == 0 and fresh.owner == name


def test_owner_is_the_spelling_typed_at_create_and_unknown_while_locked(tmp_path, clock):
    b = v.Vault(tmp_path / "n", FAST, clock)
    assert b.owner is None
    b.create("  Ren\u00e9e Stra\u00dfe ", GOOD)
    assert b.owner == "Ren\u00e9e Stra\u00dfe"
    b.lock()
    assert b.owner is None
    for typed in ("ren\u00e9e stra\u00dfe", "RENE\u0301E STRASSE", "\tRen\u00e9e Stra\u00dfe\n"):
        assert b.unlock(typed, GOOD) == 0 and b.owner == "Ren\u00e9e Stra\u00dfe"
        b.lock()


def test_a_wrong_username_looks_exactly_like_a_wrong_password(box, clock):
    seen = []
    for name, password in ((NAME, WRONG), ("Someone Else", GOOD), ("", GOOD), ("x" * 5000, GOOD), ("\ud800", GOOD)):
        with pytest.raises(v.WrongPassword) as e:
            box.unlock(name, password)
        seen.append((type(e.value), str(e.value), (box._folder / "attempts.json").read_text()))
        assert box.unlock(NAME, GOOD) == 1
    assert len(set(seen)) == 1 and seen[0][1] == "Wrong username or password"


def test_name_and_password_cannot_be_split_elsewhere(tmp_path, clock):
    b = v.Vault(tmp_path / "n", FAST, clock)
    b.create("ab", "cdefghijklmn")
    for name, password in (("a", "bcdefghijklmn"), ("abc", "defghijklmn")):
        with pytest.raises(v.WrongPassword):
            b.unlock(name, password)


def test_the_username_is_in_no_file_and_its_length_does_not_show(tmp_path, clock):
    sizes = set()
    for i, name in enumerate(("Zebediah", "Zebediah Quillfeather-Montgomery")):
        b = v.Vault(tmp_path / str(i), FAST, clock)
        b.create(name, GOOD)
        b.put("row", b"x")
        b.change_password(GOOD, "another good one")
        b.lock()
        everything = b"".join(p.read_bytes() for p in b._folder.rglob("*") if p.is_file()).lower()
        for form in (b"zebediah", b"zebediah".hex().encode()):
            assert form not in everything
        sizes.add((b._folder / "key.json").stat().st_size)
    assert len(sizes) == 1


# --- changing the password

NEW = "a brand new secret"


def test_change_password_keeps_everything_else(box, clock):
    a, key, before = box.put("document", b"alpha", {"n": 1}), box.derive_key("audit"), box.owner
    raw, old = path_of(box, a).read_bytes(), json.loads((box._folder / "key.json").read_text())
    box.change_password(GOOD, NEW)
    assert box.unlocked and box.get(a) == b"alpha" and path_of(box, a).read_bytes() == raw
    new = json.loads((box._folder / "key.json").read_text())
    assert all(old[k] != new[k] for k in ("salt", "nonce", "key")) and old.keys() == new.keys()
    box = v.Vault(box._folder, FAST, clock)
    assert isinstance(guess(box, GOOD), v.WrongPassword)
    assert box.unlock(NAME, NEW) == 1
    assert box.get(a) == b"alpha" and box.derive_key("audit") == key and box.owner == before


def test_an_older_copy_of_the_key_file_still_opens_with_the_older_password(box):
    a, copy = box.put("row", b"data"), (box._folder / "key.json").read_bytes()
    box.change_password(GOOD, NEW)
    box.lock()
    (box._folder / "key.json").write_bytes(copy)
    assert box.unlock(NAME, GOOD) == 0 and box.get(a) == b"data"


def test_change_password_counts_guesses_together_with_unlock(box, clock):
    def change(current):
        with pytest.raises(v.VaultError) as e:
            box.change_password(current, NEW)
        return e.value
    assert isinstance(change(WRONG), v.WrongPassword) and isinstance(guess(box), v.WrongPassword)
    assert isinstance(change(WRONG), v.WrongPassword) and box.unlocked
    assert change(GOOD).wait_s == guess(box, GOOD).wait_s == 2  # the right one has to wait as well
    clock.now += 2
    box.change_password(GOOD, NEW)
    assert box.unlock(NAME, NEW) == 0


@pytest.mark.parametrize("bad", ["", "x" * 9, "x" * 2000, "secret-\ud800-password"])
def test_a_new_password_that_does_not_fit_changes_nothing(box, bad):
    before = (box._folder / "key.json").read_bytes()
    with pytest.raises(v.VaultError) as e:
        box.change_password(GOOD, bad)
    assert not isinstance(e.value, v.WrongPassword) and "secret" not in str(e.value)
    assert (box._folder / "key.json").read_bytes() == before and box.unlock(NAME, GOOD) == 0


def test_change_password_needs_an_open_vault(box):
    box.lock()
    with pytest.raises(v.Locked):
        box.change_password(GOOD, NEW)
    assert box.unlock(NAME, GOOD) == 0


@pytest.mark.parametrize("problem", [KeyboardInterrupt(), OSError(28, "No space left on device", "SECRET-PATH")])
@pytest.mark.parametrize("step,works", [("write", GOOD), ("replace", GOOD), ("after", NEW)])
def test_an_interrupted_change_leaves_a_key_file_that_opens(box, clock, monkeypatch, problem, step, works):
    a, real = box.put("row", b"data"), os.replace

    def replace(src, dst):
        if Path(dst).name != "key.json":
            return real(src, dst)
        if step == "write":  # cut off while the new file is being written
            Path(src).write_bytes(Path(src).read_bytes()[:50])
        if step == "after":
            real(src, dst)
        raise problem
    monkeypatch.setattr(v.os, "replace", replace)
    with pytest.raises((v.VaultError, KeyboardInterrupt)) as e:
        box.change_password(GOOD, NEW)
    assert "SECRET" not in str(e.value)
    monkeypatch.undo()
    box = v.Vault(box._folder, FAST, clock)
    assert box.unlock(NAME, works) == 0 and box.get(a) == b"data"


# --- more about creating

def test_a_second_vault_never_overwrites_the_first(tmp_path):
    made = []

    def make():
        try:
            v.Vault(tmp_path / "race", FAST).create(NAME, GOOD)
            made.append(1)
        except v.VaultError:
            pass
    threads = [threading.Thread(target=make) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(made) == 1


def test_no_new_key_over_existing_objects(box):
    box.put("row", b"x")
    box.lock()
    (box._folder / "key.json").unlink()
    with pytest.raises(v.VaultError, match="key file is missing"):
        box.create(NAME, GOOD)


def test_same_password_typed_with_other_accent_form(tmp_path):
    b = v.Vault(tmp_path / "n", FAST)
    b.create(NAME, "caf\u00e9 caf\u00e9 caf\u00e9")
    b.lock()
    assert b.unlock(NAME, "cafe\u0301 cafe\u0301 cafe\u0301") == 0


# --- guessing

def guess(box, password=WRONG):
    with pytest.raises(v.VaultError) as e:
        box.unlock(NAME, password)
    return e.value


def test_wrong_guesses_wait_longer_and_survive_a_restart(box, clock):
    box.lock()
    waits = []
    for _ in range(14):
        assert isinstance(guess(box), v.WrongPassword)
        box = v.Vault(box._folder, FAST, clock)  # a restart
        blocked = guess(box, GOOD) if len(waits) >= 2 else None
        waits.append(blocked.wait_s if blocked else 0)
        clock.now += waits[-1]
    assert waits[:6] == [0, 0, 2, 4, 8, 16] and max(waits) == waits[-1] == v.MAX_WAIT_S
    assert box.unlock(NAME, GOOD) == 14
    assert box.unlock(NAME, GOOD) == 0


def test_a_blocked_guess_does_not_run_the_kdf_or_count(box, clock, monkeypatch):
    for _ in range(3):
        guess(box)
    monkeypatch.setattr(v, "Argon2id", lambda **k: pytest.fail("the KDF ran"))
    assert guess(box, GOOD).wait_s == guess(box, GOOD).wait_s == 2


def test_parallel_guesses_are_all_counted(box):
    kinds = []
    threads = [threading.Thread(target=lambda: kinds.append(type(guess_quietly(box)))) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert kinds.count(v.WrongPassword) == 3 and kinds.count(v.TooManyAttempts) == 17


def guess_quietly(box):
    try:
        box.unlock(NAME, WRONG)
    except v.VaultError as e:
        return e


def test_a_guess_is_counted_before_it_is_checked(box, monkeypatch):
    def killed(**k):
        raise KeyboardInterrupt
    monkeypatch.setattr(v, "Argon2id", killed)
    with pytest.raises(KeyboardInterrupt):
        box.unlock(NAME, WRONG)
    monkeypatch.undo()
    assert box.unlock(NAME, GOOD) == 1


@pytest.mark.parametrize("raw", ["", "{}", '{"failed": -5, "last": 0}', '{"failed": 1, "last": NaN}',
                                 '{"failed": 1e999, "last": 0}', '{"failed": 0, "last": 1' + "0" * 400 + "}"])
def test_damaged_counter_means_the_longest_wait_then_works(box, clock, raw):
    (box._folder / "attempts.json").write_text(raw)
    assert guess(box, GOOD).wait_s == v.MAX_WAIT_S
    clock.now += v.MAX_WAIT_S
    box.unlock(NAME, GOOD)


def test_clock_set_back_does_not_lock_the_owner_out(box, clock):
    for _ in range(3):
        guess(box)
    clock.now -= 1_000_000
    assert guess(box, GOOD).wait_s == 2
    clock.now += 2
    assert box.unlock(NAME, GOOD) == 3


# --- locking and threads

def test_locked_vault_does_nothing(box):
    a = box.put("row", b"x")
    master = box._master
    box.lock()
    box.lock()
    assert not box.unlocked and master == bytes(32)
    for call in (lambda: box.get(a), lambda: box.info(a), box.list, lambda: box.put("row", b""),
                 lambda: box.update(a, data=b""), lambda: box.delete(a), lambda: box.derive_key("k")):
        with pytest.raises(v.Locked):
            call()


def test_failed_unlock_keeps_an_open_vault_open(box):
    guess(box)
    assert box.unlocked and box.put("row", b"x")


def test_lock_waits_for_a_running_write(box, monkeypatch):
    writing, go = threading.Event(), threading.Event()
    real = v.write_atomic

    def slow(*a, **k):
        writing.set()
        go.wait(5)
        real(*a, **k)
    monkeypatch.setattr(v, "write_atomic", slow)
    ids = []
    put = threading.Thread(target=lambda: ids.append(box.put("row", b"data")))
    put.start()
    writing.wait(5)
    lock = threading.Thread(target=box.lock)
    lock.start()
    time.sleep(0.05)
    assert box.unlocked and lock.is_alive()
    go.set()
    put.join()
    lock.join()
    monkeypatch.undo()
    assert not box.unlocked
    box.unlock(NAME, GOOD)
    assert box.get(ids[0]) == b"data"


def test_many_threads_with_locks_in_between(box):
    shared = box.put("row", b"0" * 1000, {})
    wrong, done = [], threading.Event()

    def work(n):
        for i in range(25):
            try:
                a = box.put("row", bytes([n]) * 1000, {"n": n})
                box.update(shared, data=bytes([n]) * 1000, meta={f"t{n}": i})
                if box.get(a) != bytes([n]) * 1000 or len(set(box.get(shared))) != 1:
                    wrong.append("mixed data")
                box.list()
            except v.Locked:
                pass
            except Exception as e:  # noqa: BLE001
                wrong.append(repr(e))

    def flap():
        while not done.is_set():
            box.lock()
            box.unlock(NAME, GOOD)
            time.sleep(0.005)
    workers = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    flapper = threading.Thread(target=flap)
    [t.start() for t in (*workers, flapper)]
    [t.join() for t in workers]
    done.set()
    flapper.join()
    assert wrong == []
    assert all(box.get(i["id"]) for i in box.list())


def test_concurrent_updates_lose_nothing(box):
    a = box.put("row", b"x")
    threads = [threading.Thread(target=box.update, args=(a,), kwargs={"meta": {str(n): n}}) for n in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert {str(n) for n in range(20)} <= box.info(a).keys()


def test_failed_write_keeps_the_old_version_and_hides_the_path(box, monkeypatch):
    a = box.put("row", b"old")

    def full(src, dst):
        raise OSError(28, "No space left on device", str(dst))
    monkeypatch.setattr(v.os, "replace", full)
    with pytest.raises(v.VaultError) as e:
        box.update(a, data=b"new")
    assert str(box._folder) not in str(e.value) and a not in str(e.value)
    monkeypatch.undo()
    assert box.get(a) == b"old" and not list(box._folder.rglob(".tmp-*"))


def test_info_and_list_do_not_touch_the_data(box):
    a = box.put("row", b"data", {"n": 1})
    raw = path_of(box, a).read_bytes()
    path_of(box, a).write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    assert box.info(a)["n"] == 1 and len(box.list()) == 1  # not opened, so not noticed yet
    with pytest.raises(v.Tampered):
        box.get(a)


def test_bad_meta_and_oversized_data(box, monkeypatch):
    for meta in ({"x": b"bytes"}, {"x": float("nan")}, {"x": "y" * v.MAX_META}, {"id": "z"}):
        with pytest.raises(v.VaultError):
            box.put("row", b"", meta)
    monkeypatch.setattr(v, "MAX_DATA", 3)
    with pytest.raises(v.VaultError):
        box.put("row", b"four")
    assert box.list() == []


def test_header_layout_is_fixed():
    assert v.HEAD.size == struct.calcsize(">4s12s48s12sI12sQ16s") == 116


# --- one damaged object must not take the rest down

def spoil(box, obj_id, where):
    raw = bytearray(path_of(box, obj_id).read_bytes())
    raw[where] ^= 1
    path_of(box, obj_id).write_bytes(raw)


@pytest.mark.parametrize("where", [0, 20, 110, v.HEAD.size, -1])  # magic, key, data tag, meta, data
def test_one_flipped_byte_costs_one_object(box, clock, where):
    good, bad = box.put("message", b"good"), box.put("message", b"bad")
    box.lock()
    spoil(box, bad, where)
    box = v.Vault(box._folder, FAST, clock)
    assert box.unlock(NAME, GOOD) == 0
    assert good in [i["id"] for i in box.list()]  # before anything has looked for damage
    assert box.damaged() == [bad]
    assert [i["id"] for i in box.list()] == [good] and box.get(good) == b"good"
    with pytest.raises(v.Tampered):
        box.get(bad)
    box.put("message", b"more")
    box.delete(bad)
    assert box.damaged() == [] and len(box.list()) == 2


def test_reading_a_damaged_object_takes_it_off_the_list(box):
    a = box.put("message", b"data")
    spoil(box, a, -1)
    with pytest.raises(v.Tampered):
        box.get(a)
    assert box.list() == [] and box.damaged() == [a]
    spoil(box, a, -1)  # the right byte again, as after restoring a backup
    assert box.damaged() == [] and len(box.list()) == 1


def test_damaged_notices_later_changes_but_does_not_reread_the_rest(box, monkeypatch):
    ids = [box.put("row", b"data") for _ in range(3)]
    assert box.damaged() == []
    old = path_of(box, ids[1]).stat()
    spoil(box, ids[1], -1)
    os.utime(path_of(box, ids[1]), ns=(old.st_atime_ns, old.st_mtime_ns))  # hiding the change
    real, read = box.get, []
    monkeypatch.setattr(box, "get", lambda i: read.append(i) or real(i))
    assert box.damaged() == [ids[1]] and read == [ids[1]]


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="POSIX modes")
def test_unreadable_file_or_folder_in_its_place(box):
    a, b, good = box.put("row", b"a"), box.put("row", b"b"), box.put("row", b"c")
    path_of(box, a).chmod(0)
    path_of(box, b).unlink()
    (path_of(box, b) / "inside").mkdir(parents=True)
    assert box.damaged() == sorted([a, b]) and [i["id"] for i in box.list()] == [good]
    box.delete(a)
    box.delete(b)
    assert box.damaged() == []


def test_a_passing_problem_is_not_damage(box, monkeypatch):
    """Otherwise "delete damaged" would delete healthy objects because too many files were open."""
    box.put("row", b"a")

    def busy(*a, **k):
        raise OSError(24, "Too many open files")
    monkeypatch.setattr(v, "open", busy, raising=False)
    with pytest.raises(v.VaultError) as e:
        box.damaged()
    assert not isinstance(e.value, v.Tampered)
    monkeypatch.undo()
    assert box.damaged() == []
