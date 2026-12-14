import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _params(host: str, **extra: str) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "fpp_mcp"],
        env={"FPP_HOST": host, "FPP_TIMEOUT": "3", "FPP_MCP_KEYCHAIN": "off", **extra},
    )


async def _call(host: str, args: dict | None = None, **env: str):
    async with stdio_client(_params(host, **env)) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = await session.list_tools()
            result = await session.call_tool("fpp_status", args or {})
            return tools, result


async def test_compact_status_over_stdio_under_1kb(fake_fpp):
    tools, result = await _call(fake_fpp.address)
    assert "fpp_status" in [t.name for t in tools.tools]
    text = result.content[0].text
    assert not result.is_error
    assert len(text.encode()) < 1024
    data = json.loads(text)
    assert data["state"] == "playing"
    assert data["playing"]["playlist"] == "Upbeat Christmas"
    assert data["playing"]["sequence"].endswith("Carol of the Bells.fseq")
    assert data["playing"]["elapsed"] == "0:42" and data["playing"]["remaining"] == "2:04"
    assert data["next"].startswith("Upbeat Christmas at") and "04:43 PM" in data["next"]
    assert data["fppd_uptime"] == "2d3h"
    assert data["volume"] == 70 and data["test_mode"] is False
    assert data["version"] == "10.4" and data["channels"] == "0-7700"
    assert "interfaces" not in data


async def test_verbose_returns_raw_reply(fake_fpp):
    _, result = await _call(fake_fpp.address, {"verbose": True})
    raw = json.loads(result.content[0].text)
    assert raw["status_name"] == "playing" and "scheduler" in raw and "channelRanges" not in raw


async def test_idle_status_has_no_playing_block(fake_fpp):
    fake_fpp.set_reply("GET", "/api/fppd/status", {"status_name": "idle", "mode_name": "player", "volume": 50})
    _, result = await _call(fake_fpp.address)
    data = json.loads(result.content[0].text)
    assert data["state"] == "idle" and "playing" not in data
    assert ("GET", "/api/fppd/status") in fake_fpp.requests


async def test_paused_and_testing_still_show_the_playing_block(fake_fpp):
    base = json.loads(open(fake_fpp.replies_dir / "GET__api_fppd_status.json").read())
    for name in ("paused", "stopping gracefully", "testing"):
        fake_fpp.set_reply("GET", "/api/fppd/status", {**base, "status_name": name})
        _, result = await _call(fake_fpp.address)
        data = json.loads(result.content[0].text)
        assert data["state"] == name and data["playing"]["playlist"] == "Upbeat Christmas"
        assert data["test_mode"] is (name == "testing")


async def test_scheduler_texts_are_not_shown_as_playlists(fake_fpp):
    for text, want in (("No playlist scheduled.", "nothing scheduled"), ("Scheduler is disabled.", "scheduler disabled")):
        fake_fpp.set_reply("GET", "/api/fppd/status", {
            "status_name": "idle", "mode_name": "player",
            "scheduler": {"enabled": 1, "nextPlaylist": {"playlistName": text, "scheduledStartTimeStr": ""}}})
        _, result = await _call(fake_fpp.address)
        assert json.loads(result.content[0].text)["next"] == want


async def test_refuses_fpp_below_8(fake_fpp):
    fake_fpp.set_reply("GET", "/api/fppd/version", {"version": "7.5", "majorVersion": 7})
    _, result = await _call(fake_fpp.address)
    assert result.is_error and "needs FPP 8 or later" in result.content[0].text


async def _timed_call(host: str, timeout: str):
    import time

    start = time.monotonic()
    _, result = await _call(host, FPP_TIMEOUT=timeout)
    return time.monotonic() - start, result


def _assert_one_sentence(result):
    text = result.content[0].text
    assert result.is_error and "\n" not in text and "Traceback" not in text and text.endswith(".")
    return text


async def test_address_that_never_answers_fails_within_timeout():
    import socket

    with socket.socket() as s:  # accepts connections in the backlog, never replies
        s.bind(("127.0.0.1", 0))
        s.listen(5)
        elapsed, result = await _timed_call(f"127.0.0.1:{s.getsockname()[1]}", "1")
    assert "did not answer" in _assert_one_sentence(result)
    assert elapsed < 4


async def test_timeout_is_one_budget_across_requests(fake_fpp):
    fake_fpp.hang_seconds = 0.6  # version check and status each fit alone, not together
    elapsed, result = await _timed_call(fake_fpp.address, "1")
    assert "did not answer" in _assert_one_sentence(result)
    assert elapsed < 3.5
