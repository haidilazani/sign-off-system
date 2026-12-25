"""Draft and check one report: python -m report_drafter.run samples/site_investigation.json"""
import argparse
import sys
from pathlib import Path

from kcommon.llm import LLMError
from kcommon.settings import SettingsError, data_dir

from .inputs import BadInput, load_json
from .render import TemplateError
from .report import format_items, make_report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Draft a Word report from a JSON record and check it.")
    ap.add_argument("input", type=Path)
    ap.add_argument("--out", type=Path, help="output folder (default: data/reports)")
    args = ap.parse_args(argv)
    try:
        result = make_report(load_json(args.input), args.out or data_dir() / "reports", args.input.stem)
    except BadInput as e:
        print(f"Bad input in {args.input.name}: {e}")
        return 2
    except (LLMError, TemplateError, SettingsError) as e:
        print(f"No report was made. {e}")
        return 1
    except PermissionError as e:
        print(f"Cannot write {Path(e.filename or '').name}. If it is open in Word, close it and run again.")
        return 1
    print(format_items(result.items))
    print(f"\nStatus: {result.status}\nReport: {result.docx}\nChecks: {result.check_report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
