"""The plugin's HTTP server: player tools only, and no change unless api.php says the request may make one."""

import json
import subprocess
import sys

import pytest

from fpp_mcp.tools.registry import WRITES_ALLOWED, WRITES_HEADER, _registry, tool_names
from playlist_stock import SONGS, idle, stock, three_songs
from serving import call, rpc, serve_http

MAY_WRITE = [(WRITES_HEADER, WRITES_ALLOWED)]
ADD = {"name": "Test Show", "items": [SONGS[3][0]]}


@pytest.fixture
def player(fake_fpp):
    stock(fake_fpp)
    idle(fake_fpp)
    fake_fpp.store = fake_fpp.keep_playlist("Test Show", three_songs())
    return fake_fpp


@pytest.fixture
def url(player, tmp_path):
    with serve_http(player.address, tmp_path) as url:
        yield url


def refused(player, url, tool, args, headers=()):
    before = len(player.requests)
    ok, text = call(url, tool, args, headers)
    assert not ok
    assert "X-FPP-MCP-Token" in text and "settings page" in text
    assert text.endswith(".") and ". " not in text  # one sentence
    assert len(player.requests) == before  # FPP was not asked anything


def test_only_player_tools_are_listed(url):
    names = [t["name"] for t in rpc(url, "tools/list")["tools"]]
    assert names == tool_names("player")
    assert not set(names) & set(tool_names("local"))


def test_without_leave_to_write_a_read_works_and_an_add_is_refused(player, url):
    ok, text = call(url, "fpp_playlist_get", {"name": "Test Show"})
    assert ok and "Carol of the Bells" in text
    refused(player, url, "fpp_playlist_add", ADD)
    refused(player, url, "fpp_playlist_add", {**ADD, "dry_run": True})
    assert len(player.store["playlist"]["mainPlaylist"]) == 3


def test_with_leave_to_write_the_add_works(player, url, tmp_path):
    ok, text = call(url, "fpp_playlist_add", ADD, MAY_WRITE)
    assert ok, text
    assert player.store["playlist"]["mainPlaylist"][-1]["sequenceName"] == f"{SONGS[3][0]}.fseq"
    [copy] = (tmp_path / "data").rglob("*.json")  # the backup goes to the plugin's data folder
    assert len(json.loads(copy.read_text())["mainPlaylist"]) == 3
    refused(player, url, "fpp_playlist_add", ADD)  # leave lasts for one request


@pytest.mark.parametrize("headers", [
    [(WRITES_HEADER, "")],
    [(WRITES_HEADER, "refused")],
    [(WRITES_HEADER, "Allowed")],
    [(WRITES_HEADER, "1")],
    [(WRITES_HEADER, "allowed, allowed")],
    [(WRITES_HEADER, "allowed"), (WRITES_HEADER, "refused")],
    [(WRITES_HEADER, "allowed"), (WRITES_HEADER, "allowed")],
    [("X-FPP-MCP-Token", "any token")],  # checking the token is api.php's job
])
def test_anything_but_the_exact_header_is_refused(player, url, headers):
    refused(player, url, "fpp_playlist_add", ADD, headers)


def test_every_player_tool_that_is_not_read_only_is_refused(player, url):
    writes = [fn.__name__ for fn, opts in _registry["player"] if not opts["annotations"].read_only_hint]
    assert {"fpp_play", "fpp_stop", "fpp_command", "fpp_reboot", "fpp_schedule_set"} <= set(writes)
    for tool in writes:
        refused(player, url, tool, {})


def test_it_listens_on_this_device_only():
    run = subprocess.run([sys.executable, "-m", "fpp_mcp", "serve-http", "--host", "0.0.0.0"],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 2 and "invalid choice" in run.stderr
