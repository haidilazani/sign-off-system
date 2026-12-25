"""Read dates without guessing: a date with two possible meanings gives two results, not one."""
import re
from datetime import date
from typing import List, Set, Tuple

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_YMD = re.compile(r"(?<![\d/.-])(\d{4})([-/.])(\d{1,2})\2(\d{1,2})(?![\d/-])")
_NUMERIC = re.compile(r"(?<![\d/.-])(\d{1,2})([-/.])(\d{1,2})\2(\d{4})(?![\d/-])")
_DAY_FIRST = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s-]*(?:of\s+)?{_MONTH}[\s,-]*(\d{{4}})(?!\d)", re.I)
_MONTH_FIRST = re.compile(rf"\b{_MONTH}\s*(\d{{1,2}})(?:st|nd|rd|th)?[\s,]+(\d{{4}})(?!\d)", re.I)


def _dates(*candidates: Tuple[int, int, int]) -> Set[date]:
    out = set()
    for y, m, d in candidates:
        try:
            out.add(date(y, m, d))
        except ValueError:
            pass
    return out


def _month(word: str) -> int:
    return _MONTHS.index(word[:3].lower()) + 1


def find_dates(text: str) -> List[Tuple[str, Set[date]]]:
    """Every date in the text as (as written, possible meanings). 03/04/2026 has two meanings."""
    found = []
    for m in _YMD.finditer(text):
        found.append((m[0], _dates((int(m[1]), int(m[3]), int(m[4])))))
    for m in _NUMERIC.finditer(text):
        a, b, y = int(m[1]), int(m[3]), int(m[4])
        found.append((m[0], _dates((y, b, a), (y, a, b))))
    for m in _DAY_FIRST.finditer(text):
        found.append((m[0], _dates((int(m[3]), _month(m[2]), int(m[1])))))
    for m in _MONTH_FIRST.finditer(text):
        found.append((m[0], _dates((int(m[3]), _month(m[1]), int(m[2])))))
    return [(raw, meanings) for raw, meanings in found if meanings]


def meanings_of(text: str) -> Set[date]:
    """The possible dates a short string stands for. Empty if it does not hold exactly one full date."""
    found = find_dates(text)
    return found[0][1] if len(found) == 1 else set()
