"""Settings come from hub/.env (the real environment wins) and are checked before anything starts."""
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from dotenv import dotenv_values

HUB_ROOT = Path(__file__).resolve().parent.parent
ROOT = HUB_ROOT.parent
SLOTS = ("PRIMARY", "FALLBACK", "CHECKER")
DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"

if str(ROOT / "shared") not in sys.path:
    sys.path.append(str(ROOT / "shared"))  # kcommon: the hub follows the same rules and columns as the subsystems


class ConfigError(Exception):
    """A setting is unusable. The message names the setting, never its value."""


@dataclass(frozen=True)
class Subsystem:
    name: str
    label: str
    folder: str
    module: str
    own_files: tuple[str, ...]  # where standalone use keeps settings and documents: hidden from it here
    job_timeout_s: float  # generous: a local model on a laptop is slow, and one job can ask it several times


SUBSYSTEMS = (
    Subsystem("guidelines", "Document Q&A", "task-1-guidelines-bot", "guidelines_bot.spoke",
              (".env", "data", "docs"), 900),
    Subsystem("extraction", "Extraction", "task-2-file-extraction", "file_extraction.spoke",
              (".env", "data", "inbox"), 1800),
    Subsystem("reports", "Report drafter", "task-3-report-drafter", "report_drafter.spoke",
              (".env", "data"), 1800),
    Subsystem("research", "Prospect research", "task-4-prospect-research", "prospect_research.spoke",
              (".env", "data"), 1800),
)


@dataclass(frozen=True)
class Model:
    base_url: str
    name: str
    api_key: str = field(repr=False)


@dataclass(frozen=True)
class Config:
    home: Path
    port: int
    idle_lock_minutes: int
    research_internet: bool
    model_name: str
    models: dict[str, Model]  # by slot, configured ones only
    allow_no_sandbox: bool
    spoke_env: dict[str, str]  # passed on to every subsystem, next to the relay addresses

    @property
    def vault_dir(self) -> Path:
        return self.home / "vault"


def claim(home: Path) -> int:
    """Take HUB_HOME for this process and return the open lock file. The system frees it however we end."""
    try:
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(home / "hub.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError as e:
        raise ConfigError(f"HUB_HOME cannot be used ({type(e).__name__})") from None
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise ConfigError("Another hub is already running with this HUB_HOME") from None
    return fd


def _switch(values: Mapping[str, str], name: str) -> bool:
    raw = values.get(name) or "0"
    if raw not in ("0", "1"):
        raise ConfigError(f"{name} must be 0 or 1")
    return raw == "1"


def _whole(values: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = values.get(name) or str(default)
    try:
        number = int(raw)
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise ConfigError(f"{name} must be a whole number from {low} to {high}")
    return number


def load(env: Optional[Mapping[str, str]] = None) -> Config:
    """Read the settings, or use exactly `env` when it is given (tests and the demo)."""
    from kcommon.llm import local_problem  # slow to import, and only needed here
    if env is None:
        env = {**dotenv_values(HUB_ROOT / ".env"), **os.environ}
    values = {k: (v or "").strip() for k, v in env.items()}
    models, spoke_env = {}, {}
    for slot in SLOTS:
        url, model = values.get(f"{slot}_BASE_URL") or DEFAULT_BASE_URL, values.get(f"{slot}_MODEL", "")
        problem = local_problem(url, model)
        if problem:
            raise ConfigError(f"The {slot} model setting is refused: {problem}")
        if model:
            models[slot] = Model(url.rstrip("/"), model, values.get(f"{slot}_API_KEY") or "none")
    if values.get("MAX_OUTPUT_TOKENS"):
        spoke_env["MAX_OUTPUT_TOKENS"] = str(_whole(values, "MAX_OUTPUT_TOKENS", 4000, 1, 1_000_000))
    if values.get("CONTACT"):
        spoke_env["CONTACT"] = values["CONTACT"]
    return Config(
        home=Path(values.get("HUB_HOME") or "~/.sign-off-system").expanduser().resolve(),
        port=_whole(values, "HUB_PORT", 8765, 1, 65535),
        idle_lock_minutes=_whole(values, "IDLE_LOCK_MINUTES", 15, 1, 1440),
        research_internet=_switch(values, "RESEARCH_ALLOW_INTERNET"),
        model_name=values.get("PRIMARY_MODEL", ""), models=models,
        allow_no_sandbox=_switch(values, "ALLOW_NO_SANDBOX"), spoke_env=spoke_env)
