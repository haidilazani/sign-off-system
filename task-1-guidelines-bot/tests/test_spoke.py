"""The subsystem as the hub runs it."""
import base64

import pytest
from bus import Model, Subsystem

from guidelines_bot import make_samples

Q = "What is the maximum bar spacing in a footing mat?"
ANSWER = "300 mm centre to centre (sample-footing-guide, p. 5)."


@pytest.fixture
def start(tmp_path):
    opened = []

    def go(reply):
        model = Model(reply)
        sub = Subsystem("guidelines_bot.spoke", tmp_path / "scratch", model.url)
        opened.extend([sub, model])
        return sub, model

    yield go
    for thing in opened:
        thing.close()


@pytest.fixture
def pdf(tmp_path):
    make_samples.make(tmp_path / "made")
    return base64.b64encode((tmp_path / "made" / "sample-footing-guide.pdf").read_bytes()).decode()


def test_upload_then_question_keeps_nothing(start, pdf):
    sub, model = start(lambda system, user: ANSWER)
    assert sub.ready == {"ready": "guidelines", "ops": ["chunk", "ask"]}
    got = sub.ask("chunk", name="sample-footing-guide.pdf", pdf_b64=pdf)["data"]
    assert got["doc"] == "sample-footing-guide" and got["pages"] >= 6 and got["empty_pages"] == 0
    assert any(c["page"] == 5 and "300 mm" in c["text"] for c in got["chunks"])
    reply = sub.ask("ask", question=Q, documents=[{"doc": got["doc"], "chunks": got["chunks"]}])
    assert reply == {"ok": True, "data": {"text": ANSWER, "found": True, "warning": "", "model": "stand-in",
                                          "cites": [{"doc": "sample-footing-guide", "page": 5}]}}
    assert "[sample-footing-guide | p. 5]" in model.prompts[0]
    left = sub.left_on_disk()
    assert set(left) == {"usage.csv"}
    assert not any(word in left["usage.csv"] for word in (b"footing", b"spacing", b"300 mm"))


def test_wrong_citation_is_shown_with_a_warning(start):
    sub, _ = start(lambda system, user: "300 mm (guide, p. 9).")
    data = sub.ask("ask", question="bar spacing", documents=[
        {"doc": "guide", "chunks": [{"page": 5, "text": "The bar spacing is 300 mm."}]}])["data"]
    assert "not sent" in data["warning"] and data["warning"] in data["text"] and data["found"]


def test_refusal_needs_no_model_and_text_without_words_is_no_error(start):
    sub, model = start(lambda system, user: ANSWER)
    for text in ("Bars are 12 mm.", "\u94a2\u7b4b"):
        data = sub.ask("ask", question="Which recipe needs saffron?",
                       documents=[{"doc": "a", "chunks": [{"page": 1, "text": text}]}])["data"]
        assert data == {"text": "Not found in these documents", "found": False, "cites": [], "warning": "", "model": ""}
    assert not sub.ask("ask", question="x", documents=[])["data"]["found"] and not model.prompts


def test_model_failure_is_a_retryable_failure(start):
    sub, _ = start(lambda system, user: "")
    reply = sub.ask("ask", question="bar spacing",
                    documents=[{"doc": "a", "chunks": [{"page": 1, "text": "bar spacing"}]}])
    assert not reply["ok"] and reply["retry"] and "bar spacing" not in reply["error"]


def test_damaged_pdf_fails_for_good_and_end_of_input_ends_it(start):
    sub, _ = start(lambda system, user: ANSWER)
    reply = sub.ask("chunk", name="a.pdf", pdf_b64=base64.b64encode(b"%PDF-1.4 junk").decode())
    assert not reply["ok"] and not reply["retry"] and "Could not read this PDF" in reply["error"]
    assert sub.close() == 0
