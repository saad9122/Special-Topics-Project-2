"""The web page and its server. Standard library only. Start it with `python main.py`."""
import json
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent import Agent
from llm import OpenRouterLLM
from tools import run_tool

PORT = 8000
PAGE = Path(__file__).with_name("index.html")


class Handler(BaseHTTPRequestHandler):
    def is_local(self):
        """Refuse other websites that try to reach the agent through the browser."""
        port = self.server.server_port
        return self.headers.get("Host") in (f"localhost:{port}", f"127.0.0.1:{port}")

    def reply(self, status, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.is_local():
            self.reply(403, {"error": "Forbidden"})
        elif self.path == "/":
            self.reply(200, PAGE.read_bytes(), "text/html")
        elif self.path == "/tasks":
            result = run_tool("list_tasks", {})
            self.reply(200 if result.ok else 500, result.output if result.ok else {"error": result.output})
        else:
            self.reply(404, {"error": "Not found"})

    def do_POST(self):
        # Browsers only let our own page send JSON here.
        if not self.is_local() or self.headers.get("Content-Type") != "application/json":
            return self.reply(403, {"error": "Forbidden"})
        if self.path != "/chat":
            return self.reply(404, {"error": "Not found"})
        try:
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["message"].strip()
        except (KeyError, TypeError, ValueError, AttributeError):
            message = ""
        if not message:
            return self.reply(400, {"error": "Send a message"})

        # Stream one JSON object per line, so the page can show each step as it happens.
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.end_headers()
        try:
            try:
                answer = Agent(OpenRouterLLM(), log=lambda text: self.send("log", text)).run(message)
            except ConnectionError:
                raise
            except Exception as error:
                answer = f"Something went wrong: {type(error).__name__}: {error}"
            self.send("answer", answer)
        except ConnectionError:
            pass  # the page was closed, so the agent stops at this step

    def send(self, kind, text):
        self.wfile.write(json.dumps({"type": kind, "text": text}).encode() + b"\n")

    def log_message(self, *args):
        pass  # keep the terminal quiet


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, True would let two copies share the port
    daemon_threads = True


def serve():
    """Open the page in the browser and serve it until Ctrl+C."""
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(f"Port {PORT} is in use. Close the other copy, or change PORT in app.py.")
    print(f"To-do agent is running at http://127.0.0.1:{PORT} (press Ctrl+C to stop)")
    webbrowser.open(f"http://127.0.0.1:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
