"""One CSV row per model call (names and counts, never content), plus a summary.

Run:  python -m kcommon.usage
"""
import csv
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .settings import data_dir

FIELDS = ["timestamp", "label", "provider", "model", "prompt_tokens", "completion_tokens",
          "latency_s", "status", "note"]


def usage_path() -> Path:
    return data_dir() / "usage.csv"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log_call(**row) -> None:
    path = usage_path()
    new = not path.exists()
    row.setdefault("timestamp", now_iso())
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            writer.writeheader()
        writer.writerow({k: str(row.get(k, "")).replace("\n", " ") for k in FIELDS})


def totals() -> dict:
    """{(date, model): [calls, failed, prompt_tokens, completion_tokens]}, by UTC day."""
    out = defaultdict(lambda: [0, 0, 0, 0])
    if usage_path().exists():
        with open(usage_path(), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                t = out[(r["timestamp"][:10], r["model"])]
                t[0] += 1
                t[1] += r["status"] != "ok"
                t[2] += int(r["prompt_tokens"] or 0)
                t[3] += int(r["completion_tokens"] or 0)
    return dict(out)


def main() -> None:
    rows = totals()
    if not rows:
        print("No model calls logged yet.")
        return
    print(f"{'date (UTC)':<12}{'model':<34}{'calls':>7}{'failed':>8}{'prompt tok':>12}{'compl tok':>11}")
    for (day, model), (calls, failed, p, c) in sorted(rows.items()):
        print(f"{day:<12}{model:<34}{calls:>7}{failed:>8}{p:>12}{c:>11}")


if __name__ == "__main__":
    main()
