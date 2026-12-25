"""Keyword search (BM25) over the chunks. No embeddings, so there is nothing to download."""
import re
from dataclasses import dataclass

import snowballstemmer
from rank_bm25 import BM25Okapi

from . import store
from .config import db_path, top_k

STOPWORDS = frozenset(
    """a an the and or of to in on for with by from at as is are was were be been being am it its this
    that these those what which who whom how why when where do does did doing done has have had having
    can could should would may might must shall will not no than then there their they them he she i
    we you your our about into over under between per any all each other such only also if else much
    many often""".split())

TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.\-/][a-z0-9]+)*")
_stemmer = snowballstemmer.stemmer("english")


def tokenize(text: str) -> list[str]:
    """Content words. Stopwords go BEFORE stemming: stemming turns "does" into "doe", which is not listed."""
    return [_stemmer.stemWord(t) for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]


class IndexEmpty(RuntimeError):
    """Nothing has been ingested."""


@dataclass
class Hit:
    doc: str
    page: int
    text: str


class Index:
    """The search itself, over chunks held in memory. It does not know where they came from."""

    def __init__(self, docs: list[str], rows: list[Hit]):
        self.docs, self.rows = docs, rows
        tokens = [tokenize(h.text) for h in rows]
        self.token_sets = [set(t) for t in tokens]
        self.bm25 = BM25Okapi(tokens) if any(tokens) else None  # it divides by zero without a single word

    def search(self, question: str) -> tuple[list[Hit], float]:
        """(best chunks, coverage). Coverage is the share of the question's words found in them."""
        terms = set(tokenize(question))
        # A chunk qualifies by sharing a word, not by score: BM25 scores can be <= 0 on tiny indexes.
        matches = [i for i, words in enumerate(self.token_sets) if terms & words]
        if not matches:
            return [], 0.0
        scores = self.bm25.get_scores(sorted(terms))
        best = sorted(matches, key=lambda i: scores[i], reverse=True)[:top_k()]
        covered = set().union(*(terms & self.token_sets[i] for i in best))
        return [self.rows[i] for i in best], len(covered) / len(terms)


_cached = None  # ((database path, version), Index)


def current() -> Index:
    """The search over the ingested docs folder as it is now; rebuilt after a re-ingest."""
    global _cached
    with store.connect() as con, con:
        con.execute("BEGIN")  # version and rows must come from the same moment
        key = db_path(), store.version(con)
        if _cached is None or _cached[0] != key:
            _cached = None
            docs = [r[0] for r in con.execute("SELECT doc FROM docs ORDER BY doc")]
            rows = [Hit(*r) for r in con.execute("SELECT doc, page, text FROM chunks ORDER BY doc, page, id")]
            if not rows:
                raise IndexEmpty("No document text in the index. Run: python -m guidelines_bot.ingest")
            _cached = key, Index(docs, rows)
    return _cached[1]
