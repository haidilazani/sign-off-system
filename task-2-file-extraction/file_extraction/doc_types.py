"""What each document type must contain. Edit here to add a type; the prompt and the checks both read it.

All field choices are illustrative samples, not engineering guidance.
"""
from dataclasses import dataclass
from typing import Optional, Tuple

from kcommon.numbers import same_unit

COUNT = "count"  # a number of things: the PDF shows "3 boreholes", not a unit

# Other ways real documents write exactly the same unit. Nothing is converted: 1 kN/m2 is 1 kPa by definition.
SPELLINGS = (
    ("kPa", "kN/m2", "KPa"), ("MPa", "N/mm2", "Mpa"), ("L/s", "l/s", "LPS", "lps", "litres/s", "litres per second"),
    ("m3/h", "m3/hr", "m3/hour", "cu.m/h", "cu.m/hr"), ("bar", "bars", "Bar"), ("kW", "KW", "kw"),
    ("rpm", "RPM", "rev/min", "r/min"), ("%", "percent", "per cent"), ("days", "day"),
    ("m", "metres", "metre", "meters", "meter"), ("mm", "millimetres", "millimeters"),
    ("m2", "sq m", "sq.m", "square metres", "square meters"), ("kg/m3", "kg/cu.m", "kg per m3"),
)
COUNT_WORDS = ("", COUNT, "counts", "number", "no", "no.", "nos", "nos.", "nr", "each")


def spellings(unit: str) -> Tuple[str, ...]:
    """Every way of writing this unit, itself included."""
    return next((group for group in SPELLINGS if any(same_unit(unit, u) for u in group)), (unit,))


@dataclass(frozen=True)
class Field:
    name: str
    units: Tuple[str, ...]
    hint: str  # tells the model which number is meant
    required: bool = True
    # If set, one of these words must label the number in the text. Needed for counts, and where
    # two fields of a type share a unit, because the unit alone cannot tell them apart.
    words: Tuple[str, ...] = ()
    # A number labelled with one of these is a different quantity in the same unit.
    not_words: Tuple[str, ...] = ()

    def is_count_unit(self, unit: str) -> bool:
        """'', 'no.' or the thing itself ('boreholes'): all of them mean a plain count."""
        u = unit.lower().strip()
        return self.units == (COUNT,) and (u in COUNT_WORDS or u.removesuffix("s") in self.words)


@dataclass(frozen=True)
class DocType:
    name: str
    fields: Tuple[Field, ...]

    def field(self, name: str) -> Optional[Field]:
        return next((f for f in self.fields if _key(f.name) == _key(name)), None)

    @property
    def units(self) -> Tuple[str, ...]:
        return tuple(dict.fromkeys(u for f in self.fields for u in f.units))


DOC_TYPES = (
    DocType("Site investigation", (
        Field("bearing capacity", ("kPa",), "allowable bearing capacity"),
        Field("groundwater depth", ("m",), "depth to groundwater", words=("groundwater", "ground water", "water table", "water strike", "water level")),
        Field("boreholes", (COUNT,), "number of boreholes drilled", words=("borehole", "bore hole", "bh")),
        Field("borehole depth", ("m",), "depth of the deepest borehole", required=False, words=("borehole", "bore hole", "bh")),
    )),
    DocType("Equipment report", (
        Field("flow", ("L/s", "m3/h"), "measured flow rate"),
        Field("pressure", ("bar", "kPa"), "measured pressure"),
        Field("power", ("kW",), "measured power"),
        Field("speed", ("rpm",), "measured running speed", required=False),
        Field("efficiency", ("%",), "measured efficiency", required=False),
    )),
    DocType("Concrete test", (
        Field("compressive strength", ("MPa", "N/mm2"), "measured mean strength, not the specified strength",
              not_words=("specified", "required", "design", "target", "characteristic")),
        Field("slump", ("mm",), "measured slump"),
        Field("age", ("days",), "age of the concrete at test"),
        Field("density", ("kg/m3",), "measured density", required=False),
    )),
    DocType("Site inspection", (
        Field("defects", (COUNT,), "number of defects found", words=("defect",)),
        Field("area", ("m2",), "area inspected"),
        Field("crack width", ("mm",), "widest crack measured"),
        Field("crack length", ("m",), "total crack length", required=False),
    )),
    DocType("Survey note", (
        Field("area", ("m2",), "area surveyed"),
        Field("level", ("m",), "mean reduced level", words=("level", "rl")),
        Field("points", (COUNT,), "number of survey points taken", words=("point", "station")),
        Field("perimeter", ("m",), "boundary perimeter", required=False, words=("perimeter",)),
    )),
)


def _key(name: str) -> str:
    return " ".join(name.replace("_", " ").replace("-", " ").lower().split())


def find_doc_type(name: str) -> Optional[DocType]:
    return next((t for t in DOC_TYPES if _key(t.name) == _key(name)), None)
