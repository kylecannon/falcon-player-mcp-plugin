"""api.php under PHP's own web server: what it passes on, and who may change things.

Skipped without PHP (with its curl extension); nothing here stands in for it."""

import contextlib
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

from playlist_stock import SONGS, idle, stock, three_songs
from serving import HEADERS, call, free_port, serve_http, wait_for

PHP = shutil.which("php")
pytestmark = pytest.mark.skipif(PHP is None, reason="php is not installed, so api.php was not run")
TESTS = Path(__file__).parent
TOKEN = "a-token-for-these-tests"


@contextlib.contextmanager
def api_php(tmp_path, server_port: int, **settings: str):
    """The URL of the plugin's route, forwarding to server_port instead of the real port."""
    copy = tmp_path / "api.php"
    source = (TESTS.parent / "api.php").read_text()
    copy.write_text(source.replace("127.0.0.1:8765", f"127.0.0.1:{server_port}"))
    port = free_port()
    proc = subprocess.Popen([PHP, "-S", f"127.0.0.1:{port}", str(TESTS / "api_php_router.php")],
                            env={"PATH": os.environ["PATH"], "API_PHP": str(copy), **settings}, stderr=subprocess.DEVNULL)
    try:
        wait_for(port)
        yield f"http://127.0.0.1:{port}/api/plugin/fpp-mcp/mcp"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
def recorder():
    """A local server that records each request and answers 202 with a fixed reply."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((dict(self.headers.items()), self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "11")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.seen = seen
    yield server
    server.shutdown()
    server.server_close()


def test_it_passes_on_the_body_and_mcp_headers_and_returns_the_reply(recorder, tmp_path):
    with api_php(tmp_path, recorder.server_port) as url:
        resp = httpx.post(url, content=b'{"a": "\xc3\xa9"}', headers={
            **HEADERS, "Mcp-Protocol-Version": "2025-11-25", "Mcp-Method": "tools/call", "Authorization": "Basic eDp5",
            "X-FPP-MCP-Token": TOKEN, "X-FPP-Writes": "allowed"})
    assert (resp.status_code, resp.json()) == (202, {"ok": True})
    [(headers, body)] = recorder.seen
    headers = {k.lower(): v for k, v in headers.items()}
    assert body == b'{"a": "\xc3\xa9"}'
    assert headers["mcp-protocol-version"] == "2025-11-25" and headers["mcp-method"] == "tools/call"
    assert headers["content-type"] == "application/json"
    assert headers["x-fpp-writes"] == "refused"  # ours, not the copy the client sent
    assert "authorization" not in headers and "x-fpp-mcp-token" not in headers


@pytest.mark.parametrize("settings, sent, may_write", [
    ({}, None, False),
    ({}, "", False),
    ({"MCP_TOKEN": ""}, "", False),
    ({"MCP_TOKEN": TOKEN}, None, False),
    ({"MCP_TOKEN": TOKEN}, TOKEN + "x", False),
    ({"MCP_TOKEN": TOKEN}, TOKEN, True),
    ({"MCP_TOKEN": TOKEN, "PASSWORD_ENABLE": "0"}, None, False),
    ({"PASSWORD_ENABLE": "1"}, None, True),
])
def test_a_change_needs_fpps_password_or_the_token(fake_fpp, tmp_path, settings, sent, may_write):
    stock(fake_fpp)
    idle(fake_fpp)
    store = fake_fpp.keep_playlist("Test Show", three_songs())
    headers = [("X-FPP-Writes", "allowed")] + ([] if sent is None else [("X-FPP-MCP-Token", sent)])
    with serve_http(fake_fpp.address, tmp_path) as server, \
            api_php(tmp_path, int(server.split(":")[2].split("/")[0]), **settings) as url:
        assert call(url, "fpp_playlist_get", {"name": "Test Show"}, headers)[0]
        ok, text = call(url, "fpp_playlist_add", {"name": "Test Show", "items": [SONGS[3][0]]}, headers)
    assert ok is may_write
    assert len(store["playlist"]["mainPlaylist"]) == (4 if may_write else 3)
    assert ("X-FPP-MCP-Token" in text) is not may_write
    assert TOKEN not in text


def test_a_stopped_server_is_one_sentence(tmp_path):
    with api_php(tmp_path, free_port()) as url:
        resp = httpx.post(url, json={}, headers=HEADERS)
    assert resp.status_code == 502
    assert "did not answer" in resp.json()["error"]


def test_a_request_made_by_another_website_is_refused(fake_fpp, tmp_path):
    with serve_http(fake_fpp.address, tmp_path) as server, \
            api_php(tmp_path, int(server.split(":")[2].split("/")[0]), PASSWORD_ENABLE="1") as url:
        resp = httpx.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                          headers={**HEADERS, "Origin": "http://evil.example"})
    assert resp.status_code == 403
