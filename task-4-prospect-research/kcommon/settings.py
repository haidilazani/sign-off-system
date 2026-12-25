"""Settings come from the task folder's .env, so no key ever lives in code."""
import os
from pathlib import Path

from dotenv import load_dotenv

TASK_ROOT = Path(__file__).resolve().parent.parent
if not os.getenv("KCOMMON_NO_DOTENV"):  # set by the hub, so a subsystem sees only what the hub passes
    load_dotenv(TASK_ROOT / ".env")  # real environment variables win over .env


class SettingsError(RuntimeError):
    """A setting is missing or malformed. The message says which one, never its value."""


def get(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


def get_int(name: str, default: int) -> int:
    raw = get(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        raise SettingsError(f"{name} in .env must be a whole number") from None


def get_float(name: str, default: float) -> float:
    raw = get(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        raise SettingsError(f"{name} in .env must be a number") from None


def data_dir() -> Path:
    """Run-time files (usage log, tables, databases). Git-ignored."""
    path = Path(get("DATA_DIR", str(TASK_ROOT / "data")))
    path.mkdir(parents=True, exist_ok=True)
    return path
