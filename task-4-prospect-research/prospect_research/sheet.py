"""The three tables, and the promise that a row a person has touched is never written over."""
from datetime import datetime, timezone
from typing import List, Optional, Sequence, Tuple

from kcommon.tables import Row, open_table

from .fetch import normalise_url, site_key
from .signals import TYPES, Signal

COMPANY_COLUMNS = ["company_url", "name"]
SKIP_COLUMNS = ["url", "reason", "time"]
PROSPECT_COLUMNS = (["company", "url", "status", "subject", "opening"]
                    + [c for t in TYPES for c in (t, f"{t}_url")]
                    + ["fact_used", "fact_url", "fit_score", "fit_reason", "note", "approved_by", "researched_at"])
MACHINE_STATUSES = ("Needs approval", "Draft failed rules", "No usable facts", "Site skipped", "Model failed")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def safe(value: str) -> str:
    """Web text opened in Excel must not run as a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def human_touched(row: Row) -> bool:
    return row["status"] not in MACHINE_STATUSES or bool(row["approved_by"].strip())


def signal_cells(signals: Sequence[Signal]) -> Row:
    """One line per signal; the address on the same line number is its source."""
    cells = {}
    for t in TYPES:
        mine = [s for s in signals if s.type == t]
        cells[t] = "\n".join(s.statement for s in mine) or "Not stated"
        cells[f"{t}_url"] = "\n".join(s.url for s in mine)
    return cells


class Store:
    def __init__(self):
        self.companies = open_table("companies", COMPANY_COLUMNS)
        self.prospects = open_table("prospects", PROSPECT_COLUMNS)
        self.skipped = open_table("skipped_pages", SKIP_COLUMNS)

    def firms(self) -> Tuple[List[Tuple[str, str]], List[str]]:
        """((url, name) once per site, entries that are not web addresses)."""
        seen, out, bad = set(), [], []
        for row in self.companies.rows():
            raw = row["company_url"].strip()
            if not raw:
                continue
            try:
                url = normalise_url(raw)
            except ValueError:
                bad.append(raw)
                continue
            if site_key(url) not in seen:
                seen.add(site_key(url))
                out.append((url, row["name"].strip()))
        return out, bad

    def find(self, url: str) -> Optional[Row]:
        for row in self.prospects.rows():
            try:
                if site_key(normalise_url(row["url"])) == site_key(url):
                    return row
            except ValueError:
                continue
        return None

    def save(self, url: str, values: Row) -> bool:
        """Add or refresh the row of the firm at url. Reads again first: a person may have edited it during the run."""
        # An old row keeps its own spelling of the address, and only a person fills in approved_by
        values = {k: safe(v) for k, v in values.items() if k not in ("url", "approved_by")}
        old = self.find(url)
        if old is None:
            self.prospects.append({**values, "url": url})
            return True
        if human_touched(old):
            return False
        return self.prospects.update("url", old["url"], values)

    def log_skips(self, skips) -> None:
        for url, reason in skips:
            self.skipped.append({"url": safe(url), "reason": reason, "time": now()})
