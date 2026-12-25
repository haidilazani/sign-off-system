"""Run the whole chain on the sample PDFs with no model and no internet.

    python tools/dry_run.py            results go to dry-run/

A small stand-in answers in place of the AI model, and it only knows the Task 2 samples. So this proves the
plumbing (files, checks, table, Word reports, messages). It says nothing about how well a real model does.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK2, TASK3 = ROOT / "task-2-file-extraction", ROOT / "task-3-report-drafter"
EXPECTED = json.loads((TASK2 / "samples" / "expected.json").read_text(encoding="utf-8"))


def answer(system: str, user: str) -> dict:
    if "<document>" in user:
        for e in EXPECTED.values():
            if e["project_name"] and e["project_name"] in user:
                return {k: e[k] for k in ("project_name", "report_date", "doc_type", "values")} | {"unsure": False}
        return {"doc_type": "unknown", "unsure": True, "unsure_reason": "the stand-in only knows the samples"}
    if system.startswith("You draft"):
        d = json.loads(user.split("INPUTS\n", 1)[1])
        lines = [f"The {v['field_name']} is {v['value']}{'' if v['unit'] == 'count' else ' ' + v['unit']}."
                 for v in d["values"]]
        return {"project_summary": f"This {d['document_type']} is for {d['project_name']}, dated {d['date']}.",
                "key_results": " ".join(lines),
                "observations": "No further observations were supplied.",
                "limitations": "All figures are Illustrative. A person must review this report before it is used."}
    ok = {"passed": True, "reason": "stand-in, nothing was judged"}
    return {k: ok for k in ("values_present", "units_match", "nothing_added", "headings_filled")}


class StandIn(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self.path.endswith("/chat/completions"):  # kcommon asks an Ollama-only question first
            return self.send_error(404)
        system, user = (m["content"] for m in body["messages"])
        out = json.dumps({
            "id": "stand-in", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": json.dumps(answer(system, user))}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


def run(out: Path) -> dict:
    """Drop every sample into an inbox, run both programs once, and return where things are."""
    server = HTTPServer(("127.0.0.1", 0), StandIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    inbox = out / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    for pdf in (TASK2 / "samples").glob("*.pdf"):
        shutil.copyfile(pdf, inbox / pdf.name)
        os.utime(inbox / pdf.name, (1_700_000_000, 1_700_000_000))  # old enough not to look half-copied
    env = {**os.environ, "PYTHONUTF8": "1", "KCOMMON_NO_DOTENV": "1", "INBOX_DIR": str(inbox),
           "LOCAL_TABLE_DIR": str(out / "table")}
    for slot in ("PRIMARY", "FALLBACK", "CHECKER"):
        env |= {f"{slot}_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1", f"{slot}_MODEL": "stand-in",
                f"{slot}_API_KEY": "none"}
    codes = []
    try:
        for folder, module, data in ((TASK2, "file_extraction.watch", "task2"), (TASK3, "report_drafter.chain", "task3")):
            print(f"\n--- {module} --once", flush=True)
            codes.append(subprocess.run([sys.executable, "-m", module, "--once"], cwd=folder,
                                        env={**env, "DATA_DIR": str(out / data)}).returncode)
    finally:
        server.shutdown()
    return {"codes": codes, "table": out / "table" / "extractions.csv", "reports": out / "task3" / "reports"}


def main() -> int:
    out = ROOT / "dry-run"
    if out.exists():
        shutil.rmtree(out)
    result = run(out)
    print(f"\nTable:   {result['table']}\nReports: {result['reports']}")
    return max(result["codes"])


if __name__ == "__main__":
    sys.exit(main())
