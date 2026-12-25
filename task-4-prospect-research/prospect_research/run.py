"""python -m prospect_research.run [--url URL] [--limit N] [--redo URL]

Reads the companies table, researches each firm and writes a row for a person to approve."""
import argparse
import sys
from typing import List, Optional, Tuple

from kcommon import llm, settings
from kcommon.tables import Row

from . import draft, sheet, signals
from .fetch import Fetcher, Site, normalise_url, site_key
from .fit import fit_score


MODEL_FAILED = "Model failed"


def research_site(url: str, name: str, fetcher: Fetcher) -> Tuple[Row, List[Tuple[str, str]]]:
    """(the firm's row, pages skipped with the reason). Writes nothing to disk."""
    site: Site = fetcher.fetch_site(url)
    company = name or site.name or site_key(url)
    found, dropped, notes = [], [], [f"skipped {u}: {r}" for u, r in site.skipped]
    if not site.pages:
        result = draft.Result("Site skipped")
    else:
        try:
            found, dropped = signals.extract(site.pages)
            result = draft.write_draft(company, found)
        except llm.LLMError as e:
            result = draft.Result(MODEL_FAILED, note=str(e)[:300])
    if dropped:
        notes.append(f"{len(dropped)} signal(s) dropped: " + ", ".join(sorted(set(dropped))))
    if result.note:
        notes.insert(0, result.note)
    score, why = fit_score(found) if found else ("", "")
    cells = sheet.signal_cells(found)
    if result.status in ("Site skipped", MODEL_FAILED) and not found:
        cells = {k: "" for k in cells}  # nothing was looked at, so "Not stated" would be untrue
    row = {"company": company, "url": url, "status": result.status, "subject": result.subject,
           "opening": result.opening, **cells, "fact_used": result.fact.quote if result.fact else "",
           "fact_url": result.fact.url if result.fact else "", "fit_score": str(score), "fit_reason": why,
           "note": "\n".join(notes), "approved_by": "", "researched_at": sheet.now()}
    return row, site.skipped


def research(url: str, name: str, fetcher: Fetcher, store: sheet.Store) -> str:
    """Do one firm and save its row. Returns the status written."""
    row, skipped = research_site(url, name, fetcher)
    store.log_skips(skipped)
    return row["status"] if store.save(url, row) else "left alone (edited by a person)"


def run(store: sheet.Store, fetcher: Fetcher, *, url: str = "", limit: int = 0, redo: str = "") -> List[tuple]:
    firms, bad = store.firms()
    for entry in bad:
        print(f"Not a web address, ignored: {entry}")
    one = normalise_url(redo or url) if redo or url else ""
    if one:
        names = {site_key(u): n for u, n in firms}
        firms = [(one, names.get(site_key(one), ""))]
    done: List[tuple] = []
    for firm_url, name in firms:
        row = store.find(firm_url)
        if row and sheet.human_touched(row):
            print(f"{firm_url}: a person has edited this row (status {row['status']!r}), left alone")
            continue
        if row and not redo and row["status"] != MODEL_FAILED:
            print(f"{firm_url}: already researched ({row['status']}); use --redo to refresh")
            continue
        if limit and len(done) >= limit:
            break
        print(f"{firm_url}: researching ...")
        try:
            status = research(firm_url, name, fetcher, store)
        except settings.SettingsError:  # every site would fail the same way
            raise
        except Exception as e:  # one odd site must not end the run; the type is enough to chase it
            status = f"error ({type(e).__name__})"
        print(f"{firm_url}: {status}")
        done.append((firm_url, status))
    return done


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m prospect_research.run", description=__doc__.split("\n\n")[1])
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--url", default="", help="research only this site")
    which.add_argument("--redo", default="", help="refresh a site already in the table")
    ap.add_argument("--limit", type=int, default=0, help="research at most this many sites")
    args = ap.parse_args(argv)
    try:
        store = sheet.Store()
        if not (args.url or args.redo) and not store.firms()[0]:
            print("No sites yet. Add rows to the 'companies' table (column company_url), or use --url.")
            return 1
        done = run(store, Fetcher(contact=settings.get("CONTACT")), url=args.url, limit=args.limit,
                   redo=args.redo)
    except (settings.SettingsError, ValueError, RuntimeError) as e:
        print(f"Stopped: {e}")
        return 1
    print(f"\n{len(done)} site(s) processed. Nothing was sent: review the 'prospects' table.")
    return 1 if any(s.startswith("error") or s == MODEL_FAILED for _, s in done) else 0


if __name__ == "__main__":
    sys.exit(main())
