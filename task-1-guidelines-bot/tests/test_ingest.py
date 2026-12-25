import tracemalloc

import pdfplumber
from reportlab.pdfgen import canvas

from guidelines_bot import ingest, retrieve, store


def pdf(path, *pages):
    c = canvas.Canvas(str(path))
    for text in pages:
        c.drawString(50, 700, text)
        c.showPage()
    c.save()


def rows(sql="SELECT doc, page, text FROM chunks ORDER BY id"):
    with store.connect() as con:
        return con.execute(sql).fetchall()


def test_pages_are_numbered_by_position_and_unchanged_files_skipped(isolated):
    pdf(isolated / "docs" / "a.pdf", "first words", "second words")
    assert "2 pages" in ingest.ingest_all()[0]
    assert [(d, p) for d, p, _ in rows()] == [("a", 1), ("a", 2)]
    assert "skip" in ingest.ingest_all()[0]


def test_removed_pdf_stops_answering_even_when_folder_is_empty(isolated):
    pdf(isolated / "docs" / "a.pdf", "zebra words")
    ingest.ingest_all()
    (isolated / "docs" / "a.pdf").unlink()
    assert any(m.startswith("removed a") for m in ingest.ingest_all())
    assert rows() == [] and rows("SELECT * FROM docs") == []


def test_changing_chunk_size_reingests(isolated, monkeypatch):
    pdf(isolated / "docs" / "a.pdf", "one two three four five six")
    ingest.ingest_all()
    monkeypatch.setenv("CHUNK_WORDS", "3")
    monkeypatch.setenv("CHUNK_OVERLAP", "0")
    assert "2 chunks" in ingest.ingest_all()[0]
    assert len(rows()) == 2


def test_corrupt_pdf_gives_a_message_and_others_still_load(isolated, capsys):
    (isolated / "docs" / "a-broken.pdf").write_bytes(b"%PDF-1.4 this is not really a pdf")
    pdf(isolated / "docs" / "b.pdf", "good words")
    assert ingest.main() == 1
    out = capsys.readouterr().out
    assert "a-broken.pdf: could not read" in out and "ingest  b.pdf" in out
    assert {r[0] for r in rows()} == {"b"}


def test_failure_part_way_through_leaves_no_half_written_chunks(isolated, monkeypatch):
    pdf(isolated / "docs" / "a.pdf", "page one", "page two")
    original = pdfplumber.page.Page.extract_text

    def fail_on_second(page, **kwargs):
        if page.page_number == 2:
            raise ValueError("damaged page")
        return original(page, **kwargs)

    monkeypatch.setattr(pdfplumber.page.Page, "extract_text", fail_on_second)
    assert ingest.ingest_all()[0].startswith("ERROR")
    assert rows() == [] and rows("SELECT * FROM docs") == []


def test_a_long_pdf_does_not_pile_up_in_memory(isolated):
    line = "footing cover spacing concrete strength " * 2
    peaks = []
    for count in (5, 40):
        path = isolated / f"{count}.pdf"
        c = canvas.Canvas(str(path))
        for _ in range(count):
            for y in range(50, 800, 25):
                c.drawString(20, y, line)
            c.showPage()
        c.save()
        ingest.read_pages(path)  # fonts and other one-time caches do not count
        tracemalloc.start()
        try:
            assert len(ingest.read_pages(path)) == count
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    assert peaks[1] < 2 * peaks[0]  # eight times the pages


def test_replacing_a_good_file_with_a_broken_one_drops_the_old_text(isolated):
    path = isolated / "docs" / "a.pdf"
    pdf(path, "old words")
    ingest.ingest_all()
    path.write_bytes(b"junk")
    ingest.ingest_all()
    assert rows() == []


def test_running_process_reloads_after_reingest(isolated):
    pdf(isolated / "docs" / "a.pdf", "zebra facts")
    ingest.ingest_all()
    first = retrieve.current()
    assert retrieve.current() is first
    pdf(isolated / "docs" / "a.pdf", "giraffe facts")
    ingest.ingest_all()
    assert retrieve.current().search("giraffe")[0]
    assert not retrieve.current().search("zebra")[0]


def test_single_chunk_index_still_finds_it(isolated):
    pdf(isolated / "docs" / "a.pdf", "zebra facts")
    ingest.ingest_all()
    assert retrieve.current().search("zebra")[0]


def test_stopwords_are_removed_before_stemming():
    assert retrieve.tokenize("Does this have any lubricated bearings?") == ["lubric", "bear"]
