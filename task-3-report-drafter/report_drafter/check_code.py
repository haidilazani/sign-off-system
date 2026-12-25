"""Checker, layer 1: plain code. It knows nothing about engineering, but it can't be talked round.

When a sentence is too tangled to say which number belongs to which field, that is a fail, not a pass.
"""
import re
from collections import Counter
from decimal import Decimal
from typing import List, NamedTuple, Optional, Tuple

from kcommon.numbers import to_number
from kcommon.records import Record

from . import HEADINGS
from .docx_reader import ReadBack
from .inputs import NOT_PROVIDED, written_date
from .textscan import (NUMBER_WORDS, QUALIFIER, context_spans, date_patterns, field_pattern, inside, normalise,
                       numbers, phrase, read_unit, sentences)

CODE, MODEL = "code", "model"
_LEFTOVER = re.compile(r"\{\{.*?\}\}|\{\{|\}\}|\[(?:insert|todo|tbc|value|name|date)\b[^\]]*\]|\b(?:TODO|TBC|TBD|XXX+)\b"
                       r"|lorem ipsum|\*\*|```|^\s*#+\s", re.I | re.M)
_EMPTY = {"", "not provided", "n/a", "na", "none", "nil", "not available", "not applicable"}


class Item(NamedTuple):
    layer: str
    name: str
    passed: bool
    reason: str


class _Field(NamedTuple):
    name: str
    value: Optional[Decimal]  # None: the input is blank
    unit: str
    raw: str


def _fields(record: Record) -> List[_Field]:
    return [_Field(v.name, to_number(v.value) if v.value else None, v.unit, v.value) for v in record.values]


def _shorten(s: str) -> str:
    return s if len(s) <= 90 else s[:87] + "..."


class _Scan:
    """Goes through every sentence once and collects what is wrong with its numbers."""

    def __init__(self, record: Record, texts: List[str]):
        self.record, self.fields = record, _fields(record)
        self.values, self.units, self.invented = [], [], []
        self.stated = set()  # indexes of fields stated correctly at least once
        names = sorted({f.name for f in self.fields}, key=len, reverse=True)
        self.name_re = re.compile("|".join(f"(?P<n{i}>{field_pattern(n)})" for i, n in enumerate(names)) or r"(?!)",
                                  re.I)
        self.names = names
        self.known = normalise(" ".join([record.project_name, record.doc_type, *names]))
        for text in texts:
            for sentence in sentences(normalise(text)):
                self._sentence(sentence)
        for i, f in enumerate(self.fields):
            if i not in self.stated:
                want = f"{f.raw} {f.unit}".strip() if f.value is not None else NOT_PROVIDED
                self.values.append(f"{f.name} ({want}) is never clearly stated in a sentence with its name")

    def _sentence(self, s: str) -> None:
        context = context_spans(s, self.record)
        mentions = [(m.span(), self.names[int(m.lastgroup[1:])]) for m in self.name_re.finditer(s)
                    if not inside(*m.span(), context)]
        known = context + [span for span, _ in mentions]
        found = [n for n in numbers(s) if not inside(n.start, n.end, known)]
        covered = known + [(n.start, n.end) for n in found]

        # Which input each number claims to be. Names and numbers are paired in order when there are as many
        # of one as of the other; one name may also own several numbers.
        names = [name for _, name in mentions]
        if len(set(names)) == 1:
            owners = names[:1] * len(found)
        elif len(names) == len(found):
            owners = names
        else:
            owners = [None] * len(found)

        for n, owner in zip(found, owners):
            same_value = [i for i, f in enumerate(self.fields) if f.value == n.value]
            if not same_value:
                self.invented.append(f"{n.raw} is not in the inputs: \"{_shorten(s)}\"")
            own = [i for i in same_value if self.fields[i].name == owner]
            problem, unit_ok = "", False
            for i in own or same_value:
                p, end = read_unit(s, n.end, self.fields[i].unit)
                covered.append((n.end, end))
                if not p:
                    unit_ok = True
                    if i in own and not QUALIFIER.search(s[:n.start]):
                        self.stated.add(i)
                problem = problem or p
            if same_value and not unit_ok:
                self.units.append(f"{n.raw} {problem}: \"{_shorten(s)}\"")
            if same_value and QUALIFIER.search(s[:n.start]):
                self.values.append(f"'{QUALIFIER.search(s[:n.start]).group().strip()} {n.raw}' changes an exact value")
            if not names:
                self.values.append(f"{n.raw} is stated without its field name: \"{_shorten(s)}\"")
            elif owner is None:
                self.values.append(f"cannot tell which field {n.raw} belongs to: \"{_shorten(s)}\"")
            elif not own:
                want = " or ".join(f.raw or NOT_PROVIDED for f in self.fields if f.name == owner)
                self.values.append(f"{owner} is given as {n.raw}, the inputs say {want}")

        if len(set(names)) == 1 and not found and NOT_PROVIDED.lower() in s.lower():
            for i, f in enumerate(self.fields):
                if f.name == names[0]:
                    if f.value is None:
                        self.stated.add(i)
                    else:
                        self.values.append(f"{f.name} is called '{NOT_PROVIDED}', the inputs say {f.raw}")

        for m in re.finditer(r"\d+", s):  # digits the number reader skips: BH3, .5, 3,5, 1e3
            if not inside(*m.span(), covered):
                token = next(t.group() for t in re.finditer(r"\S+", s) if t.start() <= m.start() < t.end()).strip(".,;:()")
                if not re.search(phrase(token), self.known, re.I):
                    self.invented.append(f"'{token}' holds a number that is not in the inputs: \"{_shorten(s)}\"")
        for m in NUMBER_WORDS.finditer(s):
            if not inside(*m.span(), known):
                self.invented.append(f"'{m.group()}' is a number written as a word: \"{_shorten(s)}\"")


def _headings(record: Record, back: ReadBack) -> List[str]:
    got = [h for h, _ in back.sections]
    problems = [f"'{h}' is missing" for h in HEADINGS if h not in got]
    problems += [f"'{h}' appears {n} times" for h, n in Counter(got).items() if n > 1]
    problems += [f"'{h}' is not a template heading" for h in dict.fromkeys(got) if h not in HEADINGS]
    if not problems and got != HEADINGS:
        problems.append(f"wrong order: {', '.join(got)}")
    no_data = not any(v.value for v in record.values)
    for h, text in back.sections:
        plain = text.strip().strip(".").strip().lower()
        if plain in _EMPTY and h in HEADINGS:
            if not (no_data and plain == NOT_PROVIDED.lower() and h in ("Key Results", "Observations")):
                problems.append(f"'{h}' has no real text")
        elif h in HEADINGS and len(re.findall(r"[^\W\d_]{2,}", text)) < 2 and not re.search(r"\d", text):
            problems.append(f"'{h}' has too little text")
    return problems


def _identity(record: Record, back: ReadBack, text: str) -> List[str]:
    problems = []
    if not re.search(phrase(normalise(record.project_name)), text, re.I):
        problems.append(f"the project name '{record.project_name}' is not in the text")
    if not re.search(phrase(normalise(record.doc_type)), text, re.I):
        problems.append(f"the document type '{record.doc_type}' is not in the text")
    if not any(re.search(p, text, re.I) for p in date_patterns(record.report_date)):
        problems.append(f"the date {written_date(record.report_date)} is not in the text")
    want = {"Project": record.project_name, "Document type": record.doc_type, "Date": written_date(record.report_date)}
    problems += [f"the details table shows {k} as '{back.details.get(k, '')}'" for k, v in want.items()
                 if back.details.get(k) != v]
    return problems


def _table(record: Record, back: ReadBack) -> List[str]:
    want = [(v.name, v.value or NOT_PROVIDED, v.unit) for v in record.values] or [(NOT_PROVIDED, "", "")]
    return [] if back.values == want else [f"the values table does not match the inputs: {back.values}"]


def check(record: Record, back: ReadBack) -> List[Item]:
    texts = [t for _, t in back.sections]
    scan = _Scan(record, texts)
    limitations = " ".join(t for h, t in back.sections if h == "Limitations")
    leftovers = sorted({m.group().strip() for m in _LEFTOVER.finditer(back.everything)})
    results: List[Tuple[str, List[str], str]] = [
        ("Headings present, once, in order, with text", _headings(record, back), "all four headings are filled"),
        ("Project, document type and date stated", _identity(record, back, normalise(" ".join(texts))),
         "all three match the inputs"),
        ("Every input value stated with its field name", scan.values, f"{len(record.values)} of {len(record.values)}"),
        ("Units match the inputs", scan.units, "no wrong, missing or added unit"),
        ("No number that isn't in the inputs", scan.invented, "every number traces to an input"),
        ("Values table matches the inputs", _table(record, back), "row for row"),
        ("No leftover placeholders or markup", [f"found {x!r}" for x in leftovers], "none found"),
        ("Limitations says the figures are Illustrative",
         [] if re.search(r"\billustrative\b", limitations, re.I) else ["the word is missing"], "yes"),
    ]
    return [Item(CODE, name, not problems, "; ".join(dict.fromkeys(problems)) or ok) for name, problems, ok in results]
