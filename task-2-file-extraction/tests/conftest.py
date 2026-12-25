import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from file_extraction import pipeline, sources, watch  # noqa: E402
from kcommon import llm  # noqa: E402
from kcommon.records import COLUMNS, EXTRACTIONS_TABLE  # noqa: E402
from kcommon.tables import open_table  # noqa: E402

SAMPLES = ROOT / "samples"
EXPECTED = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))


def answer_for(user: str) -> str:
    """A scripted model: the correct reading of whichever sample is in the prompt."""
    exp = next(e for e in EXPECTED.values() if e["project_name"] and e["project_name"] in user)
    return json.dumps({k: exp[k] for k in ("project_name", "report_date", "doc_type", "values")} | {"unsure": False})


class World:
    """An inbox, a table, the messages sent and a scripted model, all in a temporary folder."""

    def __init__(self, tmp: Path):
        self.inbox, self.tmp = tmp / "inbox", tmp
        self.inbox.mkdir()
        self.messages, self.model_calls, self.reply = [], 0, answer_for

    def drop(self, *names: str):
        for n in names:
            (self.inbox / n).write_bytes((SAMPLES / n).read_bytes())

    def table(self):
        return open_table(EXTRACTIONS_TABLE, COLUMNS)

    def rows(self):
        return {r["file_name"]: r for r in self.table().rows()}

    def once(self) -> int:
        return watch.main(["--once"])

    def transport(self, p, system, user, max_tokens, json_mode):
        self.model_calls += 1
        return llm.Reply(self.reply(user), p.slot.lower(), p.model, 10, 5)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    for name in ("POLL_SECONDS", "MAX_OUTPUT_TOKENS", "FALLBACK_BASE_URL", "FALLBACK_MODEL"):
        monkeypatch.setenv(name, "")
    for name, value in {"DATA_DIR": tmp_path / "data", "LOCAL_TABLE_DIR": tmp_path / "data", "INBOX_DIR": w.inbox,
                        "PRIMARY_BASE_URL": "http://127.0.0.1:1/v1", "PRIMARY_MODEL": "scripted"}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.setattr(sources, "SETTLE_S", 0)
    monkeypatch.setattr(llm, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "transport", w.transport)
    for module in (pipeline, watch):
        monkeypatch.setattr(module, "notify", w.messages.append)
    return w
