"""Dashboard server.

http://localhost:8765 is for this computer and needs no login.
Port 8766 is for clients and always asks for a login. Only 8766 may be connected to the internet.
"""
import base64
import hmac
import json
import re
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import accounts
import api
import scheduler
from notifier import read_settings

PORT = 8765
CLIENT_PORT = 8766
CLIENT_USER = "client"
PAGE = Path(__file__).with_name("dashboard.html")
PAGES = {"/": PAGE, "/login": PAGE.with_name("login.html"), "/backend": PAGE.with_name("backend.html")}
LOGO = PAGE.with_name("logo.svg")  # anyone may see it, so the login page can show it


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # so a second copy is detected on Windows
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    """For this computer: no login needed."""
    local = True

    def reply(self, status, body, content_type="application/json", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, status, data, headers=()):
        self.reply(status, json.dumps(data, ensure_ascii=False, indent=1).encode(), headers=headers)

    def reply_page(self, path):
        self.reply(200, PAGES[path].read_bytes(), "text/html", [("X-Frame-Options", "DENY")])

    @property
    def token(self):
        match = re.search(r"(?:^|;\s*)session=([\w-]+)", self.headers.get("Cookie", ""))
        return match and match.group(1)

    def allowed(self, path):
        port = self.server.server_port
        return self.headers.get("Host") in (f"localhost:{port}", f"127.0.0.1:{port}")

    def refuse(self, path):
        self.reply_json(403, {"error": "Only this computer can use this address"})

    def read_body(self):
        length = self.headers.get("Content-Length", "0")
        if not length.isdigit() or int(length) > 10_000:
            raise ValueError
        body = json.loads(self.rfile.read(int(length)) or "{}")
        if not isinstance(body, dict):
            raise ValueError
        return body

    def answer(self, method):
        url = urlsplit(self.path)
        path = url.path.rstrip("/") or "/"
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            return self.reply_json(403, {"error": "Requests from other websites are not allowed"})
        if not self.allowed(path):
            return self.refuse(path)
        if method == "GET" and path == "/logo.svg":
            return self.reply(200, LOGO.read_bytes(), "image/svg+xml")
        if method == "GET" and path in PAGES and (self.local or path != "/backend"):
            return self.reply_page(path)
        try:
            params = dict(parse_qsl(url.query)) if method == "GET" else self.read_body()
        except ValueError:
            return self.reply_json(400, {"error": "The request could not be read"})
        headers = []
        try:
            account = accounts.handle(method, path, params, self.token)
            if account:
                status, data, token = account
                if token is not None:
                    age = accounts.SESSION_DAYS * 86400 if token else 0
                    secure = "" if self.local else "; Secure"
                    headers = [("Set-Cookie", f"session={token}; Path=/; Max-Age={age}; HttpOnly; SameSite=Lax{secure}")]
            else:
                status, data = api.handle(method, path, params, self.local)
        except Exception:
            traceback.print_exc()
            status, data = 500, {"error": "Something went wrong on the server"}
        self.reply_json(status, data, headers)

    def do_GET(self):
        self.answer("GET")

    def do_POST(self):
        self.answer("POST")

    def log_message(self, *args):
        pass


class ClientHandler(Handler):
    """For the internet: people log in by email or Google. Until either is set up, the shared client password is used."""
    local = False
    password = ""

    def allowed(self, path):
        expected = "Basic " + base64.b64encode(f"{CLIENT_USER}:{self.password}".encode()).decode()
        if self.password and hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
            return True
        return accounts.login_ready() and (path in (*accounts.LOGIN_PATHS, "/logo.svg") or accounts.logged_in(self.token))

    def refuse(self, path):
        if not accounts.login_ready():
            self.reply(401, b"", headers=[("WWW-Authenticate", 'Basic realm="Tender dashboard"')])
        elif path.startswith("/api"):
            self.reply_json(401, {"error": "Log in first"})
        else:
            self.reply_page("/login")


def start_client_server():
    ClientHandler.password = read_settings().get("client_password", "")
    client_server = Server(("127.0.0.1", CLIENT_PORT), ClientHandler)
    threading.Thread(target=client_server.serve_forever, daemon=True).start()


def start():
    """Starts the dashboard. Returns None if it is already running."""
    sys.stdout.reconfigure(errors="replace")  # some consoles cannot show every letter
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        return None
    start_client_server()
    threading.Thread(target=scheduler.run_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    url = f"http://localhost:{PORT}"
    server = start()
    webbrowser.open(url)
    if server is None:
        sys.exit(f"The dashboard is already running at {url}")
    print(f"Dashboard: {url}  (close this window to stop)", flush=True)
    server.serve_forever()
