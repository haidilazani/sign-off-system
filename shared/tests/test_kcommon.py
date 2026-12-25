import json
import os
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from openai import RateLimitError
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kcommon import llm, numbers, records, tables, usage  # noqa: E402
from kcommon.notify import notify  # noqa: E402


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for s in ("PRIMARY", "FALLBACK"):
        monkeypatch.setenv(f"{s}_BASE_URL", "http://127.0.0.1:1/v1")
        monkeypatch.setenv(f"{s}_MODEL", s.lower() + "-m")
    monkeypatch.setattr(llm, "sleep", lambda s: None)


def limited(retry_after):
    e = RateLimitError.__new__(RateLimitError)  # its constructor differs between openai versions
    e.status_code, e.response = 429, SimpleNamespace(headers={"retry-after": retry_after})
    return e


def test_falls_back_and_logs_failures(monkeypatch):
    calls = []

    def t(p, *a):
        calls.append(p.slot)
        if p.slot == "PRIMARY":
            raise limited("1")
        return llm.Reply("hi", "fallback", p.model, 3, 4)
    monkeypatch.setattr(llm, "transport", t)
    assert llm.chat("s", "u", label="t").text == "hi"
    assert calls == ["PRIMARY"] * 3 + ["FALLBACK"]
    assert [v[:2] for v in usage.totals().values()] == [[3, 3], [1, 0]]


def test_daily_quota_moves_on_at_once(monkeypatch):
    calls = []

    def t(p, *a):
        calls.append(p.slot)
        if p.slot == "PRIMARY":
            raise limited("3600")
        return llm.Reply("hi", "fallback", p.model)
    monkeypatch.setattr(llm, "transport", t)
    llm.chat("s", "u", label="t")
    assert calls == ["PRIMARY", "FALLBACK"]


@pytest.mark.parametrize("reply", [("", "stop"), ("half an ans", "length")])
def test_empty_or_cut_off_is_an_error(monkeypatch, reply):
    monkeypatch.setattr(llm, "transport", lambda p, *a: llm.Reply(reply[0], "p", "m", finish_reason=reply[1]))
    with pytest.raises(llm.LLMError, match="MAX_OUTPUT_TOKENS"):
        llm.chat("s", "u", label="t")


class S(BaseModel):
    a: int


def test_chat_json_repairs_once(monkeypatch):
    replies = iter(["nope", '```json\n{"a": 1}\n``` hope that helps'])
    monkeypatch.setattr(llm, "transport", lambda p, *a: llm.Reply(next(replies), "p", "m"))
    assert llm.chat_json("s", "u", S, label="t").a == 1
    monkeypatch.setattr(llm, "transport", lambda p, *a: llm.Reply('{"a": "x"}', "p", "m"))
    with pytest.raises(llm.LLMError):
        llm.chat_json("s", "u", S, label="t")


def test_numbers():
    vals = lambda s: [str(n.value) for n in numbers.find_numbers(s)]
    assert vals("1,200 kPa at BH3, 75.0mm, 10-20 m, -3.5 C, C30, 2026-01-08.") == \
        ["1200", "75.0", "10", "20", "-3.5", "2026", "1", "8"]
    assert numbers.to_number("1,200") == Decimal("1200.0")
    for bad in ("", "about 5", "5 to 6"):
        with pytest.raises(ValueError):
            numbers.to_number(bad)
    assert numbers.same_unit("m²", "m2") and not numbers.same_unit("MPa", "mPa")


def test_local_table(tmp_path):
    t = tables.open_table("x", ["k", "v"])
    t.append({"k": "a", "v": '=1, "q"\nline'})
    t.append({"k": "b"})
    assert t.update("k", "b", {"v": "2"}) and not t.update("k", "zz", {"v": "2"})
    assert t.rows() == [{"k": "a", "v": '=1, "q"\nline'}, {"k": "b", "v": "2"}]
    with pytest.raises(ValueError):
        t.append({"nope": "1"})


def test_record_round_trip():
    kv = records.KeyValue(name="Bearing | cap", value="75.0", unit="kPa")
    rec = records.row_to_record({"project_name": "P", "report_date": "d", "doc_type": "x", "value_1": kv.pack()})
    assert rec.values[0].value == "75.0" and rec.values[0].name == "Bearing / cap"


def test_unexpected_provider_reply_falls_back(monkeypatch):
    def t(p, *a):
        if p.slot == "PRIMARY":
            raise AttributeError("str has no attribute choices")
        return llm.Reply("hi", "fallback", p.model)
    monkeypatch.setattr(llm, "transport", t)
    assert llm.chat("s", "u", label="t").provider == "fallback"


def test_bad_json_is_its_own_error(monkeypatch):
    monkeypatch.setattr(llm, "transport", lambda p, *a: llm.Reply("{}", "p", "m"))
    with pytest.raises(llm.BadReplyError):
        llm.chat_json("s", "u", S, label="t")


def test_local_table_defuses_formulas(tmp_path):
    t = tables.open_table("f", ["k"])
    cells = ["=1+1", "'=1+1", "-3.5", "'quoted'", "plain", "@x"]
    for c in cells:
        t.append({"k": c})
    assert [r["k"] for r in t.rows()] == cells
    assert "\n=" not in t.path.read_text(encoding="utf-8")


SPOKE = """
import os, sys
from kcommon.llm import LLMError
from kcommon.settings import SettingsError
from kcommon.spoke import JobError, serve

def fail(data):
    raise {"job": JobError("no text"), "later": JobError("busy", retry=True), "llm": LLMError("model down"),
           "settings": SettingsError("X is wrong"), "bug": ValueError("SECRET words")}[data["kind"]]

def noisy(data):
    print("stray print")
    os.write(1, b"stray write")
    return data

def reach_out(data):
    import socket
    socket.create_connection(("192.0.2.1", 80), timeout=1)

sys.exit(serve("test", {"echo": noisy, "fail": fail, "big": lambda d: {"x": "x" * (64 << 20)}, "out": reach_out}))
"""


def talk(tmp_path, *lines):
    """(exit code, replies, stderr) of a real subsystem process that was sent these lines."""
    (tmp_path / "sub.py").write_text(SPOKE, encoding="utf-8")
    text = "".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines)
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, str(tmp_path / "sub.py")], input=text.encode(), capture_output=True,
                       env=env, timeout=60)
    return p.returncode, [json.loads(line) for line in p.stdout.split(b"\n") if line], p.stderr.decode()


def test_spoke_answers_and_stray_output_stays_out_of_the_protocol(tmp_path):
    data = {"text": "m\u00b2 line\nbreak"}
    code, replies, err = talk(tmp_path, {"id": "p", "op": "ping"}, {"id": "e", "op": "echo", "data": data})
    assert code == 0 and "stray print" in err and "stray write" in err
    assert replies == [{"ready": "test", "ops": ["echo", "fail", "big", "out"]}, {"id": "p", "ok": True, "data": {}},
                       {"id": "e", "ok": True, "data": data}]


def test_spoke_replaces_characters_utf8_cannot_carry(tmp_path):
    _, replies, _ = talk(tmp_path, {"id": "e", "op": "echo", "data": {"text": "a\ud800b"}})
    assert replies[1]["data"] == {"text": "a?b"}


@pytest.mark.parametrize("kind,error,retry", [
    ("job", "no text", False), ("later", "busy", True), ("llm", "model down", True),
    ("settings", "X is wrong", False), ("bug", "Unexpected problem (ValueError)", False)])
def test_spoke_failures_are_safe_to_show_and_do_not_end_it(tmp_path, kind, error, retry):
    code, replies, err = talk(tmp_path, {"id": "a", "op": "fail", "data": {"kind": kind}}, {"id": "b", "op": "ping"})
    assert replies[1] == {"id": "a", "ok": False, "error": error, "retry": retry}
    assert code == 0 and replies[2]["ok"] and "SECRET" not in err


def test_spoke_survives_bad_requests_and_refuses_the_network(tmp_path):
    _, replies, _ = talk(tmp_path, "not json", "[]", {"id": "x"}, {"id": "y", "op": "nope"}, {"id": "o", "op": "out"},
                         {"id": "z", "op": "big"}, {"id": "p", "op": "ping"})
    assert [(r["id"], r["ok"]) for r in replies[1:]] == [
        (None, False), (None, False), ("x", False), ("y", False), ("o", False), ("z", False), ("p", True)]
    assert "NetworkBlocked" in replies[5]["error"] and "too large" in replies[6]["error"]


def test_dotenv_is_skipped_for_a_subsystem(tmp_path):
    shutil.copytree(Path(llm.__file__).parent, tmp_path / "kcommon")
    (tmp_path / ".env").write_text("FROM_FILE=yes", encoding="utf-8")
    for flag, seen in (("", "yes"), ("1", "")):
        p = subprocess.run([sys.executable, "-c", "from kcommon.settings import get; print(get('FROM_FILE'))"],
                           cwd=tmp_path, env={**os.environ, "KCOMMON_NO_DOTENV": flag}, capture_output=True, text=True)
        assert p.stdout.strip() == seen


def test_notify_only_prints(capsys):
    notify("5 m\u00b2")
    assert capsys.readouterr().out == "[notify] 5 m\u00b2\n"
