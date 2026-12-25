import json

import pytest

from kcommon import llm
from prospect_research import rules
from prospect_research.draft import write_draft
from prospect_research.fit import fit_score
from prospect_research.signals import Signal

FACT = Signal("project", "Completed the Larkspur Library.", "we completed the Larkspur Library in 2026",
              "https://firm.example/", "Larkspur Library")
SUBJECT = "Drawings for the Larkspur Library"
OPENING = "I read that you completed the Larkspur Library. How did the drawing checks go?"


def check(subject=SUBJECT, opening=OPENING, signals=(FACT,), company="Ferngrove Sample Architects"):
    return rules.check_draft(subject, opening, signals, company)


def test_good_draft_passes():
    assert check() == []


@pytest.mark.parametrize("words,ok", [(7, True), (8, False), (0, False)])
def test_subject_length(words, ok):
    assert (not check(subject=" ".join(["Library"] * words))) is ok


@pytest.mark.parametrize("bad", ["Free review", "FREE, review", "An offer", "Our offers", "We offered", "offering help",
                                 "AI drawings", "ai drawings", "A.I. drawings", "A. I. drawings", "AI's role",
                                 "\uff21\uff29 drawings", "Hello!", "Hello\uff01", "re-issue", "a \u2013 b",
                                 "a \u2014 b", "5 \u2212 2", "non\u2011stop", "a\u00adb"])
def test_banned_words_and_marks_in_subject_and_opening(bad):
    assert any(p.startswith("subject") for p in check(subject=bad))
    assert any(p.startswith("opening") for p in check(opening=f"{bad} at Larkspur Library. Any news?"))


@pytest.mark.parametrize("fine", ["freely maintain the aisle", "offshore coffers", "Aisyah paid", "a in mai"])
def test_words_that_only_look_banned(fine):
    assert rules.word_problems(fine) == []


@pytest.mark.parametrize("text,count", [
    ("I saw your work for Alder Pte. Ltd. on the road. How was it?", 2),
    ("The 3.5 km road on St. Mary Road looks done. How was it?", 2),
    ("You use tools, e.g. Revit, on site. Is that right?", 2),
    ("J. Road and No. 4 drain are done. Well done to all.", 2),
    ("I saw the work at Alder Sdn. Bhd. We draw similar things.", 2),
    ("You build roads, drains, etc. We read about it. Is it busy?", 3),
    ("I read about the library. I liked it. Is it open?", 3),
    ("One sentence only.", 1),
    ("First line without a stop", 1),
])
def test_sentence_count(text, count):
    assert len(rules.sentences(text)) == count


def test_two_sentences_required():
    assert check(opening="I read about the Larkspur Library.")
    assert check(opening="The Larkspur Library is done. It looks good. How was it?")
    assert check(opening="I read about the Larkspur Library. and then")


def test_must_use_a_specific_fact_not_the_company_name():
    assert "exact name" in check(opening="I read about your studio. How is the work going?")[0]
    for term in ("Ferngrove", "Sample Architects", "engineer", "our team"):
        assert not rules.term_is_specific(term, "Ferngrove Sample Architects")


def test_numbers_must_come_from_a_fact():
    assert check(opening="I read about the Larkspur Library from 2026. How was it?") == []
    assert "numbers" in check(opening="I read about the Larkspur Library. Did it take 14 months?")[0]


DASHED = Signal("project", "Built the Alder-Ford Bridge.", "we built the Alder-Ford Bridge", "u", "Alder-Ford Bridge")


def test_names_with_dashes_are_never_altered():
    assert not rules.usable(DASHED, "x")
    problems = check(opening="I read about the Larkspur Library and the Alder Ford Bridge. How was it?",
                     signals=(FACT, DASHED))
    assert any("alters a name" in p for p in problems)
    result = write_draft("x", [DASHED])  # no model call: the fixture would fail the test
    assert result.status == "Draft failed rules"


def script(monkeypatch, drafts, check_reply='{"generic": false, "unsupported": []}'):
    calls = []

    def transport(p, system, user, max_tokens, json_mode):
        calls.append((p.slot, user))
        if '"facts"' in user:
            subject = drafts.pop(0) if len(drafts) > 1 else drafts[0]
            return llm.Reply(json.dumps({"subject": subject, "opening": OPENING, "fact": 1}), "p", "m")
        if isinstance(check_reply, Exception):
            raise check_reply
        return llm.Reply(check_reply, "c", "m")

    monkeypatch.setattr(llm, "transport", transport)
    return calls


def test_reasons_are_fed_back(monkeypatch):
    calls = script(monkeypatch, ["Free help!", SUBJECT])
    result = write_draft("Ferngrove", [FACT])
    assert result.status == "Needs approval" and result.fact == FACT
    assert [slot for slot, _ in calls] == ["PRIMARY", "PRIMARY", "CHECKER"]
    assert "exclamation" in calls[1][1]


def test_three_tries_then_failed(monkeypatch):
    calls = script(monkeypatch, ["Free help!"])
    result = write_draft("Ferngrove", [FACT])
    assert result.status == "Draft failed rules" and not result.subject and len(calls) == 3


@pytest.mark.parametrize("reply,status", [
    ('{"generic": true, "unsupported": []}', "Draft failed rules"),
    ('{"generic": false, "unsupported": ["you won an award"]}', "Draft failed rules"),
    ('{"generic": false}', "Model failed"),
    ("looks fine to me", "Model failed"),
    (RuntimeError, None),
])
def test_checker_must_clearly_pass(monkeypatch, reply, status):
    if reply is RuntimeError:  # every slot returns nothing
        script(monkeypatch, [SUBJECT], "")
        status = "Model failed"
    else:
        script(monkeypatch, [SUBJECT], reply)
    result = write_draft("Ferngrove", [FACT])
    assert result.status == status and not result.subject


def test_no_facts_no_draft():
    assert write_draft("x", []).status == "No usable facts"


def test_fit_score():
    assert fit_score([FACT])[0] == 2
    many = [FACT, Signal("software", "", "We use Revit daily", "u"), Signal("hiring", "", "hiring a BIM drafter", "u")]
    assert fit_score(many)[0] == 5
    assert fit_score([Signal("team_size", "", "a team of 4", "u")])[0] == 1


@pytest.mark.parametrize("term", ["Senior Civil Engineer", "Principal Structural Engineer"])
def test_a_job_title_is_a_usable_fact(term):
    from prospect_research import rules, signals
    hiring = signals.Signal("hiring", f"Hiring a {term}", f"We are hiring a {term}", "https://x.example", term)
    assert rules.usable(hiring, "Northbank Consulting")
    assert not rules.usable(signals.Signal("project", "", "", "", "Civil Engineering"), "Northbank Consulting")


@pytest.mark.parametrize("text,person", [
    ("We are hiring a Principal Structural Engineer", False), ("Sr Civil Engineer wanted", False),
    ("Associate Director Structural Engineering", False), ("Principal Jane Tan leads the team", True),
    ("Director, Wei Ling", True), ("Led by Ahmad Faiz", True)])
def test_job_titles_are_not_people(text, person):
    from prospect_research import signals
    assert bool(signals._PERSON.search(text)) is person


def test_longer_forms_of_ai_are_banned():
    from prospect_research import rules
    assert all(rules.word_problems(t) for t in ("our GenAI tool", "artificial intelligence", "Gen AI", "A I"))
    assert not rules.word_problems("We maintain a site in Dubai")
