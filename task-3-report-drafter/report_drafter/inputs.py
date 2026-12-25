"""Load and tidy the inputs. Anything that can never make a report raises BadInput."""
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from kcommon.numbers import to_number
from kcommon.records import KeyValue, Record

NOT_PROVIDED = "Not provided"
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]
_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%d/%m/%Y", "%d-%m-%Y")
# Characters Word cannot store, or that hide inside a number without being visible
_UNSAFE = re.compile("[\x00-\x08\x0b-\x1f\x7f\u00ad\u200b-\u200f\u202a-\u202e\u2060\ufeff\ufffe\uffff\ud800-\udfff]")


class BadInput(ValueError):
    """The inputs are wrong, so trying again will not help."""


def clean(text: str) -> str:
    text = re.sub("\r\n?|[\u2028\u2029]", "\n", text)
    return _UNSAFE.sub("", text).strip()


def one_line(text: str) -> str:
    return " ".join(clean(text).split())


def field_label(name: str) -> str:
    """crack_width becomes Crack width. Names that already have capitals (pH) are left alone."""
    name = name.replace("_", " ")
    return name[:1].upper() + name[1:] if name == name.lower() else name


def parse_date(text: str) -> Optional[date]:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def written_date(text: str) -> str:
    """2026-01-08 becomes 8 January 2026. A date we cannot read is left as it is."""
    d = parse_date(text)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}" if d else text


def tidy(record: Record) -> Record:
    """A cleaned copy, or BadInput. A blank value is allowed and is reported as 'Not provided'."""
    values = []
    for v in record.values:
        name, value, unit = field_label(one_line(v.name)), one_line(v.value), one_line(v.unit)
        if not name:
            raise BadInput(f"a value has no field name (value {value!r})")
        if value.casefold() == NOT_PROVIDED.casefold():
            value = ""
        if value:
            try:
                to_number(value)
            except ValueError:
                raise BadInput(f"{name}: the value must be one number, got {value!r}") from None
        values.append(KeyValue(name=name, value=value, unit=unit))
    out = Record(project_name=one_line(record.project_name), report_date=one_line(record.report_date),
                 doc_type=one_line(record.doc_type), source_file=one_line(record.source_file), values=values)
    missing = [f for f in ("project_name", "report_date", "doc_type") if not getattr(out, f)]
    if missing:
        raise BadInput(f"missing: {', '.join(missing)}")
    return out


def load_json(path: Path) -> Record:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise BadInput("the file must hold one JSON object")
        unknown = set(data) - set(Record.model_fields)
        if unknown:  # a misspelt "values" would otherwise look like a report with no data
            raise BadInput(f"unknown fields: {', '.join(sorted(unknown))}")
        return tidy(Record.model_validate(data))
    except OSError as e:
        raise BadInput(f"cannot read the file ({type(e).__name__})") from None
    except ValidationError as e:
        raise BadInput("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])) from None
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise BadInput(f"not valid JSON: {e}") from None
