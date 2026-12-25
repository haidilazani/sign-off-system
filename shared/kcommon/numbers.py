"""Find numbers in text and compare them by value, so 1,200 = 1200 and 75.0 = 75."""
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import List

# Skips digits glued to letters (BH3, C30). A minus counts only when it is a sign, not a range (10-20).
_NUMBER = re.compile(r"(?<![\w.,])([-\u2212]?)(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\d])")


@dataclass(frozen=True)
class Number:
    value: Decimal
    raw: str
    start: int
    end: int


def find_numbers(text: str) -> List[Number]:
    out = []
    for m in _NUMBER.finditer(text):
        sign = "-" if m.group(1) else ""
        out.append(Number(Decimal(sign + m.group(2).replace(",", "")), m.group(0), m.start(), m.end()))
    return out


def to_number(text: str) -> Decimal:
    """The single number in a value such as '1,200'. Raises ValueError if it is not exactly one number."""
    found = find_numbers(text.strip())
    if len(found) != 1 or found[0].raw != text.strip():
        raise ValueError(f"not a single number: {text!r}")
    return found[0].value


_UNIT_FIXES = str.maketrans({"²": "2", "³": "3", "·": "", " ": "", "^": "", "\u00a0": "", "µ": "u", "μ": "u"})


def same_unit(a: str, b: str) -> bool:
    """Same unit apart from typography: m² = m2, L / s = L/s. Case matters: MPa is not mPa."""
    return a.translate(_UNIT_FIXES) == b.translate(_UNIT_FIXES)
