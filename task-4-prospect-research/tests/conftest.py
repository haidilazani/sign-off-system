"""No real network, keys or .env: settings are pinned and the model is scripted."""
import pytest

from kcommon import llm
from prospect_research.fetch import Fetcher

from .site_server import Server


@pytest.fixture(autouse=True)
def pinned_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LOCAL_TABLE_DIR", str(tmp_path))
    for slot in ("PRIMARY", "FALLBACK", "CHECKER"):
        monkeypatch.setenv(f"{slot}_BASE_URL", "http://127.0.0.1:1/v1")
        monkeypatch.setenv(f"{slot}_MODEL", "scripted")

    def no_model(*args):
        raise AssertionError("this test did not expect a model call")

    monkeypatch.setattr(llm, "transport", no_model)
    monkeypatch.setattr(llm, "sleep", lambda s: None)


@pytest.fixture
def serve():
    servers = []

    def start(folder=None, routes=None):
        servers.append(Server(folder, routes))
        return servers[-1]

    yield start
    for s in servers:
        s.close()


@pytest.fixture
def fetcher():
    return Fetcher(delay=0, allow_private=True, sleep=lambda s: None)
