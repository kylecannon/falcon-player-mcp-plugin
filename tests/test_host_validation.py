"""A host that is not a plain host name or address never reaches the network,
through either entry point."""

import socket
import subprocess
import sys
import time

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fake_fpp import FakeFpp

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _bad_hosts(target: str) -> list[str]:
    return [
        f"evil@{target}", f"{target}/../", f"http://{target}/b?", f"{target}/a#", f"{target}/x",
        "127.0.0.01", "0177.0.0.1", "xn--zz", "xn--zz.local:80",
    ]


async def _stdio_call(env: dict[str, str], args: dict):
    params = StdioServerParameters(command=sys.executable, args=["-m", "fpp_mcp"], env={"FPP_MCP_KEYCHAIN": "off", **env})
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            return await session.call_tool("fpp_status", args)


async def test_stdio_refuses_bad_host_argument(fake_fpp):
    for bad in _bad_hosts(fake_fpp.address):
        result = await _stdio_call({"FPP_HOST": fake_fpp.address, "FPP_TIMEOUT": "2"}, {"host": bad})
        assert result.is_error and "must be a host name" in result.content[0].text, bad
    assert fake_fpp.requests == []


async def test_stdio_refuses_bad_host_in_environment(fake_fpp):
    result = await _stdio_call({"FPP_HOST": f"evil@{fake_fpp.address}", "FPP_TIMEOUT": "2"}, {})
    assert result.is_error and "must be a host name" in result.content[0].text
    assert fake_fpp.requests == []


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _rpc(url: str, id_: int, method: str, params: dict) -> httpx.Response:
    return httpx.post(url, headers=HEADERS, timeout=5,
                      json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params})


def test_serve_http_has_no_host_argument_and_only_talks_to_fpp_host(fake_fpp):
    other = FakeFpp()
    other.address = other.start()
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "fpp_mcp", "serve-http", "--host", "127.0.0.1", "--port", str(port)],
        env={"FPP_HOST": fake_fpp.address, "FPP_TIMEOUT": "3", "FPP_MCP_KEYCHAIN": "off"},
    )
    try:
        url = f"http://127.0.0.1:{port}/mcp"
        for _ in range(100):
            try:
                resp = _rpc(url, 1, "tools/list", {})
                break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            raise AssertionError("serve-http did not start")
        for tool in resp.json()["result"]["tools"]:
            assert "host" not in tool["inputSchema"].get("properties", {}), tool["name"]
        for bad in [other.address, *_bad_hosts(other.address)]:
            call = _rpc(url, 2, "tools/call", {"name": "fpp_status", "arguments": {"host": bad}})
            assert call.status_code == 200
        assert other.requests == []
        ok = _rpc(url, 3, "tools/call", {"name": "fpp_status", "arguments": {}})
        assert not ok.json()["result"].get("isError")
        assert ("GET", "/api/fppd/status") in fake_fpp.requests
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        other.stop()
