"""The SQLite index: one row per document, one per chunk, and a version that changes on every write."""
import sqlite3
import uuid
from contextlib import closing

from .config import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    doc TEXT PRIMARY KEY, sha256 TEXT NOT NULL, chunking TEXT NOT NULL, pages INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, doc TEXT NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def connect():
    """Use as `with connect() as con:`. The file is closed afterwards (Windows needs that)."""
    con = sqlite3.connect(db_path(), timeout=30)
    con.executescript(SCHEMA)
    return closing(con)


def bump(con: sqlite3.Connection) -> None:
    """Call inside a write transaction so a running process notices the change."""
    con.execute("INSERT OR REPLACE INTO meta VALUES ('version', ?)", (uuid.uuid4().hex,))


def version(con: sqlite3.Connection) -> str:
    row = con.execute("SELECT value FROM meta WHERE key='version'").fetchone()
    return row[0] if row else ""


def remove_doc(con: sqlite3.Connection, doc: str) -> None:
    con.execute("DELETE FROM chunks WHERE doc=?", (doc,))
    con.execute("DELETE FROM docs WHERE doc=?", (doc,))
