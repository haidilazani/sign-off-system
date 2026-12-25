"""Where PDFs are dropped: a folder on this computer."""
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from kcommon.settings import TASK_ROOT, get

SETTLE_S = 2.0  # a file must keep its size and time this long before it is read


class NotReady(Exception):
    """The file is still being written. Leave it for the next check."""


@dataclass(frozen=True)
class SourceFile:
    id: str
    name: str
    version: str  # changes when the content does, so an edited file is looked at again
    link: str


class Source:
    def __init__(self, folder: Path):
        self.folder = Path(folder).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.label = f"folder {self.folder}"
        self._last: Dict[str, SourceFile] = {}

    def _look(self) -> Dict[str, SourceFile]:
        found = {}
        for path in sorted(self.folder.iterdir()):
            if path.suffix.lower() != ".pdf" or path.name.startswith("."):
                continue
            try:
                if path.is_file():
                    found[str(path)] = self._describe(path)
            except FileNotFoundError:
                pass  # removed while we were looking
        return found

    @staticmethod
    def _describe(path: Path) -> SourceFile:
        s = path.stat()
        return SourceFile(str(path), path.name, f"{s.st_size}:{s.st_mtime_ns}", path.as_uri())

    def list(self) -> List[SourceFile]:
        """Files that did not change between two looks. The wait happens only when something is new."""
        now = self._look()
        if now != self._last:
            before = now
            time.sleep(SETTLE_S)
            now = self._look()
            self._last = {k: f for k, f in now.items() if before.get(k) == f}
        return [*self._last.values()]

    def read(self, f: SourceFile) -> bytes:
        path = Path(f.id)
        try:
            content = path.read_bytes()
            unchanged = self._describe(path) == f
        except FileNotFoundError:
            raise NotReady from None
        if not unchanged:
            raise NotReady
        return content


def open_source() -> Source:
    folder = Path(get("INBOX_DIR", "inbox"))
    return Source(folder if folder.is_absolute() else TASK_ROOT / folder)
