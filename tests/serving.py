"""Runs `fpp-mcp serve-http` on a free loopback port against the fake FPP, and talks MCP to it."""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import time

import httpx

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(port: int) -> None:
    for _ in range(200):
        with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
            return
        time.sleep(0.05)
    raise AssertionError(f"nothing listens on port {port}")


@contextlib.contextmanager
def serve_http(fpp_address: str, tmp_path):
    """The URL of a player server whose backups go under tmp_path and never to a show folder."""
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "fpp_mcp", "serve-http", "--port", str(port)],
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "FPP_HOST": fpp_address, "FPP_MCP_KEYCHAIN": "off",
             "FPP_SHOW_DIR": str(tmp_path / "no show folder"), "FPP_MCP_DATA_DIR": str(tmp_path / "data")},
    )
    try:
        wait_for(port)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def rpc(url: str, method: str, params: dict | None = None, headers=()) -> dict:
    resp = httpx.post(url, headers=[*HEADERS.items(), *headers], timeout=20,
                      json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


def call(url: str, tool: str, args: dict | None = None, headers=()) -> tuple[bool, str]:
    """(worked, text) of one tool call."""
    result = rpc(url, "tools/call", {"name": tool, "arguments": args or {}}, headers)
    return not result.get("isError"), result["content"][0]["text"]
