"""Playback, volume, test mode, commands, backup and restarts against the fake FPP.

Routes checked against FPP 10.4 (www/api/index.php, www/api/controllers/*.php,
src/commands/): every action is a POST, and a failed action may come back as
HTTP 200 with Status "Error".
"""

import json
from urllib.parse import unquote

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.tools import common, control
from fpp_mcp.tools.control import (
    fpp_backup,
    fpp_command,
    fpp_next,
    fpp_pause,
    fpp_play,
    fpp_prev,
    fpp_reboot,
    fpp_restart_fppd,
    fpp_resume,
    fpp_stop,
    fpp_test_mode,
    fpp_volume,
)
from fpp_mcp.tools.registry import _registry, load_all
from playlist_stock import NOW, idle, playing, stock, three_songs

COMMANDS = [
    {"name": "Start Playlist", "args": [{"name": "name"}, {"name": "repeat", "optional": True}]},
    {"name": "Start Playlist At Item", "args": [{"name": "name"}, {"name": "item"}, {"name": "repeat", "optional": True}]},
    {"name": "Volume Set", "args": [{"name": "volume"}, {"name": "target", "optional": True}]},
    {"name": "Stop Now", "args": []},
    {"name": "Next Playlist Item", "args": []},
    {"name": "Prev Playlist Item", "args": []},
    {"name": "Test Start", "args": [{"name": "UpdateInterval", "type": "int"}, {"name": "TestPattern", "type": "subcommand"}]},
]
BACKUP_FILE = "FPP_all-backup_v6_20261210165000.json"
READS = {"/api/testmode", "/api/system/volume"}  # the GETs an action tool is allowed to make


@pytest.fixture(autouse=True)
def show(monkeypatch, tmp_path):
    folder = tmp_path / "show"
    folder.mkdir()
    monkeypatch.setenv("FPP_SHOW_DIR", str(folder))
    monkeypatch.setattr(common, "local_now", lambda: NOW)
    monkeypatch.setattr(control, "SETTLE_SECONDS", 0)
    safety.forget_backups()
    yield folder
    safety.forget_backups()


@pytest.fixture
def player(fake_fpp):
    """A player that does what each action says: the status the tools read back follows the POSTs."""
    stock(fake_fpp)
    state = {"status": {"status_name": "idle", "current_playlist": {"playlist": ""}, "volume": 70},
             "volume": 70, "testmode": {"enabled": 0}}
    fake_fpp.state = state

    def set_status(**fields):
        state["status"] = {**state["status"], **fields}

    def start(method, path, body):
        parts = unquote(path).split("/")
        # /api/playlist/{name}/start/{repeat} names the playlist in the path; the
        # Start Playlist At Item command names it first in the JSON array.
        name = json.loads(body)[0] if parts[2] == "command" else parts[3]
        set_status(status_name="playing", current_playlist={"playlist": name, "index": "1", "count": "3"},
                   current_sequence="Lindsey Stirling - Carol of the Bells.fseq", seconds_remaining="100")
        return "Playlist Starting"

    def stop(method, path, body):
        set_status(status_name="idle", current_playlist={"playlist": ""})
        return "Stopped"

    def volume(method, path, body):
        if method == "POST":
            state["volume"] = json.loads(body)["volume"]
            return {"status": "OK", "volume": state["volume"]}
        return {"status": "OK", "method": "FPPD", "volume": state["volume"]}

    def testmode(method, path, body):
        if method == "POST":
            state["testmode"] = json.loads(body)
            set_status(status_name="testing" if state["testmode"].get("enabled") else "idle")
            return {"status": "OK"}
        return state["testmode"]

    fake_fpp.set_reply("GET", "/api/fppd/status", lambda *_: state["status"])
    fake_fpp.set_reply("GET", "/api/playlists/playable", ["Test Show", "Upbeat Christmas", "Carol of the Bells.fseq"])
    fake_fpp.set_reply("GET", "/api/commands", COMMANDS)
    for name in ("Test Show", "Upbeat Christmas", "Carol of the Bells.fseq"):
        for rep in ("true", "false"):
            fake_fpp.set_reply("POST", f"/api/playlist/{name}/start/{rep}", start)
    fake_fpp.set_reply("POST", "/api/command/Start Playlist At Item", start)
    fake_fpp.set_reply("POST", "/api/playlists/stop", stop)
    fake_fpp.set_reply("POST", "/api/playlists/stopgracefully", "Stopping")
    fake_fpp.set_reply("POST", "/api/playlists/stopgracefullyafterloop", "Stopping")
    fake_fpp.set_reply("POST", "/api/playlists/pause", "Playlist Paused")
    fake_fpp.set_reply("POST", "/api/playlists/resume", "Playlist Restarted")
    fake_fpp.set_reply("POST", "/api/command/Next Playlist Item", "Next Item Playing")
    fake_fpp.set_reply("POST", "/api/command/Prev Playlist Item", "Prev Item Playing")
    fake_fpp.set_reply("POST", "/api/command/Stop Now", stop)
    fake_fpp.set_reply("POST", "/api/command/Volume Set", "Volume Set")
    fake_fpp.set_reply("POST", "/api/command/Test Start", "Started")
    fake_fpp.set_reply("GET", "/api/system/volume", volume)
    fake_fpp.set_reply("POST", "/api/system/volume", volume)
    fake_fpp.set_reply("GET", "/api/testmode", testmode)
    fake_fpp.set_reply("POST", "/api/testmode", testmode)
    fake_fpp.set_reply("POST", "/api/system/fppd/restart", {"status": "OK"})
    fake_fpp.set_reply("POST", "/api/system/reboot", {"status": "OK"})
    fake_fpp.set_reply("GET", "/api/models", [
        {"Name": "Mega Tree", "StartChannel": 1001, "ChannelCount": 300},
        {"Name": "Roofline", "StartChannel": 2001, "ChannelCount": 150}])
    fake_fpp.keep_playlist("Test Show", three_songs())
    return fake_fpp


def keep_playing(fake, playlist="Test Show", **kw):
    playing(fake, playlist, **kw)
    state = fake.state
    fake.set_reply("GET", "/api/fppd/status", lambda *_: state["status"])
    state["status"] = {"status_name": "playing", "current_playlist": {"playlist": playlist, "index": "1", "count": "3"},
                       "current_sequence": "Lindsey Stirling - Carol of the Bells.fseq", "seconds_played": "20",
                       "seconds_remaining": "100", "scheduler": {"enabled": 1, "status": "idle"}, "volume": 70}


def posts(fake):
    return [(p, json.loads(b) if b else None) for m, p, b, _ in fake.bodies if m == "POST"]


def sent(fake):
    return [(m, unquote(q.split("?")[0])) for m, q in fake.requests]


# -- play

async def test_play_a_playlist_posts_to_start_and_reads_back_what_plays(player):
    out = json.loads(await fpp_play(playlist="Test Show", repeat=True, host=player.address))
    assert posts(player) == [("/api/playlist/Test Show/start/true", None)]
    assert out["now"]["state"] == "playing" and out["now"]["playing"]["playlist"] == "Test Show"
    assert "note" not in out and len(json.dumps(out).encode()) < 2000


async def test_play_a_sequence_adds_the_extension_and_start_item_uses_the_command(player):
    out = json.loads(await fpp_play(sequence="Carol of the Bells", host=player.address))
    assert posts(player) == [("/api/playlist/Carol of the Bells.fseq/start/false", None)]
    assert out["now"]["playing"]["playlist"] == "Carol of the Bells.fseq"
    player.bodies.clear()
    out = json.loads(await fpp_play(playlist="Test Show", start_item=2, host=player.address, force=True))
    assert posts(player) == [("/api/command/Start Playlist At Item", ["Test Show", "2", "false", "false", "false"])]
    assert out["now"]["playing"]["playlist"] == "Test Show" and "note" not in out


async def test_a_long_argument_is_echoed_short_so_the_reply_stays_under_2_kb(player):
    player.set_reply("POST", "/api/command/Volume Set", "OK")
    text = await fpp_command("Volume Set", ["9" * 3000], host=player.address)
    assert len(text.encode()) <= common.LIMIT
    assert all(len(c) <= 120 for c in json.loads(text)["changes"])


async def test_play_refuses_a_name_fpp_cannot_play_and_listing_what_is_close(player):
    with pytest.raises(ToolError, match=r"'Test Shwo' is not a playlist or sequence FPP can play \(on FPP: 'Test Show'\)"):
        await fpp_play(playlist="Test Shwo", host=player.address)
    with pytest.raises(ToolError, match="exactly one"):
        await fpp_play(host=player.address)
    with pytest.raises(ToolError, match="start_item is for a playlist"):
        await fpp_play(sequence="Carol of the Bells", start_item=2, host=player.address)
    assert posts(player) == []


async def test_play_while_something_plays_is_refused_naming_it_and_runs_with_force(player):
    keep_playing(player, "Upbeat Christmas")
    with pytest.raises(ToolError, match="'Upbeat Christmas' is playing .*until .*starting 'Test Show' would change it"):
        await fpp_play(playlist="Test Show", host=player.address)
    assert posts(player) == []
    out = json.loads(await fpp_play(playlist="Test Show", force=True, host=player.address))
    assert out["forced"] and out["now"]["playing"]["playlist"] == "Test Show"


# -- stop and transport

async def test_stop_modes_use_their_own_post_route(player):
    for mode, path in (("graceful", "/api/playlists/stopgracefully"), ("after_loop", "/api/playlists/stopgracefullyafterloop")):
        player.bodies.clear()
        keep_playing(player)
        await fpp_stop(mode, host=player.address)  # these let the playlist finish, so no force
        assert [p for p, _ in posts(player)] == [path]
    with pytest.raises(ToolError, match="mode must be"):
        await fpp_stop("fast", host=player.address)


async def test_stop_now_is_refused_while_playing_unless_force(player):
    keep_playing(player)
    with pytest.raises(ToolError, match="'Test Show' is playing"):
        await fpp_stop("now", host=player.address)
    out = json.loads(await fpp_stop("now", force=True, host=player.address))
    assert posts(player) == [("/api/playlists/stop", None)] and out["now"]["state"] == "idle"


async def test_transport_tools_post_to_the_right_route(player):
    keep_playing(player)
    for tool, path in ((fpp_next, "/api/command/Next Playlist Item"), (fpp_prev, "/api/command/Prev Playlist Item"),
                       (fpp_pause, "/api/playlists/pause"), (fpp_resume, "/api/playlists/resume")):
        player.bodies.clear()
        out = json.loads(await tool(host=player.address))
        assert [p for p, _ in posts(player)] == [path] and out["now"]["state"] == "playing"
    player.bodies.clear()
    assert json.loads(await fpp_pause(dry_run=True, host=player.address))["would_send"]["path"] == "/api/playlists/pause"
    assert posts(player) == []


# -- volume

async def test_volume_reads_sets_and_reads_back(player):
    assert json.loads(await fpp_volume(host=player.address)) == {"volume": 70}
    assert posts(player) == []
    out = json.loads(await fpp_volume(40, host=player.address))
    assert posts(player) == [("/api/system/volume", {"volume": 40})] and out == {"volume": 40, "was": 70}
    dry = json.loads(await fpp_volume(10, dry_run=True, host=player.address))
    assert dry["dry_run"] and player.state["volume"] == 40
    with pytest.raises(ToolError, match="0 to 100"):
        await fpp_volume(101, host=player.address)


# -- test mode

async def test_test_mode_on_is_refused_naming_what_plays_and_runs_with_force(player):
    keep_playing(player, "Upbeat Christmas")
    with pytest.raises(ToolError, match="'Upbeat Christmas' is playing .*test mode would change it"):
        await fpp_test_mode(True, host=player.address)
    assert posts(player) == []
    dry = json.loads(await fpp_test_mode(True, dry_run=True, host=player.address))
    assert "'Upbeat Christmas' is playing" in dry["would_refuse"] and posts(player) == []
    out = json.loads(await fpp_test_mode(True, force=True, host=player.address))
    [(path, body)] = posts(player)
    assert path == "/api/testmode" and body["enabled"] == 1 and body["mode"] == "RGBCycle"
    assert out["forced"] and out["stored"]["enabled"] == 1 and out["now"]["state"] == "testing"


async def test_test_mode_patterns_channels_and_off(player):
    await fpp_test_mode(True, pattern="rgb_chase", channels="1-520", host=player.address)
    assert posts(player)[-1][1] == {"enabled": 1, "mode": "RGBChase", "cycleMS": 1000, "channelSet": "1-520",
                                    "channelSetType": "channelRange", "channelsPerNode": 3,
                                    "subMode": "RGBChase-RGB", "colorPattern": "FF000000FF000000FF"}
    await fpp_test_mode(True, colour="#FF8800", channels="Roofline", host=player.address)
    body = posts(player)[-1][1]
    assert body["mode"] == "RGBFill" and (body["color1"], body["color2"], body["color3"]) == (255, 136, 0)
    assert body["channelSet"] == "2001-2150"
    keep_playing(player)  # turning it off is never refused
    out = json.loads(await fpp_test_mode(False, host=player.address))
    assert posts(player)[-1][1] == {"enabled": 0} and out["stored"] == {"enabled": 0}


async def test_test_mode_refuses_bad_input_before_sending(player):
    with pytest.raises(ToolError, match=r"neither a channel range .* \(models on FPP: 'Roofline'\)"):
        await fpp_test_mode(True, channels="Rooflin", host=player.address)
    with pytest.raises(ToolError, match="pattern must be"):
        await fpp_test_mode(True, pattern="strobe", host=player.address)
    with pytest.raises(ToolError, match="colour is for pattern 'solid'"):
        await fpp_test_mode(True, pattern="rgb_cycle", colour="red", host=player.address)
    with pytest.raises(ToolError, match="not one of red"):
        await fpp_test_mode(True, colour="chartreuse", host=player.address)
    assert posts(player) == []


async def test_test_mode_status_error_with_http_200_is_an_error(player):
    player.set_reply("POST", "/api/testmode", {"status": "ERROR: Invalid JSON body"})
    with pytest.raises(ToolError, match="did not turn test mode on: ERROR: Invalid JSON body"):
        await fpp_test_mode(True, host=player.address)


# -- commands

async def test_command_runs_a_named_command_with_a_json_array(player):
    out = json.loads(await fpp_command("Volume Set", [55], host=player.address))
    assert posts(player) == [("/api/command/Volume Set", ["55"])] and out["fpp_said"] == "Volume Set"
    assert out["changes"] == ["runs Volume Set(55)"]


async def test_command_refuses_an_unknown_name_or_the_wrong_argument_count(player):
    with pytest.raises(ToolError, match=r"no command 'Volume Sett' \(on FPP: 'Volume Set'\)"):
        await fpp_command("Volume Sett", [5], host=player.address)
    with pytest.raises(ToolError, match=r"takes 1 to 2 arguments \(volume, target\?\), not 0"):
        await fpp_command("Volume Set", host=player.address)
    with pytest.raises(ToolError, match="takes 0 to 0"):
        await fpp_command("Stop Now", ["x"], host=player.address)
    assert posts(player) == []


async def test_command_that_starts_or_stops_play_waits_while_playing(player):
    keep_playing(player)
    with pytest.raises(ToolError, match="running 'Stop Now' would change it"):
        await fpp_command("Stop Now", host=player.address)
    await fpp_command("Volume Set", [30], host=player.address)  # not an interrupting command
    out = json.loads(await fpp_command("Stop Now", force=True, host=player.address))
    assert out["forced"] and [p for p, _ in posts(player)] == ["/api/command/Volume Set", "/api/command/Stop Now"]


# -- backup

async def test_backup_downloads_to_the_show_folder(player, show):
    player.set_reply("POST", "/api/backups/configuration", {
        "success": True, "backup_file_path": f"/home/fpp/media/config/backups/{BACKUP_FILE}", "copied_to_usb": False})
    player.set_reply("GET", f"/api/backups/configuration/JsonBackups/{BACKUP_FILE}", {"settings": {"a": 1}, "schedule": []})
    out = json.loads(await fpp_backup(host=player.address))
    [file] = list((show / safety.BACKUP_FOLDER).rglob("FPP configuration *.json"))
    assert out["saved"] == str(file) and out["bytes"] == file.stat().st_size and out["sections"] == 2
    assert json.loads(file.read_text()) == {"settings": {"a": 1}, "schedule": []}
    [(path, body)] = posts(player)
    assert path == "/api/backups/configuration" and isinstance(body, dict)  # FPP reads keys from an object body
    await fpp_backup(host=player.address)  # a second one never replaces the first
    assert len(list((show / safety.BACKUP_FOLDER).rglob("FPP configuration *.json"))) == 2


async def test_backup_dry_run_and_failures(player, show):
    dry = json.loads(await fpp_backup(dry_run=True, host=player.address))
    assert dry["dry_run"] and posts(player) == [] and not (show / safety.BACKUP_FOLDER).exists()
    player.set_reply("POST", "/api/backups/configuration", {"success": False, "error": "disk full"})
    with pytest.raises(ToolError, match="did not make the configuration backup: disk full"):
        await fpp_backup(host=player.address)


# -- restarts

async def test_restart_and_reboot_are_refused_while_playing_unless_force(player):
    keep_playing(player)
    with pytest.raises(ToolError, match="restarting fppd would change it"):
        await fpp_restart_fppd(host=player.address)
    with pytest.raises(ToolError, match="rebooting would change it"):
        await fpp_reboot(host=player.address)
    assert posts(player) == []
    out = json.loads(await fpp_restart_fppd(force=True, host=player.address))
    assert out["fppd"] == "answering again" and out["forced"]
    out = json.loads(await fpp_reboot(force=True, host=player.address))
    assert [p for p, _ in posts(player)] == ["/api/system/fppd/restart", "/api/system/reboot"]
    assert "unreachable" in out["note"] and "now" not in out


async def test_restart_when_idle_needs_no_force_and_dry_run_sends_nothing(player):
    assert json.loads(await fpp_restart_fppd(dry_run=True, host=player.address))["would_send"]["path"] == "/api/system/fppd/restart"
    assert posts(player) == []
    assert json.loads(await fpp_restart_fppd(host=player.address))["now"]["state"] == "idle"


# -- rules for every tool here

async def test_every_action_tool_sends_post_never_get(player, monkeypatch):
    keep_playing(player)
    player.set_reply("POST", "/api/backups/configuration", {
        "success": True, "backup_file_path": f"/x/{BACKUP_FILE}"})
    player.set_reply("GET", f"/api/backups/configuration/JsonBackups/{BACKUP_FILE}", {"a": 1})
    a = player.address
    calls = [
        fpp_play(playlist="Test Show", force=True, host=a), fpp_play(sequence="Carol of the Bells", force=True, host=a),
        fpp_stop("graceful", host=a), fpp_stop("after_loop", host=a), fpp_stop("now", force=True, host=a),
        fpp_next(host=a), fpp_prev(host=a), fpp_pause(host=a), fpp_resume(host=a), fpp_volume(50, host=a),
        fpp_test_mode(True, force=True, host=a), fpp_test_mode(False, host=a),
        fpp_command("Volume Set", [20], host=a), fpp_backup(host=a),
        fpp_restart_fppd(force=True, host=a), fpp_reboot(force=True, host=a),
    ]
    for call in calls:
        await call
    log = sent(player)
    actions = ("/start/", "/stop", "/pause", "/resume", "/api/command/", "/api/backups/configuration", "restart",
               "reboot")
    gets = [(m, p) for m, p in log if m == "GET"]
    assert not [p for m, p in gets if any(w in p for w in actions) and not p.startswith("/api/backups/configuration/JsonBackups/")], gets
    assert {p for m, p in log if m == "POST"} >= {
        "/api/playlist/Test Show/start/false", "/api/playlist/Carol of the Bells.fseq/start/false",
        "/api/playlists/stopgracefully", "/api/playlists/stopgracefullyafterloop", "/api/playlists/stop",
        "/api/command/Next Playlist Item", "/api/command/Prev Playlist Item", "/api/playlists/pause",
        "/api/playlists/resume", "/api/system/volume", "/api/testmode", "/api/command/Volume Set",
        "/api/backups/configuration", "/api/system/fppd/restart", "/api/system/reboot"}
    # the only GETs outside what a read-back needs are reads of state
    assert {p for m, p in gets} <= READS | {
        "/api/fppd/status", "/api/fppd/version", "/api/playlists/playable", "/api/commands", "/api/models",
        "/api/playlist/Test Show", "/api/playlist/Carol of the Bells.fseq", f"/api/backups/configuration/JsonBackups/{BACKUP_FILE}"}


async def test_works_with_fpps_ui_password_on(player, monkeypatch):
    player.password = "secret"
    monkeypatch.setenv("FPP_PASSWORD", "secret")
    monkeypatch.setenv("FPP_HOST", player.address)
    out = json.loads(await fpp_play(playlist="Test Show", host=player.address))
    assert out["now"]["state"] == "playing" and all(player.authorizations)


def test_control_tools_are_marked_destructive_and_only_the_backup_is_local():
    load_all()
    tools = {g: {fn.__name__: opts["annotations"] for fn, opts in _registry[g]} for g in _registry}
    names = ("fpp_play", "fpp_stop", "fpp_next", "fpp_prev", "fpp_pause", "fpp_resume", "fpp_volume", "fpp_test_mode",
             "fpp_command", "fpp_restart_fppd", "fpp_reboot", "fpp_schedule_set", "fpp_schedule_entry_add",
             "fpp_schedule_entry_remove")
    for n in names:
        assert tools["player"][n].destructive_hint is True and tools["player"][n].read_only_hint is False, n
    assert tools["local"]["fpp_backup"].destructive_hint is True and "fpp_backup" not in tools["player"]


async def test_command_with_a_subcommand_argument_takes_the_extra_arguments_it_declares_no_slot_for(player):
    # Test Start declares 2 arguments; its run() needs 4 (src/channeltester/ChannelTester.cpp)
    await fpp_command("Test Start", [1000, "RGB Single Color", "1-520", "#FF0000"], host=player.address)
    assert posts(player) == [("/api/command/Test Start", ["1000", "RGB Single Color", "1-520", "#FF0000"])]
    with pytest.raises(ToolError, match="takes 2 to 2 arguments"):
        await fpp_command("Test Start", [1000], host=player.address)


async def test_backup_that_fpp_could_not_give_back_is_not_saved_as_a_backup(player, show):
    player.set_reply("POST", "/api/backups/configuration", {"success": True, "backup_file_path": f"/x/{BACKUP_FILE}"})
    player.set_reply("GET", f"/api/backups/configuration/JsonBackups/{BACKUP_FILE}", {
        "Status": "Unable to rebuild backup: blob missing", "file": BACKUP_FILE, "dir": "JsonBackups"})
    with pytest.raises(ToolError, match="could not give it back: Unable to rebuild backup: blob missing"):
        await fpp_backup(host=player.address)
    assert not list(show.rglob("FPP configuration*"))


async def test_a_restart_that_outlasts_the_time_budget_still_reports_whether_fppd_answers(player, monkeypatch):
    import time

    monkeypatch.setenv("FPP_TIMEOUT", "0.5")
    player.set_reply("POST", "/api/system/fppd/restart", lambda *_: (time.sleep(1.2), {"status": "OK"})[1])
    out = json.loads(await fpp_restart_fppd(host=player.address))
    assert "did not return in time" in out["request"] and out["fppd"] == "answering again"
