"""Code checks on what the model returned. A failed check adds a flag; nothing is filled in or corrected."""
import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from kcommon.numbers import Number, find_numbers, same_unit, to_number
from kcommon.records import MAX_VALUES, KeyValue

from .dates import find_dates, meanings_of
from .doc_types import COUNT, DOC_TYPES, DocType, Field, find_doc_type, spellings
from .extract import Extraction, ExtractedValue
from .pdf_text import tidy

MIN_VALUES = 3
LABEL_REACH = 60  # characters between a number and the word that labels it
_KNOWN_UNITS = {s for t in DOC_TYPES for u in t.units if u != COUNT for s in spellings(u)}


@dataclass
class Checked:
    project_name: str
    report_date: str
    doc_type: str
    values: List[KeyValue]
    flags: List[str] = field(default_factory=list)


def validate(found: Extraction, document_text: str) -> Checked:
    text = tidy(document_text)
    doc_type = find_doc_type(found.doc_type)
    out = Checked(found.project_name, found.report_date, doc_type.name if doc_type else found.doc_type, [])
    _check_name(out, text)
    _check_date(out, text)
    if not doc_type:
        out.flags.append(f"document type: {found.doc_type or 'missing'} is not a known type")
    _check_values(out, [v for v in found.values if v.value], doc_type, text)
    if found.unsure:
        out.flags.append(f"model was unsure: {found.unsure_reason[:200] or 'no reason given'}")
    return out


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).casefold()
    return " ".join(re.sub(r"[\u2010-\u2015]", "-", s).replace("\u2019", "'").split())


def _check_name(out: Checked, text: str) -> None:
    if not out.project_name:
        out.flags.append("project name: missing")
    elif not re.search(rf"(?<!\w){re.escape(_fold(out.project_name))}(?!\w)", _fold(text)):
        out.flags.append("project name: not found in the document")


def _check_date(out: Checked, text: str) -> None:
    raw = out.report_date
    if not raw:
        out.flags.append("report date: missing")
        return
    meanings = meanings_of(raw)
    if not meanings:
        out.flags.append(f"report date: cannot read '{raw}' as a full date")
        return
    if len(meanings) > 1:
        out.flags.append(f"report date: '{raw}' is ambiguous (day/month or month/day)")
        return
    day = next(iter(meanings))
    in_text = [(written, m) for written, m in find_dates(text) if day in m]
    if any(len(m) == 1 for _, m in in_text):
        out.report_date = day.isoformat()
    elif in_text:
        # The model tidied up an ambiguous date, which hides a guess. Do not keep the guess.
        out.report_date = ""
        out.flags.append(f"report date: '{in_text[0][0]}' is ambiguous (day/month or month/day)")
    else:
        out.flags.append(f"report date: '{raw}' not found in the document")


def _check_values(out: Checked, values: List[ExtractedValue], doc_type: Optional[DocType], text: str) -> None:
    seen = set()
    numbers = find_numbers(text)
    for v in values:
        spec = doc_type.field(v.name) if doc_type else None
        name = spec.name if spec else v.name or "unnamed value"
        if spec and spec.is_count_unit(v.unit):
            v.unit = COUNT  # a naming convention, not a correction
        elif v.unit and v.value.endswith(v.unit):
            v.value = v.value.removesuffix(v.unit).strip()  # "150 kPa" with unit "kPa"
        if name in seen:
            out.flags.append(f"{name}: given more than once")
        seen.add(name)
        if doc_type and not spec:
            out.flags.append(f"{name}: not an expected value for {doc_type.name}")
        out.flags += [f"{name}: {p}" for p in _value_problems(v, spec, doc_type, text, numbers)]
        out.values.append(KeyValue(name=name, value=v.value, unit=v.unit))
    if doc_type:
        out.flags += [f"{f.name}: missing" for f in doc_type.fields if f.required and f.name not in seen]
    if len(out.values) < MIN_VALUES:
        out.flags.append(f"only {len(out.values)} values found, expected {MIN_VALUES} to {MAX_VALUES}")
    if len(out.values) > MAX_VALUES:
        out.flags.append(f"{len(out.values)} values found, only the first {MAX_VALUES} are in the row")
        out.values = out.values[:MAX_VALUES]


def _value_problems(v: ExtractedValue, spec: Optional[Field], doc_type: Optional[DocType], text: str,
                    numbers: List[Number]) -> List[str]:
    problems = []
    allowed = spec.units if spec else doc_type.units if doc_type else ()
    if not v.unit:
        problems.append("unit missing")
    elif allowed and not any(same_unit(v.unit, s) for u in allowed for s in spellings(u)):
        problems.append(f"unit '{v.unit}' not allowed, expected {' or '.join(allowed)}")
    try:
        number = to_number(v.value)
    except ValueError:
        return problems + [f"'{v.value}' is not a single number"]
    places = [i for i, n in enumerate(numbers) if n.value == number]
    if not places:
        return problems + [f"{v.value} does not appear in the document"]
    if not v.unit:
        return problems
    if v.unit == COUNT:
        if number != number.to_integral_value() or number < 0:
            return problems + [f"{v.value} is not a whole number"]
        places = [i for i in places if not any(_has_unit(text, numbers[i], u) for u in _KNOWN_UNITS)]
    else:
        places = [i for i in places if any(_has_unit(text, numbers[i], u) for u in spellings(v.unit))]
        if not places:
            problems.append(f"{v.value} is not next to the unit '{v.unit}' in the document")
            return problems
    if spec and spec.words and not any(_label(text, numbers, i, doc_type) in spec.words for i in places):
        problems.append(f"{v.value} is not labelled as {spec.name} in the document")
    if spec and spec.not_words:
        other = [_other_quantity(text, numbers, i, spec.not_words) for i in places]
        if all(other):
            problems.append(f"{v.value} is labelled '{other[0]}' in the document, so it is not the {spec.hint}")
    return problems


def _has_unit(text: str, n: Number, unit: str) -> bool:
    """True for '150 kPa', '150kPa' and 'Capacity (kPa): 150'."""
    if _unit_follows(text, n, unit):
        return True
    before = re.search(r"\(([^()]{1,12})\)[\s:=_-]*$", text[max(0, n.start - 40):n.start])
    return bool(before) and same_unit(before[1], unit) and not any(_unit_follows(text, n, u) for u in _KNOWN_UNITS)


def _unit_follows(text: str, n: Number, unit: str) -> bool:
    after = text[n.end:n.end + 2 * len(unit) + 4]
    if re.match(r"-[A-Za-z]", after):  # "28-day strength"
        after = " " + after[1:]
    # The look-ahead stops 'm' from matching the start of mm, m2 or m/s.
    return any(same_unit(after[:k], unit) and not re.match(r"[\w²³^·]|\s?/", text[n.end + k:])
               for k in range(1, len(after) + 1))


def _label(text: str, numbers: List[Number], i: int, doc_type: DocType) -> str:
    """The label word nearest before the number, else the first after it, without crossing another number."""
    n = numbers[i]
    left = text[max(n.start - LABEL_REACH, numbers[i - 1].end if i else 0):n.start].lower()
    stop = numbers[i + 1].start if i + 1 < len(numbers) else len(text)
    right = text[n.end:min(n.end + LABEL_REACH, stop)].lower()
    words = {w for f in doc_type.fields for w in f.words}
    before = [(m.start(), w) for w in words for m in _word(w).finditer(left)]
    after = [(m.start(), w) for w in words for m in _word(w).finditer(right)]
    return max(before)[1] if before else min(after)[1] if after else ""


def _word(w: str) -> "re.Pattern[str]":
    """Whole word, singular or plural, so the label 'rl' is not found inside 'early'."""
    return re.compile(rf"(?<![a-z]){re.escape(w)}s?(?![a-z])")


def _other_quantity(text: str, numbers: List[Number], i: int, not_words: Tuple[str, ...]) -> str:
    left = text[max(numbers[i].start - LABEL_REACH, numbers[i - 1].end if i else 0):numbers[i].start].lower()
    same_sentence = re.split(r"[.;]\s", left)[-1]
    return next((w for w in not_words if _word(w).search(same_sentence)), "")
