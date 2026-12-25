"""`relay dashboard`: every project and task, in a browser, on this computer.

A small server from the standard library. It listens on the loopback
address only, and there is no option to change that. It has no cloud side,
no account and no database of its own: what it shows comes from
dashboard_view, and what it changes goes through a `relay` command
(dashboard_actions).

Who may ask. Anything on this computer can reach a loopback port, a page
of some other website open in your browser included. So every request for
data or for a change must carry a key that is made when the dashboard
starts and is only in the address it prints. The Host and Origin must be
the dashboard's own, which stops a site that points its name at this
address. The key keeps out other websites and other users of this computer.
It does not keep out a program running as you: that program can run
`relay` itself. See docs/security.md.
"""

import argparse
import errno
import hashlib
import hmac
import json
import os
import secrets
import socketserver
import sqlite3
import sys
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import audit_ledger
import dashboard_actions
import dashboard_view
import db
import onboarding
import running
import settings
from dashboard_actions import BadRequest
from read_api import (
    ERROR_BAD_REQUEST, ERROR_FORBIDDEN, ERROR_INTERNAL, ERROR_LEDGER_UNAVAILABLE, ERROR_NOT_FOUND,
    ERROR_TASK_NOT_FOUND, TaskNotFound, error_payload,
)

LOOPBACK = "127.0.0.1"
OWN_NAMES = (LOOPBACK, "localhost")
DEFAULT_PORT = 7373
PAGE_DIR = Path(__file__).resolve().parent / "dashboard"
# The address asked for is only ever looked up here, never joined to a folder.
PAGE_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/pages.js": ("pages.js", "text/javascript; charset=utf-8"),
    "/parts.js": ("parts.js", "text/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
JSON_TYPE = "application/json; charset=utf-8"
KEY_HEADER = "X-Relay-Key"
MOST_BODY = 256 * 1024
IDLE_SECONDS = 15

RESPONSE_HEADERS = (
    ("Content-Security-Policy",
     "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
     "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cache-Control", "no-store"),
)

# One ledger connection per process (settings), so one look at a time.
_ledger = threading.Lock()
# A look taken in the middle of another process's write can fail the
# integrity check though the ledger is sound. A damaged one fails every time.
INTEGRITY_ATTEMPTS = 3


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _open_ledger() -> None:
    for attempt in range(1, INTEGRITY_ATTEMPTS + 1):
        try:
            settings.use_read_only_ledger()
            return
        except db.DatabaseCorrupt:
            if attempt == INTEGRITY_ATTEMPTS:
                raise
            time.sleep(0.05)


def read(build) -> tuple[int, dict]:
    """(HTTP status, document) of one fresh, read-only look."""
    with _ledger:
        try:
            _open_ledger()
            return HTTPStatus.OK, build()
        except BadRequest as problem:
            return HTTPStatus.BAD_REQUEST, error_payload(ERROR_BAD_REQUEST, str(problem))
        except TaskNotFound as problem:
            return HTTPStatus.NOT_FOUND, error_payload(ERROR_TASK_NOT_FOUND, str(problem))
        except db.DatabaseUnavailable as problem:
            return HTTPStatus.SERVICE_UNAVAILABLE, error_payload(ERROR_LEDGER_UNAVAILABLE, str(problem))
        except sqlite3.OperationalError as problem:
            return HTTPStatus.SERVICE_UNAVAILABLE, error_payload(
                ERROR_LEDGER_UNAVAILABLE, f"SQLite could not read the ledger ({problem}). It was not changed. "
                f"Check that {settings._db_path().parent} can be written to, then run `relay doctor`.")
        except Exception as problem:  # noqa: BLE001 - the page needs an answer it can show, not a dropped connection
            return HTTPStatus.INTERNAL_SERVER_ERROR, error_payload(ERROR_INTERNAL, f"{type(problem).__name__}: {problem}")
        finally:
            settings.close_ledger()


def _file_stamp(path: Path) -> tuple | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


def _commit_log(checkout: str) -> Path | None:
    """The file git adds a line to when the checkout's commit changes."""
    folder = Path(checkout) / ".git"
    try:
        if folder.is_file():
            folder = Path(checkout, folder.read_text()[:4096].removeprefix("gitdir:").strip())
    except (OSError, ValueError):
        return None
    return folder / "logs" / "HEAD"


class Overview:
    """The overview, built again only when something it is made from has
    changed. The page asks every few seconds, and nearly always nothing has."""

    def __init__(self, config: dict):
        self.config = config
        self.stamp = None
        self.answer = None
        self.watched: list[Path] = []
        self.ages = False  # a task was handed out, and is called quiet once two hours have passed
        self.lock = threading.Lock()

    def _now(self) -> tuple:
        ledger = settings._db_path()
        # Not the folder's listing: a process that was killed leaves its record behind.
        live = tuple(sorted((process.pid, process.task or "") for process in
                            running.alive_processes(settings.RELAY_HOME)))
        wal = _file_stamp(Path(f"{ledger}-wal"))
        return (_file_stamp(ledger), wal if wal and wal[1] else None, live, _file_stamp(settings.REGISTRY_PATH),
                tuple(_file_stamp(path) for path in self.watched), int(time.time() // 60) if self.ages else None)

    def get(self) -> tuple[int, dict]:
        with self.lock:
            if self.answer is not None and self._now() == self.stamp:
                return HTTPStatus.OK, self.answer
            before = self._now()  # taken first, so a change made while this reads is seen next time
            status, document = read(lambda: dashboard_view.overview(self.config))
            if status != HTTPStatus.OK:
                self.answer = None
                return status, document
            # A role's report arrives as a file, with nothing in the ledger yet.
            watched = [settings.TASKS_DIR / task["id"] for task in document["tasks"]
                            if task["state"] not in (dashboard_view.DONE, dashboard_view.ABANDONED)]
            # Nor does a commit in a checkout, which can put an approval out of date.
            watched += [log for log in map(_commit_log, dashboard_view.open_checkouts().values()) if log]
            ages = any(task["state"] == dashboard_view.HANDED_OUT for task in document["tasks"])
            self.answer = document
            # What is watched has changed: there is no stamp from before to hold, so look once more.
            self.stamp = before if (watched, ages) == (self.watched, self.ages) else None
            self.watched, self.ages = watched, ages
            return status, document


# ---------------------------------------------------------------------------
# Answering
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "relay-dashboard"
    sys_version = ""
    timeout = IDLE_SECONDS

    def log_message(self, format, *args):
        """Requests are not logged."""

    def do_GET(self):
        refusal = self._refusal()
        if refusal:
            self._send_error_document(HTTPStatus.FORBIDDEN, ERROR_FORBIDDEN, refusal)
            return
        path, _, query = self.path.partition("?")
        if path in PAGE_FILES:
            self._send_page_file(*PAGE_FILES[path])
            return
        config, parts = self.server.config, path.split("/")[1:]
        if path == "/api/overview":
            self._send_document(*self.server.overview.get(), extra={"read_only": self.server.read_only})
        elif path == "/api/activity":
            self._send_document(*read(dashboard_view.activity))
        elif path == "/api/health":
            self._send_document(*read(dashboard_view.health))
        elif path == "/api/settings":
            self._send_document(*read(lambda: dashboard_view.settings_view(config)))
        elif len(parts) in (3, 4, 5) and parts[:2] == ["api", "tasks"]:
            self._task(parts[2:], query, config)
        else:
            self._nothing_here()

    def _task(self, parts: list[str], query: str, config: dict):
        def build():
            task_id = dashboard_actions.task_id_of(parts[0])
            if len(parts) == 1:
                return dashboard_view.task(task_id, config)
            if parts[1:] == ["changes"]:
                named = urllib.parse.parse_qs(query).get("file")
                return dashboard_view.changes(task_id, config, named[0] if named else None)
            if len(parts) == 3 and parts[1] == "reports":
                return dashboard_view.report(task_id, urllib.parse.unquote(parts[2]), config)
            raise BadRequest("there is nothing at this address")
        self._send_document(*read(build))

    def do_POST(self):
        refusal = self._refusal()
        if refusal:
            self._send_error_document(HTTPStatus.FORBIDDEN, ERROR_FORBIDDEN, refusal)
            return
        if self.server.read_only:
            self._send_error_document(HTTPStatus.FORBIDDEN, ERROR_FORBIDDEN,
                                      "This dashboard was started with --read-only. It changes nothing.")
            return
        try:
            body, parts = self._body(), self.path.split("/")[1:]
            if self.path in dashboard_actions.ELSEWHERE:
                answer = dashboard_actions.ELSEWHERE[self.path](body)
            elif len(parts) == 4 and parts[:2] == ["api", "tasks"] and parts[3] in dashboard_actions.ON_A_TASK:
                answer = dashboard_actions.ON_A_TASK[parts[3]](dashboard_actions.task_id_of(parts[2]), body)
            else:
                self._nothing_here()
                return
        except BadRequest as problem:
            self._send_error_document(HTTPStatus.BAD_REQUEST, ERROR_BAD_REQUEST, f"{str(problem)[:1].upper()}{str(problem)[1:]}.")
            return
        except (ValueError, RuntimeError):  # a character or a path no command can be given
            self._send_error_document(HTTPStatus.BAD_REQUEST, ERROR_BAD_REQUEST,
                                      "The request holds text Relay cannot use, such as a character that is not text.")
            return
        except OSError as problem:
            self._send_error_document(HTTPStatus.INTERNAL_SERVER_ERROR, ERROR_INTERNAL, f"{type(problem).__name__}: {problem}")
            return
        self._send_document(HTTPStatus.OK, answer)

    def _body(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise BadRequest("send JSON")
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()) or int(length) > MOST_BODY:
            raise BadRequest("the request is too large, or does not say how large it is")
        try:
            body = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError):
            raise BadRequest("the request is not readable JSON") from None
        if not isinstance(body, dict):
            raise BadRequest("the request must be a JSON object")
        return body

    def _method_not_allowed(self):
        self._send_error_document(HTTPStatus.METHOD_NOT_ALLOWED, ERROR_BAD_REQUEST, "Only GET and POST are answered.",
                                  (("Allow", "GET, POST"),))

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = _method_not_allowed

    def send_error(self, code, message=None, explain=None):
        """The base class calls this for a request it could not parse."""
        if code == HTTPStatus.NOT_IMPLEMENTED:
            self._method_not_allowed()
        else:
            self._send_error_document(code, ERROR_BAD_REQUEST, "The request could not be read.")

    def _refusal(self) -> str | None:
        port = self.server.server_address[1]
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].strip().lower() not in [f"{name}:{port}" for name in OWN_NAMES]:
            return "This address answers only the dashboard's own page."
        own = [f"http://{name}:{port}" for name in OWN_NAMES]
        if any(origin.strip().lower() not in own for origin in self.headers.get_all("Origin") or []):
            return "This address answers only the dashboard's own page."
        if self.path.startswith("/api/"):
            keys = self.headers.get_all(KEY_HEADER) or []
            if len(keys) != 1 or not hmac.compare_digest(keys[0].encode(), self.server.key.encode()):
                return ("This page has no key, or an old one. Open the address `relay dashboard` printed when it "
                        "was last started.")
        return None

    def _nothing_here(self):
        self._send_error_document(HTTPStatus.NOT_FOUND, ERROR_NOT_FOUND, "There is nothing at this address.")

    def _send_page_file(self, name: str, content_type: str):
        try:
            body = (PAGE_DIR / name).read_bytes()
        except OSError:
            self._send_error_document(HTTPStatus.INTERNAL_SERVER_ERROR, ERROR_INTERNAL,
                                      f"The dashboard's file {name} is missing. Run ./setup.sh again.")
            return
        self._send(HTTPStatus.OK, content_type, body)

    def _send_document(self, status, document: dict, extra: dict | None = None):
        if status == HTTPStatus.OK and extra:
            document = {**document, **extra}
        body = json.dumps(document, default=str).encode("utf-8")
        etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
        if status == HTTPStatus.OK and self.command == "GET" and self.headers.get("If-None-Match") == etag:
            self._send(HTTPStatus.NOT_MODIFIED, JSON_TYPE, b"", (("ETag", etag),))
        else:
            self._send(status, JSON_TYPE, body, (("ETag", etag),))

    def _send_error_document(self, status, code: str, message: str, extra_headers=()):
        self._send(status, JSON_TYPE, json.dumps(error_payload(code, message)).encode("utf-8"), extra_headers)

    def _send(self, status, content_type: str, body: bytes, extra_headers=()):
        self.send_response(status)
        for name, value in (*RESPONSE_HEADERS, *extra_headers):
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, config: dict, read_only: bool = False):
        self.config = config
        self.read_only = read_only
        self.key = secrets.token_urlsafe(24)
        self.overview = Overview(config)
        super().__init__((LOOPBACK, port), Handler)

    @property
    def address(self) -> str:
        # After '#', so it is never sent in a request line or a Referer.
        return f"http://{LOOPBACK}:{self.server_address[1]}/#key={self.key}"

    def server_bind(self):
        # Not HTTPServer.server_bind, which looks the host's name up and can wait on the network.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        problem = sys.exc_info()[1]
        if not isinstance(problem, (ConnectionError, TimeoutError)):
            print(f"relay dashboard: {type(problem).__name__}: {problem}", file=sys.stderr)


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

def _listen(port: int | None, config: dict, read_only: bool) -> Server:
    """On the port asked for; with none asked for, on the usual one, or any
    free one when that is taken."""
    try:
        return Server(DEFAULT_PORT if port is None else port, config, read_only)
    except OSError as problem:
        if port is None and problem.errno == errno.EADDRINUSE:
            return Server(0, config, read_only)
        raise


def run_dashboard(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="relay dashboard", description="Every project and task in your browser. "
                                     "It runs on this computer only and needs no account.")
    parser.add_argument("--read-only", action="store_true", help="show everything, change nothing")
    parser.add_argument("--port", type=int, help=f"the port to use (default: {DEFAULT_PORT}, or a free one if it is taken)")
    parser.add_argument("--no-open", action="store_true", help="print the address, do not open a browser")
    args = parser.parse_args(argv)
    missing = [name for name, _ in PAGE_FILES.values() if not (PAGE_DIR / name).is_file()]
    if missing:
        print(f"The dashboard's files are missing from {PAGE_DIR}: {', '.join(missing)}. Run ./setup.sh again.")
        return 1
    config = settings.load_config()
    if not settings._sqlite_enabled(config):
        print("The dashboard needs the ledger (persistence_backend: sqlite). This Relay keeps its tasks in files.")
        return 1
    if not args.read_only:
        try:
            onboarding.prepare_ledger()  # a new install has none yet
        except db.DatabaseUnavailable:
            pass  # the page says what is wrong, and changes nothing
    try:
        server = _listen(args.port, config, args.read_only)
    except (OSError, OverflowError) as problem:
        print(f"Could not listen on port {args.port}: {problem}. Pick another with --port.")
        return 1
    print(f"Relay dashboard: {server.address}")
    print(f"On this computer only{', read-only' if args.read_only else ''}. The address holds this session's key. "
          f"Ctrl+C stops the dashboard; running roles go on.", flush=True)
    session = audit_ledger.agent_session()
    if session and not args.read_only:
        print(f"Started inside an agent session ({session}): decisions made here are recorded as from that session.",
              flush=True)
    if not args.no_open:
        webbrowser.open(server.address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
    finally:
        server.server_close()
    return 0
