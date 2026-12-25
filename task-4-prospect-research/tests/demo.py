"""Offline demo: python -m tests.demo

Runs the whole program against five invented sites served on this computer, with a scripted model.
No internet, no keys. Results are written to data/demo/."""
import os
import shutil

from kcommon import llm, settings

from prospect_research import run, sheet
from prospect_research.fetch import Fetcher

from .scripted import Script
from .site_server import start_firms


def main() -> None:
    out = settings.TASK_ROOT / "data" / "demo"
    shutil.rmtree(out, ignore_errors=True)
    os.environ.update(DATA_DIR=str(out), LOCAL_TABLE_DIR=str(out))
    for slot in ("PRIMARY", "FALLBACK", "CHECKER"):
        os.environ.update({f"{slot}_BASE_URL": "http://127.0.0.1:1/v1", f"{slot}_MODEL": "scripted"})
    llm.transport = Script()
    servers = start_firms()
    try:
        store = sheet.Store()
        for server in servers.values():
            store.companies.append({"company_url": server.url, "name": ""})
        run.run(store, Fetcher(delay=0.2, allow_private=True))
        print()
        for row in store.prospects.rows():
            print(f"{row['company']} | {row['status']} | fit {row['fit_score'] or '-'}")
            for key in ("subject", "opening", "note"):
                if row[key]:
                    print(f"    {key}: {row[key]}")
        print(f"\nTables are in {out}. Nothing was sent.")
    finally:
        for server in servers.values():
            server.close()


if __name__ == "__main__":
    main()
