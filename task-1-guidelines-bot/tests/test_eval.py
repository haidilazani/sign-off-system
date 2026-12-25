import json

import pdfplumber
import pytest

from guidelines_bot import compare, eval as evaluation, qa, retrieve
from kcommon import llm

SHIPPED = json.loads(evaluation.QUESTIONS.read_text(encoding="utf-8"))


def samples_only():
    if any(not str(c.get("doc", "sample-")).startswith("sample-") for c in SHIPPED):
        pytest.skip("tests/questions.json now holds the owner's own questions")


def test_sample_questions_point_at_the_right_pages(samples):
    samples_only()
    answerable = [c for c in SHIPPED if c["type"] == "answerable"]
    assert len(answerable) == 10 and len(SHIPPED) - len(answerable) == 3
    for case in answerable:
        with pdfplumber.open(samples / f"{case['doc']}.pdf") as pdf:
            assert len(pdf.pages) >= 6
            on = [n for n, p in enumerate(pdf.pages, 1) if case["expect"] in " ".join(p.extract_text().split())]
        assert on == case["pages"], case["q"]


def test_retrieval_puts_the_right_page_in_the_top_chunks(samples):
    samples_only()
    index = retrieve.current()
    for case in SHIPPED:
        if case["type"] == "answerable":
            hits, coverage = index.search(case["q"])
            assert coverage >= 0.4, case["q"]
            assert {(case["doc"], p) for p in case["pages"]} & {(h.doc, h.page) for h in hits}, case["q"]


def result(found=True, cites=(), **kwargs):
    return qa.Result("x", found, list(cites), **kwargs)


def test_eval_checks_the_expected_document_too():
    case = {"type": "answerable", "doc": "alpha", "pages": [3]}
    assert evaluation.check(case, result(cites=[("alpha", 3)]))[0]
    assert not evaluation.check(case, result(cites=[("beta", 3)]))[0]
    assert not evaluation.check(case, result(cites=[("alpha", 3)], mixed=True, note="partial"))[0]
    assert not evaluation.check({"type": "unanswerable"}, result())[0]


def use_cases(monkeypatch, tmp_path):
    cases = [{"id": 1, "type": "answerable", "q": "What is the maximum bar spacing in a footing mat?",
              "doc": "sample-footing-guide", "pages": [5]},
             {"id": 2, "type": "unanswerable", "q": "What is the maximum noise level of the DP-100 pump?"}]
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    monkeypatch.setattr(evaluation, "QUESTIONS", path)
    monkeypatch.setattr(evaluation, "OUT", tmp_path / "results.md")
    monkeypatch.setattr(compare, "OUT", tmp_path / "comparison.md")


def scripted(user):
    return "Not found in these documents" if "noise" in user.split("Question:")[1] else \
        "300 mm (sample-footing-guide, p. 5)"


def test_eval_writes_results(samples, script, monkeypatch, tmp_path):
    use_cases(monkeypatch, tmp_path)
    script(scripted)
    assert evaluation.main() == 0
    assert "**2/2**" in (tmp_path / "results.md").read_text(encoding="utf-8")


def test_provider_failure_is_a_fail_even_for_unanswerable(samples, monkeypatch, tmp_path):
    use_cases(monkeypatch, tmp_path)

    def broken(*args):
        raise AttributeError("unexpected response shape")

    monkeypatch.setattr(llm, "transport", broken)
    assert evaluation.main() == 1
    text = (tmp_path / "results.md").read_text(encoding="utf-8")
    assert "**0/2**" in text and "model failure" in text


def test_compare_uses_each_slot(samples, script, monkeypatch, tmp_path):
    use_cases(monkeypatch, tmp_path)
    monkeypatch.setenv("FALLBACK_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("FALLBACK_MODEL", "model-b")
    script(scripted)
    assert compare.main() == 0
    text = (tmp_path / "comparison.md").read_text(encoding="utf-8")
    assert "| PRIMARY | model-a | 2/2 | 0 | 200 | 20 | 0.50 |" in text
    assert "| FALLBACK | model-b | 2/2 | 0 | 200 | 20 | 0.50 |" in text
