"""Serve the invented sites on this computer, one port per firm. Used by tests and the demo only."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixture_sites"
FIRMS = ("northbank", "ferngrove", "halewood", "marlstone", "pivotline")


class Server:
    """routes: path -> (status, headers, body bytes). Anything else comes from the folder, or is 404."""

    def __init__(self, folder=None, routes=None):
        self.folder, self.routes, self.hits, self.agents = folder, routes or {}, [], []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                server.hits.append(self.path)
                server.agents.append(self.headers.get("User-Agent"))
                status, headers, body = server.answer(self.path)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def answer(self, path):
        html = {"Content-Type": "text/html; charset=utf-8"}
        if path in self.routes:
            return self.routes[path]
        if self.folder:
            forced = self.folder / "status.json"
            if forced.exists():
                code = json.loads(forced.read_text(encoding="utf-8")).get(path)
                if code:
                    return code, html, b"refused"
            name = path.split("?")[0].strip("/")
            if name == "robots.txt" and (self.folder / name).is_file():
                return 200, {"Content-Type": "text/plain"}, (self.folder / name).read_bytes()
            page = self.folder / name / "index.html"
            if ".." not in name and page.is_file():
                return 200, html, page.read_bytes()
        return 404, html, b"not found"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def start_firms():
    return {name: Server(FIXTURES / name) for name in FIRMS}
