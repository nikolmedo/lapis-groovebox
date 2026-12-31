"""The web panel: static files, a JSON command endpoint, live events and downloads.

Every request except the login page needs the cookie given in exchange for the
access code shown on the device, since the panel can turn the microphone on.
"""

import hmac
import json
import re
import secrets
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from . import i18n, paths
from .app import Refused
from .mpk import LEARNABLE

_STATIC = Path(__file__).with_name("web")
_FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/icon.svg": ("icon.svg", "image/svg+xml")}
_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac",
          ".mid": "audio/midi", ".zip": "application/zip", ".json": "application/json"}
_MAX_JSON = 4 << 20
_MAX_AUDIO = 64 << 20
_TRIES, _TRY_WINDOW = 8, 60  # wrong codes accepted per minute, from everyone together
_COOKIE = "groovebox"
_MAX_STREAMS = 12


class _Access:
    """Sessions last until the app closes or the code changes."""

    def __init__(self, app):
        self.app, self.lock = app, threading.Lock()
        self.tokens, self.failures = {}, []

    def login(self, pin):
        """A token, None for a wrong code, or False when there were too many."""
        with self.lock:
            now = time.monotonic()
            self.failures = [t for t in self.failures if now - t < _TRY_WINDOW]
            if len(self.failures) >= _TRIES:
                return False
            if not hmac.compare_digest(str(pin).encode(), self.app.pin.encode()):
                self.failures.append(now)
                return None
            token = secrets.token_urlsafe(32)
            self.tokens[token] = self.app.pin
            return token

    def allows(self, cookie_header):
        found = re.search(rf"(?:^|;\s*){_COOKIE}=([\w-]+)", cookie_header or "")
        return bool(found) and self.tokens.get(found.group(1)) == self.app.pin


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    app = access = streams = None

    def log_message(self, *_):
        pass

    def _reply(self, status, body=b"", kind="application/json", headers=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8" if kind.startswith("text")
                         else kind)
        self.send_header("Content-Length", str(len(body)))
        self._secure()
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _secure(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")

    def _allowed(self):
        if self.access.allows(self.headers.get("Cookie")):
            return True
        self.close_connection = True  # a body may be left unread
        self._reply(401, {"error": "login"})
        return False

    def _body(self, limit):
        """The request body, or None after answering that it is not acceptable."""
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not 0 <= size <= limit:
            self.close_connection = True
            self._reply(413, {"error": "size"})
            return None
        return self.rfile.read(size)

    # Reading

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path in _FILES:
            name, kind = _FILES[path]
            self._reply(200, (_STATIC / name).read_bytes(), kind)
        elif path == "/api/language":  # the login page needs it too
            self._reply(200, {"language": self.app.language, "texts": {
                **i18n.TABLES[i18n.FALLBACK], **i18n.TABLES[self.app.language]}})
        elif not path.startswith("/api/"):
            self._reply(404, {"error": "missing"})
        elif self._allowed():
            if path == "/api/events":
                self._events()
            elif path == "/api/catalog":
                with self.app.lock:
                    self._reply(200, {"families": self.app.catalog.families,
                                      "learnable": LEARNABLE})
            elif path == "/api/files":
                self._reply(200, {kind: paths.listing(kind) for kind in paths.KINDS})
            elif path.startswith("/api/files/"):
                self._download(path)
            else:
                self._reply(404, {"error": "missing"})

    do_HEAD = do_GET

    def _download(self, path):
        parts = path.split("/")
        file = paths.resolve(parts[3], parts[4]) if len(parts) == 5 else None
        if not file:
            self._reply(404, {"error": "missing"})
            return
        size, start, end = file.stat().st_size, 0, None
        wanted = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if wanted and int(wanted[1]) < size:  # players seek with ranges
            start = int(wanted[1])
            end = min(size - 1, int(wanted[2])) if wanted[2] else size - 1
        last = size - 1 if end is None else end
        length = max(0, last - start + 1)
        inline = "play" in urlsplit(self.path).query
        self.send_response(200 if end is None else 206)
        self.send_header("Content-Type", _TYPES[file.suffix.lower()])
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if end is not None:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Disposition", f"{'inline' if inline else 'attachment'}; "
                                                f"filename*=UTF-8''{quote(file.name)}")
        self._secure()
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(file, "rb") as source:
            source.seek(start)
            while length > 0 and (block := source.read(min(length, 1 << 16))):
                self.wfile.write(block)
                length -= len(block)

    def _events(self):
        """Server-sent events: `state` when something changes, `position` while it moves."""
        if not self.streams.acquire(blocking=False):
            self._reply(503, {"error": "busy"})
            return
        try:
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self._secure()
            self.end_headers()
            seen, last, beat = None, None, time.monotonic()
            while self.access.allows(self.headers.get("Cookie")):
                if seen != self.app.revision:
                    seen = self.app.revision
                    self._event("state", self.app.state())
                position = self.app.position()
                if position != last:
                    last = position
                    self._event("position", position)
                elif time.monotonic() - beat > 10:
                    self.wfile.write(b": still here\n\n")
                else:
                    with self.app.changed:
                        self.app.changed.wait_for(lambda: self.app.revision != seen,
                                                  0.08 if position["playing"] else 0.4)
                    continue
                beat = time.monotonic()
                time.sleep(0.06)
        except OSError:
            pass  # the page was closed
        finally:
            self.streams.release()

    def _event(self, name, data):
        self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())

    # Writing

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/login", "/api/do"):
            self.close_connection = True
            self._reply(404, {"error": "missing"})
            return
        if path == "/api/do" and not self._allowed():
            return
        # Requiring JSON makes browsers ask before another site can send this.
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.close_connection = True
            self._reply(415, {"error": "type"})
            return
        body = self._body(_MAX_JSON)
        if body is None:
            return
        try:
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            self._reply(400, {"error": "json"})
            return
        if path == "/api/login":
            self._login(data)
            return
        command = data.pop("do", "")
        try:
            self.app.do(str(command), **data)
            self._reply(200, {"ok": True})
        except Refused as error:
            self._reply(400, {"error": self.app.t(str(error))})
        except (TypeError, ValueError, KeyError, IndexError):
            self._reply(400, {"error": self.app.t("error_unknown")})
        except (OSError, RuntimeError) as error:
            print(command, repr(error), flush=True)
            self._reply(500, {"error": self.app.t("error_failed")})

    def _login(self, data):
        token = self.access.login(data.get("pin", ""))
        if token:
            self._reply(200, {"ok": True}, headers=[(
                "Set-Cookie", f"{_COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/")])
        else:
            self._reply(429 if token is False else 403, {"error": "pin"})

    def do_PUT(self):
        """Upload: /api/upload/<projects or samples>/<name>"""
        parts = unquote(urlsplit(self.path).path).split("/")
        if not self._allowed():
            return
        if len(parts) != 5 or parts[1:3] != ["api", "upload"] \
                or parts[3] not in ("projects", "samples"):
            self.close_connection = True
            self._reply(404, {"error": "missing"})
            return
        try:
            if parts[3] == "projects":
                body = self._body(_MAX_JSON)
                if body is not None:
                    self._reply(200, {"name": self.app.add_project(parts[4], body)})
            else:
                self._upload_sample(parts[4])
        except Refused as error:
            self._reply(400, {"error": self.app.t(str(error))})

    def _upload_sample(self, name):
        size = int(self.headers.get("Content-Length") or -1)
        if not 0 < size <= _MAX_AUDIO:
            self.close_connection = True
            self._reply(413, {"error": "size"})
            return
        if shutil.disk_usage(paths.DATA).free < size * 4:
            self.close_connection = True
            self._reply(507, {"error": self.app.t("error_failed")})
            return
        with tempfile.NamedTemporaryFile(dir=paths.DATA, prefix=".upload-") as file:
            while size > 0 and (block := self.rfile.read(min(size, 1 << 16))):
                file.write(block)
                size -= len(block)
            file.flush()
            self._reply(200, {"name": self.app.add_sample(name, file.name)})


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # clients that go away are not worth a traceback


def start(app, port, host="0.0.0.0"):
    """Serve in the background. Tries the next ports if this one is taken."""
    handler = type("Handler", (_Handler,), {
        "app": app, "access": _Access(app), "streams": threading.Semaphore(_MAX_STREAMS)})
    for candidate in range(port, port + 5) if port else (0,):
        try:
            server = _Server((host, candidate), handler)
            break
        except OSError as error:
            print(f"web panel on port {candidate}:", error, flush=True)
    else:
        return None
    app.web_port = server.server_address[1]
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()
    print(f"web panel on http://{app.web_address()}", flush=True)
    return server
