import json
import socket
import subprocess
import sys
import time

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.tools.registry import tool_names

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_serve_http_lists_only_player_tools(fake_fpp):
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "fpp_mcp", "serve-http", "--host", "127.0.0.1", "--port", str(port)],
        env={"FPP_HOST": fake_fpp.address, "FPP_MCP_KEYCHAIN": "off"},
    )
    try:
        url = f"http://127.0.0.1:{port}/mcp"
        for _ in range(100):
            try:
                resp = httpx.post(url, headers=HEADERS, timeout=2,
                                  json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
                break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            raise AssertionError("serve-http did not start")
        assert resp.status_code == 200
        names = [t["name"] for t in resp.json()["result"]["tools"]]
        assert names == tool_names("player")
        assert "fpp_status" in names
        assert not set(names) & set(tool_names("local"))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def test_a_player_only_server_offers_no_local_file_read():
    from fpp_mcp.tools.registry import build_server

    player = build_server(("player",), allow_host=False)
    tools = {t.name: t for t in await player.list_tools()}
    assert "path" not in tools["fpp_fseq_info"].input_schema["properties"]
    assert "path" not in (tools["fpp_fseq_info"].description or "")
    with pytest.raises(ToolError, match="Give name"):
        await player.call_tool("fpp_fseq_info", {"path": "/etc/hosts"})
    with pytest.raises(ToolError) as err:
        await player.call_tool("fpp_fseq_info", {})
    assert "path" not in str(err.value)

    both = build_server()
    tools = {t.name: t for t in await both.list_tools()}
    assert "path" in tools["fpp_fseq_info"].input_schema["properties"]


async def test_tools_send_text_only_and_the_server_says_what_it_is_for(fake_fpp):
    from fpp_mcp.tools.registry import build_server

    both = build_server()
    for t in await both.list_tools():
        assert t.output_schema is None, t.name
    result = await both.call_tool("fpp_status", {"host": fake_fpp.address})
    assert not isinstance(result, tuple)  # a (content, structured) pair would send the reply twice
    assert len(both.instructions) < 1000 and "xLights" in both.instructions

    player = build_server(("player",), allow_host=False)
    assert "Falcon Player" in player.instructions
    assert "xLights" not in player.instructions and "Mac" not in player.instructions
