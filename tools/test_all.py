"""Run every test suite, each from its own folder.   python tools/test_all.py"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    subprocess.run([sys.executable, str(ROOT / "tools" / "sync_shared.py"), "--check"])
    failed = []
    for folder in [ROOT / "shared", ROOT / "hub", *sorted(ROOT.glob("task-*")), ROOT]:
        print(f"\n== {folder.name}", flush=True)
        if subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=folder).returncode:
            failed.append(folder.name)
    print("\nFailed: " + ", ".join(failed) if failed else "\nAll suites passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
