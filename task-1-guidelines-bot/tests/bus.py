"""Runs this task's subsystem as the hub does: a real process, JSON lines, and a stand-in model on 127.0.0.1."""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent


class Model:
    """reply(system, user) gives the text to answer with, or None for an HTTP 500."""

    def __init__(self, reply):
        self.prompts = prompts = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self.path.endswith("/chat/completions"):
                    return self.send_error(404)  # not Ollama
                system, user = (m["content"] for m in body["messages"])
                prompts.append(user)
                text = reply(system, user)
                if text is None:
                    return self.send_error(500)
                out = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                                  "choices": [{"index": 0, "finish_reason": "stop",
                                               "message": {"role": "assistant", "content": text}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Subsystem:
    def __init__(self, module: str, data_dir: Path, model_url: str):
        self.data_dir = data_dir
        data_dir.mkdir()
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
        env |= {"KCOMMON_NO_DOTENV": "1", "PYTHONUTF8": "1", "DATA_DIR": str(data_dir),
                **{name: str(data_dir) for name in ("TMPDIR", "TEMP", "TMP")}}
        for slot in ("PRIMARY", "CHECKER"):
            env |= {f"{slot}_BASE_URL": model_url, f"{slot}_API_KEY": "none", f"{slot}_MODEL": "stand-in"}
        self.process = subprocess.Popen([sys.executable, "-B", "-m", module], cwd=TASK, env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.timer = threading.Timer(90, self.process.kill)  # a hang fails the test instead of blocking it
        self.timer.start()
        self.ready = self._read()

    def _read(self) -> dict:
        return json.loads(self.process.stdout.readline())

    def ask(self, op: str, **data) -> dict:
        self.process.stdin.write(json.dumps({"id": "j1", "op": op, "data": data}).encode() + b"\n")
        self.process.stdin.flush()
        reply = self._read()
        assert reply.pop("id") == "j1"
        return reply

    def close(self) -> int:
        """End of input means exit. Returns the exit code."""
        self.process.stdin.close()
        code = self.process.wait(20)
        self.timer.cancel()
        self.process.stdout.close()
        return code

    def left_on_disk(self) -> dict:
        return {p.relative_to(self.data_dir).as_posix(): p.read_bytes()
                for p in self.data_dir.rglob("*") if p.is_file()}
