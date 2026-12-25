"""The Sheet row that Task 2 writes and Task 3 reads. This is the hand-over point of the chain."""
from typing import List

from pydantic import BaseModel, Field

EXTRACTIONS_TABLE = "extractions"
MAX_VALUES = 5
COLUMNS = ["processed_at", "file_name", "file_link", "sha256", "project_name", "report_date", "doc_type",
           *[f"value_{i}" for i in range(1, MAX_VALUES + 1)],
           "status", "flags", "confidence", "report_status", "report_note"]

# status (Task 2)
OK, FLAGGED, ERROR = "OK", "FLAGGED", "ERROR"
# report_status: Task 2 writes PENDING or SKIPPED, Task 3 writes the rest
PENDING, SKIPPED, FINAL, NEEDS_REVIEW, FAILED = "PENDING", "SKIPPED", "Final", "Needs review", "FAILED"


class KeyValue(BaseModel):
    """value stays text so '75.0' is never silently turned into 75."""
    name: str
    value: str
    unit: str = ""

    def pack(self) -> str:
        return " | ".join(part.replace("|", "/").strip() for part in (self.name, self.value, self.unit))

    @classmethod
    def unpack(cls, cell: str) -> "KeyValue":
        parts = [p.strip() for p in cell.split("|")]
        if len(parts) != 3:
            raise ValueError(f"expected 'name | value | unit', got {cell!r}")
        return cls(name=parts[0], value=parts[1], unit=parts[2])


class Record(BaseModel):
    """What a report is drafted from."""
    project_name: str
    report_date: str
    doc_type: str
    values: List[KeyValue] = Field(default_factory=list)
    source_file: str = ""


def row_to_record(row: dict) -> Record:
    cells = [row.get(f"value_{i}", "") for i in range(1, MAX_VALUES + 1)]
    return Record(project_name=row.get("project_name", ""), report_date=row.get("report_date", ""),
                  doc_type=row.get("doc_type", ""), source_file=row.get("file_name", ""),
                  values=[KeyValue.unpack(c) for c in cells if c.strip()])
