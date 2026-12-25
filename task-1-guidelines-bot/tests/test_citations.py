import pytest

from guidelines_bot import citations

DOCS = ["alpha", "beta"]


def test_right_page_of_the_wrong_document_fails():
    cites, problem = citations.check("It is 5 mm (alpha, p. 3).", DOCS, {("beta", 3)})
    assert cites == [("alpha", 3)] and "not sent" in problem


@pytest.mark.parametrize("answer, pages", [
    ("(alpha, p. 14-16)", [14, 15, 16]), ("(alpha, p. 14\u201316)", [14, 15, 16]),
    ("(alpha, pp. 14, 15)", [14, 15]), ("(alpha, pp. 14 and 16)", [14, 16]),
    ("(alpha, p. 14, p. 15)", [14, 15]), ("[alpha | p. 14]", [14]), ("(p. 14 of alpha)", [14]),
    ("(alpha.pdf, page 14, Table 2)", [14]),
])
def test_ranges_and_lists_record_every_page(answer, pages):
    assert citations.parse(answer, DOCS)[0] == [("alpha", p) for p in pages]


def test_a_range_with_an_unsent_page_is_flagged():
    _, problem = citations.check("(alpha, p. 14-16)", DOCS, {("alpha", 14)})
    assert "p. 15" in problem and "p. 16" in problem


def test_two_documents_in_one_bracket():
    assert citations.parse("(alpha, p. 2; beta, p. 3)", DOCS)[0] == [("alpha", 2), ("beta", 3)]


@pytest.mark.parametrize("name", ["Guide (2024)", "Pumps, Valves and Seals", "Code [rev 2], part p. 9",
                                  "a) notes (draft"])
def test_names_with_brackets_or_commas(name):
    cites, problem = citations.check(f"Yes ({name}, p. 4).", [name], {(name, 4)})
    assert cites == [(name, 4)] and problem == ""


def test_longer_name_wins():
    docs = ["guide", "guide (2024)"]
    assert citations.parse("(guide (2024), p. 1)", docs)[0] == [("guide (2024)", 1)]


def test_bare_page_must_be_unambiguous():
    assert citations.check("(p. 3)", DOCS, {("beta", 3)}) == ([("beta", 3)], "")
    assert "which document" in citations.check("(p. 3)", DOCS, {("alpha", 3), ("beta", 3)})[1]


def test_unknown_document_is_not_treated_as_bare_page():
    assert "not a loaded document" in citations.check("(gamma, p. 3)", DOCS, {("beta", 3)})[1]
    assert "not a loaded document" in citations.check("(alpha, p. 2; gamma, p. 3)", DOCS,
                                                     {("alpha", 2), ("alpha", 3)})[1]


def test_no_citation_is_flagged():
    assert "no page citation" in citations.check("It is 5 mm.", DOCS, {("alpha", 1)})[1]


def test_a_name_just_before_the_bracket_owns_the_page():
    assert "not sent" in citations.check("The alpha (p. 3) says so.", DOCS, {("beta", 3)})[1]


def test_nested_brackets_do_not_hide_a_citation():
    cites = citations.parse("(alpha, p. 9 (Table 1)) and (alpha, p. 3)", DOCS)[0]
    assert sorted(cites) == [("alpha", 3), ("alpha", 9)]


def test_list_followed_by_words_and_unknown_name_after_the_page():
    assert citations.parse("(pp. 14 and 16 of alpha)", DOCS)[0] == [("alpha", 14), ("alpha", 16)]
    assert "not a loaded document" in citations.check("(p. 3 of gamma)", DOCS, {("beta", 3)})[1]


def test_other_bracket_and_hyphen_styles():
    docs, sent = ["sample-footing-guide"], {("sample-footing-guide", 4)}
    for text in ("75 mm \u3010sample-footing-guide | p. 4\u3011.", "75 mm (sample\u2011footing\u2011guide, p. 4)."):
        assert citations.check(text, docs, sent) == ([("sample-footing-guide", 4)], "")
