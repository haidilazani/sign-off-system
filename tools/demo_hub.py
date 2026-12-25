"""Try the whole hub without installing a model.   python tools/demo_hub.py

The hub, the encryption and the four subsystems are real. The model is a small stand-in that knows the Task 2
samples and quotes your documents. Everything it stores goes to a temporary folder that is removed at the end.
"""
import io
import json
import os
import re
import signal
import socket
import sys
import tempfile
import threading
from collections import Counter
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "hub")]

import dry_run  # noqa: E402
from secure_hub import config  # noqa: E402
from secure_hub.__main__ import run  # noqa: E402

LABEL = re.compile(r"^\[(.+) \| p\. (\d+)\]$", re.MULTILINE)
SMALL_WORDS = frozenset("a an and are at by do does for from how in is it of on or the to was what when where which "
                        "who with".split())


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in SMALL_WORDS}


def _pieces(text: str) -> list[str]:
    """Sentences, and the cells of tables, whose lines the excerpts have run together: "... 150 kPa Depth to ..."."""
    text = re.sub(r"(\d [^\s\d]{1,5}) (?=[A-Z])", r"\1\n", " ".join(text.split()))
    return re.split(r"\n|(?<=[.!?]) (?=[A-Z])", text)


def quote_best(system: str, user: str) -> str:
    """The sentence or table line in the excerpts that fits the question best, with its page."""
    excerpts, _, question = user.rpartition("Question:")
    parts = LABEL.split(excerpts)[1:]  # doc, page, text, doc, page, text, ...
    wanted = _words(question)
    pieces = [(piece, doc, page) for doc, page, text in zip(parts[::3], parts[1::3], parts[2::3])
              for piece in _pieces(text)]
    common = Counter(w for piece, _, _ in pieces for w in wanted & _words(piece))

    def fit(candidate) -> tuple:
        """Rare words say more than common ones. Then a figure beats none, and short beats long."""
        piece = candidate[0]
        return (sum(1 / common[w] for w in wanted & _words(piece)), any(c.isdigit() for c in piece), -len(piece))

    best = max(pieces, key=fit, default=None)
    if best is None or not fit(best)[0]:
        refusal = re.search(r"reply with exactly: (.+)", system)
        return refusal.group(1) if refusal else "Not found."
    piece, doc, page = best
    return f"{_trimmed(piece, wanted)[:400]} ({doc}, p. {page})"


def _trimmed(piece: str, wanted: set[str]) -> str:
    """Without the table heading in front: starts at the capital letter nearest before the first match."""
    words = piece.split()
    match = next(i for i, w in enumerate(words) if wanted & _words(w))
    start = next((i for i in range(match, -1, -1) if words[i][0].isupper()), 0)
    return " ".join(words[start:])


class DemoModel(dry_run.StandIn):
    """Document questions need plain text; everything else is answered by the stand-in of the dry run."""

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        messages = json.loads(raw).get("messages") or []
        system, user = (m["content"] for m in messages) if len(messages) == 2 else ("", "")
        if not system.startswith("You answer questions using ONLY"):
            self.rfile = io.BytesIO(raw)
            return super().do_POST()
        out = json.dumps({
            "id": "stand-in", "object": "chat.completion", "created": 0, "model": "stand-in",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": quote_best(system, user)}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
        self.close_connection = True


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so the temporary folder is removed then too
    model = ThreadingHTTPServer(("127.0.0.1", 0), DemoModel)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="sign-off-demo-") as home:
        env = {"HUB_HOME": home, "HUB_PORT": os.environ.get("HUB_PORT") or str(free_port())}
        for slot in config.SLOTS:
            env |= {f"{slot}_BASE_URL": f"http://127.0.0.1:{model.server_port}/v1", f"{slot}_MODEL": "stand-in"}
        print("DEMO. The answers come from a stand-in, NOT from a real AI model. It only recognises the sample\n"
              f"PDFs in {ROOT / 'task-2-file-extraction' / 'samples'}\n"
              "and answers questions by quoting a sentence. Do not judge quality by it.\n"
              "Make up a username and a password of 10 characters or more. Everything is deleted when you stop the demo.\n")
        try:
            run(config.load(env))
        except config.ConfigError as e:
            print(f"Not started: {e}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
