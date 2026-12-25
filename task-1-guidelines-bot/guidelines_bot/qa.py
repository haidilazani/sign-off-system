"""Question in, checked answer out.

answer_from keeps nothing, so the hub's subsystem uses it. answer is for the command line: it searches the
ingested docs folder and adds a row to data/questions.csv.
"""
import csv
import re
from dataclasses import dataclass, field

from kcommon import llm
from kcommon.settings import data_dir
from kcommon.usage import now_iso

from . import citations, retrieve
from .config import NOT_FOUND, min_overlap

SYSTEM = f"""You answer questions using ONLY the excerpts in the user message.
Each excerpt starts with a label like [document-name | p. 14].

Rules:
1. Use only the excerpts. Never use outside knowledge and never guess.
2. After each statement, cite its excerpt as (document-name, p. 14). Copy the name and page from the
   label. Ignore page numbers printed inside the excerpt text.
3. If the excerpts do not contain the answer, reply with exactly: {NOT_FOUND}
   Add nothing before or after it.
4. Keep the answer to 1 to 4 sentences unless the question asks for a list.
5. Copy units exactly."""

FIELDS = ["timestamp", "question", "found", "cited", "prompt_tokens", "completion_tokens", "tokens", "note"]


@dataclass
class Result:
    text: str
    found: bool
    cites: list = field(default_factory=list)  # (doc, page)
    citation_ok: bool = True
    mixed: bool = False  # answers and also says "not found"
    note: str = ""
    model: str = ""  # empty when the model was not asked
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0


def questions_path():
    return data_dir() / "questions.csv"


def log_question(question: str, result: Result, found: str = "") -> None:
    path = questions_path()
    new = not path.exists()
    row = {
        "timestamp": now_iso(), "question": " ".join(question.split()),
        "found": found or ("yes" if result.found else "no"),
        "cited": "; ".join(f"{d or '?'} p. {p}" for d, p in result.cites),
        "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
        "tokens": result.prompt_tokens + result.completion_tokens, "note": result.note,
    }
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            writer.writeheader()
        writer.writerow(row)


def judge(reply: str, docs: list[str], sent: set[tuple]) -> Result:
    """Decide what a model reply really is. A refusal is only a refusal if it is the whole answer."""
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip()
    if not text:
        raise llm.LLMError("the model sent no answer")
    phrase = NOT_FOUND.lower()
    bare = text.lower().strip(" \t\r\n.!\"'*_`")
    if bare == phrase:
        return Result(NOT_FOUND, False)
    if bare.startswith(phrase):
        # "Not found ... However, ..." : the model says the answer is missing, so what follows is a guess
        return Result(NOT_FOUND, False, note="model added text after refusing; the extra text was dropped")
    cites, problem = citations.check(text, docs, sent)
    mixed = phrase in text.lower()
    notes = [problem] if problem else []
    if mixed:
        notes.append("part of the question was not found in these documents")
    return Result(text, True, cites, citation_ok=not problem, mixed=mixed, note="; ".join(notes))


def answer_from(index: retrieve.Index, question: str, slots=("PRIMARY", "FALLBACK")) -> Result:
    """Raises llm.LLMError when no model answers. Writes nothing that holds the question or the answer."""
    hits, coverage = index.search(question)
    if not hits or coverage < min_overlap():
        return Result(NOT_FOUND, False, note=f"refused without asking the model (word overlap {coverage:.2f})")
    excerpts = "\n\n".join(f"[{h.doc} | p. {h.page}]\n{h.text}" for h in hits)
    reply = llm.chat(SYSTEM, f"Excerpts:\n{excerpts}\n\nQuestion: {question}", label="qa", slots=slots)
    result = judge(reply.text, index.docs, {(h.doc, h.page) for h in hits})
    result.model, result.latency_s = reply.model, reply.latency_s
    result.prompt_tokens, result.completion_tokens = reply.prompt_tokens, reply.completion_tokens
    return result


def answer(question: str, slots=("PRIMARY", "FALLBACK")) -> Result:
    """answer_from over the docs folder, logged. Raises retrieve.IndexEmpty before ingest."""
    index = retrieve.current()
    try:
        result = answer_from(index, question, slots)
    except Exception as e:  # logged as an error, never as a refusal; the caller decides what to show
        log_question(question, Result("", False, note=f"model call failed ({type(e).__name__})"), found="error")
        raise
    log_question(question, result)
    return result


def shown(result: Result) -> str:
    """What the person sees: the answer, plus a warning if the checks found a problem."""
    if result.found and result.note:
        return f"{result.text}\n\n(Check this: {result.note})"
    return result.text
