"""Document Q&A as an enclosed subsystem of the hub.   python -m guidelines_bot.spoke

It keeps nothing: the hub stores the chunks and sends them back with each question.
"""
import base64
import io
import logging
import sys
from pathlib import PurePath

from kcommon.spoke import JobError, serve

from . import qa
from .config import chunking
from .ingest import read_pages, split_pages
from .retrieve import Hit, Index


def chunk(data: dict) -> dict:
    size, overlap = chunking()
    try:
        pages = read_pages(io.BytesIO(base64.b64decode(data["pdf_b64"])))
    except Exception as e:  # pdfplumber raises many types for damaged or locked files
        raise JobError(f"Could not read this PDF ({type(e).__name__}). It may be damaged or password "
                       "protected.") from None
    return {"doc": PurePath(data["name"]).stem or "document", "pages": len(pages),
            "empty_pages": sum(not text.split() for text in pages),
            "chunks": [{"page": page, "text": text} for page, text in split_pages(pages, size, overlap)]}


def ask(data: dict) -> dict:
    documents = data["documents"]
    index = Index([d["doc"] for d in documents],
                  [Hit(d["doc"], c["page"], c["text"]) for d in documents for c in d["chunks"]])
    result = qa.answer_from(index, data["question"])
    return {"text": qa.shown(result), "found": result.found,
            "cites": [{"doc": doc, "page": page} for doc, page in result.cites],
            "warning": result.note if result.found else "", "model": result.model}


def main() -> int:
    logging.getLogger("pdfminer").setLevel(logging.CRITICAL)
    return serve("guidelines", {"chunk": chunk, "ask": ask})


if __name__ == "__main__":
    sys.exit(main())
