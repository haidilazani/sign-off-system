"""PDF bytes to text, with a plain message for every way a PDF can be unusable."""
import io
import logging
import re

from pypdf import PdfReader

MAX_CHARS = 30_000      # keeps one document inside a small model's context
MIN_CHARACTERS = 20     # fewer letters and digits than this means the pages are images
logging.getLogger("pypdf").setLevel(logging.CRITICAL)


class PdfProblem(Exception):
    """This file can never be read as it is, so record it as an error instead of retrying."""


def tidy(text: str) -> str:
    """One line of text: line breaks and dot leaders become single spaces."""
    return " ".join(re.sub(r"\.{3,}", " ", text.replace("\x00", "")).split())


def read_text(content: bytes) -> str:
    """The document's text. It is longer than MAX_CHARS if the document has more than we use."""
    if not content:
        raise PdfProblem("The file is empty (0 bytes).")
    if b"%PDF-" not in content[:1024]:
        raise PdfProblem("This is not a PDF. It is another kind of file with a .pdf name.")
    try:
        reader = PdfReader(io.BytesIO(content))
        # Some PDFs are locked only against editing and open with an empty password.
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfProblem("The PDF is password-protected. Remove the password and drop it again.")
        pages, size = [], 0
        for page in reader.pages:
            pages.append(page.extract_text() or "")
            size += len(pages[-1])
            if size > MAX_CHARS:
                break
    except PdfProblem:
        raise
    except Exception as e:  # a damaged PDF can raise almost anything
        raise PdfProblem(f"The PDF is damaged and could not be read ({type(e).__name__}).") from None
    text = "\n".join(pages)
    if sum(c.isalnum() for c in text) < MIN_CHARACTERS:
        raise PdfProblem("No readable text in the PDF. It is probably a scan, and this tool does not read images.")
    return text
