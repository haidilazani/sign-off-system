"""Small text tools for the code checker: sentences, known phrases, numbers and the units after them."""
import re
from decimal import Decimal
from typing import List, NamedTuple, Tuple

from kcommon.numbers import find_numbers, same_unit
from kcommon.records import Record

from .inputs import MONTHS, clean, parse_date

Span = Tuple[int, int]

UNITS = """% °C °F K Pa hPa kPa MPa GPa bar mbar psi N kN MN N/mm2 kN/m kN/m2 kN/m3 Nm kNm m mm cm km µm ft m2 mm2 cm2
km2 ha m3 mm3 L l ml mL L/s l/s L/min l/min m/s m3/s m3/h kg g t kg/m3 W kW MW kWh hp V kV A mA Hz kHz rpm dB s ms min h
hour hours day days week weeks month months year years""".split()
COUNT_UNITS = {"", "count", "counts", "number", "no", "no.", "nos", "nr", "pcs", "ea", "each"}
_TIME_UNITS = {"hour", "day", "week", "month", "year"}
_MULTIPLIERS = {"hundred", "thousand", "million", "billion", "dozen", "percent", "per"}

_ATOM = r"(?:%|°\s?[CF]|[A-Za-zµμ]+)(?:\^?[23²³])?"
_TOKEN = re.compile(rf"[\s(\-]*({_ATOM}(?:(?:\s*[/·]\s*|\s+per\s+){_ATOM})*)")
_POWER = re.compile(r"\s*[²³¹⁰⁴-⁹^×¼-¾⅐-⅞]")
_ABBREVIATION = re.compile(r"(?:^|\W)(?:approx|no|nos|e\.g|i\.e|fig|vs|ca|cf|ref)\.$", re.I)

NUMBER_WORDS = re.compile(
    r"\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen"
    r"|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?"
    r"|dozens?|half|twice|double|triple)\b|[¼-¾⅐-⅞]", re.I)
# Words that turn an exact input into a different claim
QUALIFIER = re.compile(
    r"(?:\b(?:not|over|above|below|under|about|around|approximately|approx\.?|roughly|nearly|almost|circa|exceeds|exceeding"
    r"|at least|at most|up to|(?:more|less|greater|higher|lower|fewer) than)\s*|[<>≤≥±~≈]\s*)$", re.I)


class Num(NamedTuple):
    value: Decimal
    raw: str
    start: int
    end: int


def normalise(text: str) -> str:
    text = re.sub("[\u00a0\u2007\u2009\u202f]", " ", clean(text))
    text = re.sub("[\u2010\u2011]", "-", text)
    return re.sub("(?<![\\w])[\u2013\u2014](?=\\d)", "-", text)  # a dash stuck to a number reads as a minus


def sentences(text: str) -> List[str]:
    out, start = [], 0
    for m in re.finditer(r"(?<=[.!?;])\s+|\n+", text):
        if "\n" in m.group() or not _ABBREVIATION.search(text[start:m.start()]):
            out.append(text[start:m.start()])
            start = m.end()
    return [s.strip() for s in out + [text[start:]] if s.strip()]


def numbers(text: str) -> List[Num]:
    out = []
    for n in find_numbers(text):
        negative = re.search(r"\b(?:minus|negative)\s+$", text[:n.start], re.I)
        out.append(Num(-n.value if negative else n.value, n.raw, n.start, n.end))
    return out


def inside(start: int, end: int, spans: List[Span]) -> bool:
    return any(a <= start and end <= b for a, b in spans)


def phrase(text: str) -> str:
    """Regex for a phrase, ignoring how its words are spaced or hyphenated."""
    words = [re.escape(w) for w in re.split(r"[\s_\-]+", text) if w]
    return r"(?<!\w)" + r"[\s_\-]+".join(words) + r"(?!\w)" if words else r"(?!)"


def field_pattern(name: str) -> str:
    """The field name, singular or plural."""
    return phrase(re.sub(r"s$", "", name)).removesuffix(r"(?!\w)") + r"s?(?!\w)"


def date_patterns(raw: str) -> List[str]:
    """Ways to write the full date, day included."""
    d = parse_date(raw)
    if not d:
        return [phrase(raw)]
    name = MONTHS[d.month - 1]
    day, month = rf"0?{d.day}(?:st|nd|rd|th)?", rf"(?:{name}|{name[:3]}\.?)"
    return [phrase(raw), rf"(?<![\w.,\-]){day}\s+(?:of\s+)?{month},?\s+{d.year}(?!\w)",
            rf"\b{month}\s+{day},?\s+{d.year}(?!\w)", rf"(?<![\w\-]){d.year}-{d.month:02}-{d.day:02}(?![\w\-])",
            rf"(?<![\w/]){d.day:02}/{d.month:02}/{d.year}(?![\w/])"]


def context_spans(text: str, record: Record) -> List[Span]:
    """Where the text repeats the project name, document type or date. Digits there are not results.

    Matching the phrase, not just the number, means '8 January 2026' does not excuse '8 boreholes'.
    """
    patterns = [phrase(record.project_name), phrase(record.doc_type), *date_patterns(record.report_date)]
    d = parse_date(record.report_date)
    if d:
        name = MONTHS[d.month - 1]
        patterns += [rf"\b(?:{name}|{name[:3]}\.?),?\s+{d.year}(?!\w)", rf"\bin\s+{d.year}(?!\w)(?=\W*(?:$|[a-z]))"]
    for source in (record.project_name, record.doc_type):
        words = source.split()
        for i, w in enumerate(words):  # "Block 7" or "C30" quoted without the rest of the name
            if not re.search(r"\d", w):
                continue
            if re.match(r"[^\W\d]", w):
                patterns.append(phrase(w))
            for a, b in ((i - 1, i), (i, i + 1)):
                if a >= 0 and b < len(words):
                    other = words[a] if a != i else words[b]
                    if re.search(r"[^\W\d]", other) and not is_unit(other.strip(",.;()")):
                        patterns.append(phrase(f"{words[a]} {words[b]}"))
    return [m.span() for p in patterns for m in re.finditer(p, text, re.I)]


def is_unit(token: str) -> bool:
    return any(same_unit(token, u) for u in UNITS)


def _unit_pattern(unit: str) -> str:
    base = unit.lower().removesuffix("s")
    if base in _TIME_UNITS:
        return base + "s?"
    out, previous, gap = "", "", False
    for ch in unit:
        if ch.isspace() or ch in "^·":
            gap = True
            continue
        piece = {"2": r"\^?[2²]", "²": r"\^?[2²]", "3": r"\^?[3³]", "³": r"\^?[3³]"}.get(ch) or (
            "[µμu]" if ch in "µμ" else re.escape(ch))
        if previous:
            out += r"[\s·]*" if gap else "" if (previous + ch).isalpha() else r"\s*"
        out, previous, gap = out + piece, ch, False
    return out


_ANOTHER_UNIT = "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True))


def read_unit(text: str, end: int, unit: str) -> Tuple[str, int]:
    """Compare what follows a number with the input unit. Returns (problem or '', end of the unit)."""
    rest = text[end:]
    if _POWER.match(rest):
        return "is followed by a power or a fraction", end
    found = _TOKEN.match(rest)
    token = found.group(1) if found else ""
    if unit.lower() in COUNT_UNITS:
        if token and (is_unit(token) or token.split()[0].lower() in _MULTIPLIERS):
            return f"has the unit '{token}' but the inputs give {'a count' if unit else 'no unit'}", end
        return "", end
    m = re.match(rf"[\s(\-]*{_unit_pattern(unit)}(?![\w²³^/·%])(?!\s*[/·]\s*\w)(?!\s+per\s)(?!\.\w)"
                 rf"(?!\s+(?:{_ANOTHER_UNIT})(?!\w))", rest)
    if m:
        return "", end + m.end()
    return (f"is followed by '{token}'" if token else "has no unit") + f", the inputs say '{unit}'", end
