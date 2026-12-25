"""Prospect research as an enclosed subsystem of the hub.   python -m prospect_research.spoke

The only subsystem that may reach the internet, and it is never given anything from the user's documents.
"""
import sys

from kcommon import settings
from kcommon.spoke import JobError, serve

from .fetch import Fetcher, normalise_url
from .run import MODEL_FAILED, research_site


def research(data: dict) -> dict:
    try:
        url = normalise_url(data["url"])
    except ValueError:
        raise JobError("That is not a web address") from None
    row, skipped = research_site(url, data.get("name") or "", Fetcher(contact=settings.get("CONTACT")))
    if row["status"] == MODEL_FAILED:
        raise JobError(row["note"].split("\n")[0], retry=True)
    return {"row": row, "skipped": [{"url": u, "reason": r} for u, r in skipped]}


def main() -> int:
    return serve("research", {"research": research}, allow_internet=True)


if __name__ == "__main__":
    sys.exit(main())
