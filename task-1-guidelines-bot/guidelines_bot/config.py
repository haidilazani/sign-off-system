"""Task settings, read when used so that .env (or a test) is always what counts."""
import sys
from pathlib import Path

from kcommon.settings import TASK_ROOT, SettingsError, data_dir, get, get_float, get_int

NOT_FOUND = "Not found in these documents"


def docs_dir() -> Path:
    return Path(get("DOCS_DIR", str(TASK_ROOT / "docs")))


def db_path() -> Path:
    return data_dir() / "chunks.db"


def chunking() -> tuple[int, int]:
    size, overlap = get_int("CHUNK_WORDS", 220), get_int("CHUNK_OVERLAP", 40)
    if size < 1 or not 0 <= overlap < size:
        raise SettingsError("CHUNK_WORDS must be above 0 and CHUNK_OVERLAP from 0 to less than CHUNK_WORDS")
    return size, overlap


def top_k() -> int:
    return max(get_int("TOP_K", 5), 1)


def min_overlap() -> float:
    return get_float("MIN_OVERLAP", 0.4)


def safe_console() -> None:
    """Some Windows consoles cannot print symbols found in PDFs; replace them rather than crash."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
