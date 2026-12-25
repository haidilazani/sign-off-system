"""Read each PDF once into page-numbered chunks.   python -m guidelines_bot.ingest

The index is made to match the docs folder: unchanged files are skipped, changed files or
chunk settings are re-read, and files that are gone or unreadable are removed.
"""
import hashlib
import logging

import pdfplumber

from . import store
from .config import chunking, docs_dir, safe_console

CHUNKER = "1"  # raise this if the splitting code changes, so old indexes are rebuilt


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def split_words(text: str, size: int, overlap: int) -> list[str]:
    """Sliding word window over one page. Chunks never cross a page, so each has one page number."""
    words = text.split()
    out = []
    for start in range(0, len(words), size - overlap):
        out.append(" ".join(words[start:start + size]))
        if start + size >= len(words):
            break
    return out


def split_pages(pages: list[str], size: int, overlap: int) -> list[tuple[int, str]]:
    """(page number, chunk) pairs for a whole document."""
    return [(number, piece) for number, text in enumerate(pages, 1) for piece in split_words(text, size, overlap)]


def read_pages(source) -> list[str]:
    """Text of every page of a path or an open file. Page 1 is the first page of the file, whatever
    number is printed on it."""
    with pdfplumber.open(source) as pdf:
        pages = []
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
            page.close()  # or every character object of every page stays in memory: gigabytes for a long PDF
    if not pages:
        raise ValueError("no pages")
    return pages


def ingest_pdf(con, path, size: int, overlap: int) -> str:
    """Index one file. Everything is read before anything is written, in one transaction."""
    doc = path.stem
    settings = f"{size}:{overlap}:{CHUNKER}"
    try:
        digest = sha256(path)
        known = con.execute("SELECT 1 FROM docs WHERE doc=? AND sha256=? AND chunking=?",
                            (doc, digest, settings)).fetchone()
        if known:
            return f"skip    {path.name} (unchanged)"
        pages = read_pages(path)
    except Exception as e:  # pdfplumber raises many types for damaged or locked files
        with con:
            store.remove_doc(con, doc)
            store.bump(con)
        return (f"ERROR   {path.name}: could not read this PDF ({type(e).__name__}). It may be damaged or "
                "password protected. It is not in the index; replace the file and run ingest again.")
    rows = [(doc, number, piece) for number, piece in split_pages(pages, size, overlap)]
    with con:
        store.remove_doc(con, doc)
        con.executemany("INSERT INTO chunks(doc, page, text) VALUES (?,?,?)", rows)
        con.execute("INSERT INTO docs VALUES (?,?,?,?)", (doc, digest, settings, len(pages)))
        store.bump(con)
    empty = sum(not text.split() for text in pages)
    warning = f"  WARNING: {empty} page(s) had no text (scanned?) and cannot be searched" if empty else ""
    return f"ingest  {path.name}: {len(pages)} pages, {len(rows)} chunks{warning}"


def ingest_all() -> list[str]:
    """Bring the index in line with the docs folder. Returns one message per file."""
    size, overlap = chunking()
    folder = docs_dir()
    folder.mkdir(parents=True, exist_ok=True)
    found, messages = {}, []
    for path in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"):
        if path.stem in found:
            messages.append(f"ERROR   {path.name}: same name as {found[path.stem].name}; rename one")
        else:
            found[path.stem] = path
    with store.connect() as con:
        for (doc,) in con.execute("SELECT doc FROM docs").fetchall():
            if doc not in found:
                with con:
                    store.remove_doc(con, doc)
                    store.bump(con)
                messages.append(f"removed {doc} (no longer in the docs folder)")
        messages += [ingest_pdf(con, path, size, overlap) for path in found.values()]
    if not found:
        messages.append(f"No PDFs in {folder}. Put 2 or 3 public PDFs there and run this again.")
    return messages


def main() -> int:
    safe_console()
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    messages = ingest_all()
    print("\n".join(messages))
    return 1 if any(m.startswith("ERROR") for m in messages) else 0


if __name__ == "__main__":
    raise SystemExit(main())
