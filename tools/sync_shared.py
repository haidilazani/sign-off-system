"""Copy shared/kcommon into every task folder.   python tools/sync_shared.py [--check]"""
import filecmp
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "shared" / "kcommon"


def main() -> int:
    stale = []
    for task in sorted(ROOT.glob("task-*")):
        dst = task / "kcommon"
        names = [p.name for p in SRC.glob("*.py")]
        same = dst.is_dir() and {p.name for p in dst.glob("*.py")} == set(names) and \
            not any(filecmp.cmpfiles(SRC, dst, names, shallow=False)[1:])
        if same:
            continue
        stale.append(task.name)
        if "--check" not in sys.argv:
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("__pycache__"))
    print(("Out of date: " if "--check" in sys.argv else "Synced: ") + (", ".join(stale) or "nothing"))
    return 1 if stale and "--check" in sys.argv else 0


if __name__ == "__main__":
    sys.exit(main())
