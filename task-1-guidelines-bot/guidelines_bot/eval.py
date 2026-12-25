"""Run the test questions and write results.md.   python -m guidelines_bot.eval"""
import json

from kcommon.settings import TASK_ROOT, SettingsError

from . import qa, retrieve
from .config import safe_console

QUESTIONS = TASK_ROOT / "tests" / "questions.json"
OUT = TASK_ROOT / "results.md"


def load_cases() -> list[dict]:
    """Fail early on a mistyped file instead of scoring it wrongly."""
    cases = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    for case in cases:
        answerable = case.get("type") == "answerable"
        if (case.get("type") not in ("answerable", "unanswerable") or not case.get("q") or "id" not in case
                or (answerable and not (case.get("doc") and case.get("pages")))):
            raise SystemExit(f"{QUESTIONS.name}: each entry needs id, type, q; answerable ones also doc and pages. "
                             f"Bad entry: {case}")
    return cases


def check(case: dict, result: qa.Result) -> tuple[bool, str]:
    """(passed, why not). The right page of the wrong document is a fail."""
    if case["type"] == "unanswerable":
        return (False, "answered but should have refused") if result.found else (True, "")
    if not result.found:
        return False, "refused but the answer is in the documents"
    if not result.citation_ok or result.mixed:
        return False, result.note
    wanted = {(case["doc"], page) for page in case["pages"]}
    if not wanted & set(result.cites):
        cited = ", ".join(f"{d} p. {p}" for d, p in result.cites)
        return False, f"cited {cited}; expected {case['doc']} p. {' or '.join(map(str, case['pages']))}"
    return True, ""


def evaluate(cases: list[dict], slots=("PRIMARY", "FALLBACK")) -> list[tuple]:
    """[(case, result or None, passed, why)]. None means the model failed: always a FAIL."""
    rows = []
    for case in cases:
        try:
            result = qa.answer(case["q"], slots)
            passed, why = check(case, result)
        except (retrieve.IndexEmpty, SettingsError) as e:
            raise SystemExit(str(e)) from None
        except Exception as e:
            result, passed, why = None, False, f"model failure ({type(e).__name__}): {e}"
        rows.append((case, result, passed, why))
        print(f"{'PASS' if passed else 'FAIL'}  #{case['id']}  {case['q'][:70]}")
    return rows


def cell(text) -> str:
    return " ".join(str(text).split()).replace("|", "/")


def report(rows: list[tuple]) -> str:
    models = sorted({r.model for _, r, _, _ in rows if r and r.model}) or ["none answered"]
    unasked = sum(1 for _, r, _, _ in rows if r and not r.model)
    lines = ["# Eval results", "", f"Model(s): {', '.join(models)}  ",
             f"Score: **{sum(p for _, _, p, _ in rows)}/{len(rows)}**  ",
             f"Refused by the word-overlap check without asking a model: {unasked}", "",
             "| # | Type | Question | Result | Answer | Tokens | Why it failed / note |",
             "|---|---|---|---|---|---|---|"]
    for case, result, passed, why in rows:
        answer = cell(result.text)[:160] if result else "(no answer)"
        tokens = result.prompt_tokens + result.completion_tokens if result else ""
        lines.append(f"| {case['id']} | {case['type']} | {cell(case['q'])} | {'PASS' if passed else 'FAIL'} | "
                     f"{answer} | {tokens} | {cell(why or (result.note if result else ''))} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    safe_console()
    rows = evaluate(load_cases())
    OUT.write_text(report(rows), encoding="utf-8")
    passed = sum(p for _, _, p, _ in rows)
    print(f"\n{passed}/{len(rows)} passed. Wrote {OUT}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
