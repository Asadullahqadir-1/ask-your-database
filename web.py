"""Usage: python web.py shop.db   then open http://localhost:8000"""
import json
import sys
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from askdb import MAX_ROWS, answer, open_safely, schema, tables
from llm import explain, run_cli

PORT = 8000
MAX_QUESTION = 2000
PAGE = Path(__file__).with_name("page.html")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not self.from_this_computer():
            return
        if self.path == "/tables":
            with closing(open_safely(self.server.database)) as db:
                return self.reply(200, [{"name": n, "columns": c, "rows": r} for n, c, r in tables(db)])
        if self.path != "/":
            return self.reply(404, {"error": "Not found."})
        self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")

    def do_POST(self):
        if not self.from_this_computer():
            return
        # Other websites cannot send this type here, so they cannot ask questions behind your back
        if self.path != "/ask" or self.headers.get_content_type() != "application/json":
            return self.reply(404, {"error": "Not found."})
        try:
            size = min(int(self.headers.get("Content-Length", 0)), 4 * MAX_QUESTION + 100)
            question = json.loads(self.rfile.read(size))["question"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, {"error": "Send a question."})
        if not question or len(question) > MAX_QUESTION:
            return self.reply(400, {"error": f"Type a question of up to {MAX_QUESTION} characters."})
        try:
            with closing(open_safely(self.server.database)) as db:
                sql, columns, rows = answer(db, question)
        except Exception as e:
            message = explain(e)
            if message is None:
                raise
            return self.reply(502, {"error": message})
        shown = [[v if v is None else str(v) for v in row] for row in rows[:MAX_ROWS]]
        self.reply(200, {"sql": sql, "columns": columns, "rows": shown, "more": len(rows) > MAX_ROWS})

    def from_this_computer(self) -> bool:
        """Refuse a website that points its own address at this computer to read the replies."""
        name = self.headers.get("Host", "").rsplit(":", 1)[0]
        if name in ("localhost", "127.0.0.1"):
            return True
        self.reply(403, {"error": "Open this page as http://localhost."})
        return False

    def reply(self, status: int, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass  # questions can be private, so nothing is logged


def make_server(database: str, port: int = PORT) -> ThreadingHTTPServer:
    with closing(open_safely(database)) as db:
        if not schema(db):
            raise ValueError(f"{database} has no tables.")
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.database = database
    return server


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    server = make_server(sys.argv[1])
    print(f"Open http://localhost:{PORT} (press Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run_cli(main)
