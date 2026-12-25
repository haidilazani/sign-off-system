"""Run the eval once with PRIMARY and once with FALLBACK.   python -m guidelines_bot.compare

Writes comparison.md.
"""
from kcommon import llm
from kcommon.settings import TASK_ROOT

from . import eval as evaluation
from .config import safe_console

OUT = TASK_ROOT / "comparison.md"


def summarise(slot: str, rows: list[tuple]) -> str:
    asked = [r for _, r, _, _ in rows if r and r.model]
    sent = sum(r.prompt_tokens for r in asked)
    received = sum(r.completion_tokens for r in asked)
    latency = f"{sum(r.latency_s for r in asked) / len(asked):.2f}" if asked else "-"
    failures = sum(r is None for _, r, _, _ in rows)
    return (f"| {slot} | {llm.provider(slot).model} | {sum(p for _, _, p, _ in rows)}/{len(rows)} | "
            f"{failures} | {sent} | {received} | {latency} |")


def main() -> int:
    safe_console()
    slots = [s for s in ("PRIMARY", "FALLBACK") if llm.provider(s)]
    if not slots:
        print("No model configured. Fill PRIMARY_* (and FALLBACK_*) in .env")
        return 1
    cases = evaluation.load_cases()
    table = ["# Model comparison", "",
             "| Slot | Model | Score | Model failures | Prompt tokens | Completion tokens | Mean latency (s) |",
             "|---|---|---|---|---|---|---|"]
    details = []
    for slot in slots:
        print(f"\n{slot}: {llm.provider(slot).model}")
        rows = evaluation.evaluate(cases, slots=(slot,))
        table.append(summarise(slot, rows))
        details += ["", f"## {slot}", "", evaluation.report(rows).split("\n", 2)[2]]
    table += ["", "Tokens and latency count successful model replies only."]
    if len(slots) < 2:
        table.append("Only one slot is configured, so this is not a comparison.")
    OUT.write_text("\n".join(table + details) + "\n", encoding="utf-8")
    print(f"\nWrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
