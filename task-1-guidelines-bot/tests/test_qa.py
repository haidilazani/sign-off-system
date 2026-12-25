import csv

import pytest

from guidelines_bot import ask, qa
from guidelines_bot.config import NOT_FOUND
from kcommon import llm

Q = "What is the maximum bar spacing in a footing mat?"


def log_rows():
    with open(qa.questions_path(), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_answer_is_checked_and_logged(samples, script):
    calls = script("300 mm centre to centre (sample-footing-guide, p. 5).")
    result = qa.answer(Q)
    assert result.found and result.citation_ok and result.cites == [("sample-footing-guide", 5)]
    assert "[sample-footing-guide | p. 5]" in calls[0]
    row = log_rows()[0]
    assert (row["found"], row["cited"], row["tokens"]) == ("yes", "sample-footing-guide p. 5", "110")


def test_unrelated_question_is_refused_without_a_model_call(samples):
    result = qa.answer("Which recipe needs saffron?")
    assert result.text == NOT_FOUND and not result.model
    assert log_rows()[0]["tokens"] == "0"


@pytest.mark.parametrize("reply", [NOT_FOUND, f"{NOT_FOUND}.", f'**"{NOT_FOUND}"**', f"<think>hm</think>{NOT_FOUND}"])
def test_plain_refusals(samples, script, reply):
    script(reply)
    result = qa.answer(Q)
    assert result.text == NOT_FOUND and not result.found and result.note == ""


def test_refusal_followed_by_a_guess_keeps_only_the_refusal(samples, script):
    script(f"{NOT_FOUND}. However, it is usually 300 mm (sample-footing-guide, p. 5).")
    result = qa.answer(Q)
    assert result.text == NOT_FOUND and not result.found and "dropped" in result.note


def test_partial_answer_is_kept_and_flagged(samples, script):
    script(f"Spacing is 300 mm (sample-footing-guide, p. 5). The rest: {NOT_FOUND}.")
    result = qa.answer(Q)
    assert result.found and result.mixed and result.citation_ok
    assert "Check this" in qa.shown(result)


def test_provider_failure_is_logged_as_error_not_refusal(samples, monkeypatch):
    monkeypatch.setattr(llm, "transport", lambda *a: llm.Reply("", "primary", "model-a"))
    with pytest.raises(llm.LLMError):
        qa.answer(Q)
    assert log_rows()[0]["found"] == "error"


def test_ask_prints_answer_and_handles_missing_index(samples, script, capsys):
    script("300 mm (sample-footing-guide, p. 5)")
    assert ask.main([Q]) == 0
    assert "300 mm" in capsys.readouterr().out


def test_ask_without_ingest_says_what_to_do(capsys):
    assert ask.main(["anything"]) == 1
    assert "guidelines_bot.ingest" in capsys.readouterr().out
