"""Ask one question.   python -m guidelines_bot.ask "your question" """
import sys

from . import qa
from .config import safe_console


def main(argv=None) -> int:
    safe_console()
    question = " ".join(sys.argv[1:] if argv is None else argv).strip()
    if not question:
        print('Usage: python -m guidelines_bot.ask "your question"')
        return 2
    try:
        result = qa.answer(question)
    except Exception as e:
        print(f"No answer: {type(e).__name__}: {e}")
        return 1
    print(qa.shown(result))
    print(f"[{result.model or 'model not asked'}; tokens: {result.prompt_tokens} in, {result.completion_tokens} out]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
