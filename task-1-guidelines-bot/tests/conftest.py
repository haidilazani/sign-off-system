import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from guidelines_bot import ingest, make_samples  # noqa: E402
from kcommon import llm  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Own data and docs folders, fake model settings, and no network whatever .env holds."""
    values = {"DATA_DIR": tmp_path / "data", "DOCS_DIR": tmp_path / "docs",
              "PRIMARY_BASE_URL": "http://127.0.0.1:1/v1", "PRIMARY_MODEL": "model-a", "PRIMARY_API_KEY": "k",
              "FALLBACK_BASE_URL": "", "FALLBACK_MODEL": "", "CHUNK_WORDS": "", "CHUNK_OVERLAP": "",
              "TOP_K": "", "MIN_OVERLAP": "", "MAX_OUTPUT_TOKENS": ""}
    for name, value in values.items():
        monkeypatch.setenv(name, str(value))

    def no_model(*args):
        raise AssertionError("a test called the model without scripting it")

    monkeypatch.setattr(llm, "transport", no_model)
    monkeypatch.setattr(llm, "sleep", lambda s: None)
    (tmp_path / "docs").mkdir()
    return tmp_path


@pytest.fixture
def samples(isolated):
    make_samples.make(isolated / "docs")
    ingest.ingest_all()
    return isolated / "docs"


@pytest.fixture
def script(monkeypatch):
    """Make the model reply with fixed text (or call a function of the prompt)."""
    calls = []

    def use(reply):
        def transport(p, system, user, max_tokens, json_mode):
            calls.append(user)
            text = reply(user) if callable(reply) else reply
            return llm.Reply(text, p.slot.lower(), p.model, prompt_tokens=100, completion_tokens=10, latency_s=0.5)

        monkeypatch.setattr(llm, "transport", transport)
        return calls

    return use
