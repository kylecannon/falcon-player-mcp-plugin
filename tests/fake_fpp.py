"""A fake FPP for tests.

Answers each route from one file under fixtures/replies/, named
METHOD__path with slashes turned into underscores, for example
GET__api_fppd_status.json. Later tests add a file per route. A route whose
reply is plain text, such as a log file, is a .txt file instead. Every
request received is logged in `requests`, and its body with its
Content-Type in `bodies`.

A reply set with set_reply may be a function of (method, path, body bytes)
that returns the reply, or (status, reply); keep_playlist uses that to make
one playlist's route behave like FPP's store for write tests.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

REPLIES = Path(__file__).parent / "fixtures" / "replies"


def route_file(method: str, path: str) -> str:
    return f"{method}__{path.strip('/').replace('/', '_')}.json"


SECTIONS = ("leadIn", "mainPlaylist", "leadOut")


def with_info(playlist: dict) -> dict:
    """The playlist as FPP's GET returns it: playlistInfo worked out from the items."""
    out = json.loads(json.dumps(playlist))
    info: dict = {}
    for key in SECTIONS:
        items = [e for e in out.get(key) or [] if isinstance(e, dict)]
        info[f"{key}_items"] = len(items)
        info[f"{key}_duration"] = sum(float(e.get("duration") or 0) for e in items)
    info["total_items"] = sum(info[f"{k}_items"] for k in SECTIONS)
    info["total_duration"] = sum(info[f"{k}_duration"] for k in SECTIONS)
    out["playlistInfo"] = info
    return out


class FakeFpp:
    def __init__(self, replies_dir: Path = REPLIES):
        self.replies_dir = replies_dir
        self.requests: list[tuple[str, str]] = []
        self.bodies: list[tuple[str, str, bytes, str | None]] = []  # method, path, body, Content-Type
        self.overrides: dict[str, object] = {}
        self.hang_seconds = 0.0
        self.redirect_to: str | None = None
        self.refuse: dict[str, int] = {}  # path (or prefix ending in *) -> HTTP status, such as 401 or 503 when a UI password is on
        self.authorizations: list[str | None] = []
        self.password: str | None = None  # set to turn FPP's UI password on
        self._server: ThreadingHTTPServer | None = None

    def set_reply(self, method: str, path: str, body: object) -> None:
        self.overrides[route_file(method, path)] = body

    def keep_playlist(self, name: str, initial: dict | None = None) -> dict:
        """Serve /api/playlist/<name> from a store, as FPP does: POST saves the
        body, GET returns it with playlistInfo worked out again, DELETE removes
        it. Returns the store, {"playlist": dict or None}, so a test can change
        it between two reads."""
        store: dict = {"playlist": json.loads(json.dumps(initial)) if initial else None}
        path = f"/api/playlist/{name}"

        def get(method, path, body):
            if store["playlist"] is None:
                return 404, {"Status": "Error", "Message": f"Playlist not found: {name}"}
            return with_info(store["playlist"])

        def post(method, path, body):
            store["playlist"] = json.loads(body)
            return with_info(store["playlist"])

        def delete(method, path, body):
            if store["playlist"] is None:
                return 404, {"Status": "Error", "Message": f"Playlist not found: {name}"}
            store["playlist"] = None
            return {"Status": "OK", "Message": ""}

        self.set_reply("GET", path, get)
        self.set_reply("POST", path, post)
        self.set_reply("DELETE", path, delete)
        return store

    def _authorized(self, headers) -> bool:
        """Basic auth as FPP does it: users admin and fpp share one password."""
        try:
            kind, token = (headers.get("Authorization") or "").split(" ", 1)
            user, _, password = base64.b64decode(token).decode().partition(":")
        except ValueError:
            return False
        return kind == "Basic" and user in ("admin", "fpp") and password == self.password

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                path = unquote(self.path.split("?")[0])
                fake.requests.append((self.command, self.path))
                fake.authorizations.append(self.headers.get("Authorization"))
                length = int(self.headers.get("Content-Length") or 0)
                data = self.rfile.read(length) if length else b""
                fake.bodies.append((self.command, path, data, self.headers.get("Content-Type")))
                if fake.password is not None and not fake._authorized(self.headers):
                    body = b'{"status":"ERROR","message":"Unauthorized"}'
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="Falcon Player"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if fake.hang_seconds:
                    time.sleep(fake.hang_seconds)
                if fake.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", fake.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                ctype = "application/json"
                refused = next(
                    (c for k, c in fake.refuse.items() if k == path or (k.endswith("*") and path.startswith(k[:-1]))),
                    None,
                )
                if refused is not None:
                    body, status = b'{"status":"ERROR"}', refused
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                name = route_file(self.command, path)
                text_file = fake.replies_dir / (name.removesuffix(".json") + ".txt")
                if name in fake.overrides:
                    reply, status = fake.overrides[name], 200
                    if callable(reply):
                        reply = reply(self.command, path, data)
                        if isinstance(reply, tuple):
                            status, reply = reply
                    body = (reply if isinstance(reply, str) else json.dumps(reply)).encode()
                    if isinstance(reply, str):
                        ctype = "text/plain"
                elif (fake.replies_dir / name).exists():
                    body, status = (fake.replies_dir / name).read_bytes(), 200
                elif text_file.exists():
                    body, status, ctype = text_file.read_bytes(), 200, "text/plain"
                else:
                    body, status = b'{"status":"ERROR","message":"not found"}', 404
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            do_GET = do_POST = do_DELETE = do_PUT = _serve

            def log_message(self, *args) -> None:
                pass

        return Handler

    def start(self) -> str:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        host, port = self._server.server_address
        return f"{host}:{port}"

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
