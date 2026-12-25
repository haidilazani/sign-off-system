import io

import pytest
from conftest import EXPECTED, SAMPLES
from pypdf import PdfReader, PdfWriter

from file_extraction import make_samples
from file_extraction.pdf_text import PdfProblem, read_text

GOOD = (SAMPLES / "equipment_report.pdf").read_bytes()


def written(writer) -> bytes:
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def locked(user_password: str) -> bytes:
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(GOOD)))
    w.encrypt(user_password, "owner", algorithm="AES-256")
    return written(w)


def blank_page() -> bytes:
    w = PdfWriter()
    w.add_blank_page(300, 300)
    return written(w)


@pytest.mark.parametrize("content,message", [
    (b"", "empty"), (b"hello", "not a PDF"), (b"%PDF-1.7\ngarbage", "damaged"), (blank_page(), "scan"),
    (locked("secret"), "password-protected"),
])
def test_unusable_pdfs_say_why(content, message):
    with pytest.raises(PdfProblem, match=message):
        read_text(content)


def test_pdf_locked_only_against_editing_is_read():
    assert "12.5 L/s" in read_text(locked(""))


def test_half_a_pdf_never_crashes():
    for cut in range(0, len(GOOD), 97):
        try:
            read_text(GOOD[:cut])
        except PdfProblem:
            pass


def test_committed_samples_match_the_script(tmp_path):
    make_samples.main(tmp_path)
    assert {p.name for p in tmp_path.iterdir()} == {*EXPECTED, "expected.json"}
    for name, exp in EXPECTED.items():
        if exp["status"] != "ERROR":
            fresh, committed = (read_text((d / name).read_bytes()) for d in (tmp_path, SAMPLES))
            assert fresh == committed and "Illustrative" in fresh
    assert (tmp_path / "expected.json").read_text(encoding="utf-8") == (SAMPLES / "expected.json").read_text(encoding="utf-8")
