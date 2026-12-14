"""Playlist edits against the fake FPP: each changes only the item named and
returns what FPP stored; edits wait while the playlist plays; a playlist that
changed between the read and the write is not overwritten."""

import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.tools import common
from fpp_mcp.tools.playlists import (
    fpp_playlist_add,
    fpp_playlist_copy,
    fpp_playlist_delete,
    fpp_playlist_move,
    fpp_playlist_remove,
    fpp_playlist_set_item,
)
from fpp_mcp.tools.registry import build_server
from playlist_stock import NOW, SONGS, entry, idle, playing, stock, three_songs

CAROL, HUNTRX, MARIAH = (f"{n}.fseq" for n, _, _ in SONGS[:3])


@pytest.fixture(autouse=True)
def show(monkeypatch, tmp_path):
    folder = tmp_path / "show"
    folder.mkdir()
    monkeypatch.setenv("FPP_SHOW_DIR", str(folder))
    monkeypatch.setattr(common, "local_now", lambda: NOW)
    safety.forget_backups()
    yield folder
    safety.forget_backups()


@pytest.fixture
def player(fake_fpp):
    stock(fake_fpp)
    idle(fake_fpp)
    fake_fpp.store = fake_fpp.keep_playlist("Test Show", three_songs())
    return fake_fpp


def posted(fake):
    return [json.loads(b) for m, _, b, _ in fake.bodies if m == "POST"]


def only_main_changed(fake, expected_main):
    """The one write sent the stored playlist with only mainPlaylist changed."""
    [body] = posted(fake)
    before = three_songs()
    assert body["mainPlaylist"] == expected_main
    for key in before:
        if key != "mainPlaylist":
            assert body[key] == before[key], key
    assert fake.store["playlist"] == body


async def test_add_at_position_2_inserts_there(player):
    out = json.loads(await fpp_playlist_add("Test Show", ["Wham - Last Christmas"], position=2, host=player.address))
    old = three_songs()["mainPlaylist"]
    only_main_changed(player, [old[0], entry("Wham - Last Christmas.fseq", "Last Christmas.mp3", 263.0), *old[1:]])
    assert out["changes"] == ["main #2: added Wham - Last Christmas.fseq (Last Christmas.mp3)"]
    assert [r[1] for r in out["stored"]["main"]] == [CAROL, "Wham - Last Christmas.fseq", HUNTRX, MARIAH]
    assert out["stored"]["items"] == 5  # read back: lead-in pause plus four


async def test_add_appends_to_another_section(player):
    out = json.loads(await fpp_playlist_add("Test Show", [{"pause": 3}], section="lead_out", host=player.address))
    [body] = posted(player)
    assert body["leadOut"] == [{"type": "pause", "enabled": 1, "playOnce": 0, "duration": 3.0}]
    assert body["mainPlaylist"] == three_songs()["mainPlaylist"] and out["stored"]["lead-out"][0][1] == "(pause)"


async def test_add_refuses_a_position_past_the_end(player):
    with pytest.raises(ToolError, match="numbered from 1"):
        await fpp_playlist_add("Test Show", ["Wham - Last Christmas"], position=5, host=player.address)
    assert posted(player) == []


async def test_remove_by_index_and_by_sequence(player):
    old = three_songs()["mainPlaylist"]
    out = json.loads(await fpp_playlist_remove("Test Show", "main", index=2, host=player.address))
    only_main_changed(player, [old[0], old[2]])
    assert out["changes"] == [f"main #2: removed {HUNTRX} (Huntrx How its done.mp3)"]
    assert [r[1] for r in out["stored"]["main"]] == [CAROL, MARIAH]
    out = json.loads(await fpp_playlist_remove("Test Show", "main", sequence="Mariah Carey - All I Want for Christmas Is You",
                                               host=player.address))
    assert [r[1] for r in out["stored"]["main"]] == [CAROL]


async def test_remove_by_a_sequence_that_appears_twice_asks_which(player):
    twice = three_songs()
    twice["mainPlaylist"].append(dict(twice["mainPlaylist"][0]))
    player.store["playlist"] = twice
    with pytest.raises(ToolError, match="2 times, as items 1, 4; give index"):
        await fpp_playlist_remove("Test Show", "main", sequence=CAROL, host=player.address)
    assert posted(player) == []


async def test_move_changes_only_that_item(player):
    old = three_songs()["mainPlaylist"]
    out = json.loads(await fpp_playlist_move("Test Show", "main", 3, 1, host=player.address))
    only_main_changed(player, [old[2], old[0], old[1]])
    assert out["changes"] == [f"main: moved {MARIAH} (All I Want for Christmas Is You.mp3) from #3 to #1"]
    assert [r[1] for r in out["stored"]["main"]] == [MARIAH, CAROL, HUNTRX]


async def test_set_item_changes_only_that_item(player):
    old = three_songs()["mainPlaylist"]
    out = json.loads(await fpp_playlist_set_item("Test Show", "main", 2, enabled=False, play_once=True,
                                                 host=player.address))
    only_main_changed(player, [old[0], {**old[1], "enabled": 0, "playOnce": 1}, old[2]])
    assert out["stored"]["main"][1][4:] == ["off", "playOnce"]
    assert len(out["stored"]["main"][0]) == 4 and len(out["stored"]["main"][2]) == 4


async def test_fields_fpp_keeps_survive_an_edit(player):
    await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address)
    assert posted(player)[0]["someFieldFppAdds"] == "kept"


async def test_edit_to_the_playing_playlist_is_refused_with_its_name_and_end_time(player):
    # Item 2 of 4 (lead-in pause, then three songs) has 100 s left; Huntrx and
    # Mariah follow: 179 s and 242.025 s. 4:50:00 PM + 521 s is about 4:58 PM.
    playing(player, "Test Show", index=2, count=4, seconds_remaining=100)
    with pytest.raises(ToolError) as err:
        await fpp_playlist_remove("Test Show", "main", index=1, host=player.address)
    text = str(err.value)
    assert text.startswith("Nothing was changed: 'Test Show' is playing")
    assert "until about 4:58 PM, 8:41 from now" in text and "force=true" in text
    assert posted(player) == [] and player.store["playlist"] == three_songs()
    # With force it goes through, and the reply says it was forced.
    out = json.loads(await fpp_playlist_remove("Test Show", "main", index=1, force=True, host=player.address))
    assert [r[1] for r in out["stored"]["main"]] == [HUNTRX, MARIAH] and "forced" in out


async def test_the_scheduler_end_time_is_used_when_the_schedule_started_it(player):
    playing(player, "Test Show")
    status = {"status_name": "playing", "current_playlist": {"playlist": "Test Show", "index": "1", "count": "4"},
              "seconds_remaining": "10",
              "scheduler": {"enabled": 1, "currentPlaylist": {"playlistName": "Test Show",
                                                              "scheduledEndTimeStr": "Thu Dec 10 @ 10:00 PM"}}}
    player.set_reply("GET", "/api/fppd/status", status)
    with pytest.raises(ToolError, match="until Thu Dec 10 @ 10:00 PM"):
        await fpp_playlist_set_item("Test Show", "main", 1, enabled=False, host=player.address)


async def test_editing_another_playlist_while_one_plays_goes_through(player):
    playing(player, "Upbeat Christmas")
    out = json.loads(await fpp_playlist_move("Test Show", "main", 1, 3, host=player.address))
    assert "forced" not in out and len(posted(player)) == 1


async def test_a_playlist_changed_between_read_and_write_is_not_overwritten(player):
    reads = {"n": 0}
    store = player.store
    serve = player.overrides["GET__api_playlist_Test Show.json"]

    def changing(method, path, body):
        reads["n"] += 1
        if reads["n"] == 2:  # someone saves it in FPP's page between the edit's read and its write
            changed = three_songs()
            changed["mainPlaylist"].pop()
            store["playlist"] = changed
        return serve(method, path, body)

    player.set_reply("GET", "/api/playlist/Test Show", changing)
    with pytest.raises(ToolError, match="changed since it was read"):
        await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address)
    assert posted(player) == []
    assert len(store["playlist"]["mainPlaylist"]) == 2  # the other change stands


async def test_dry_run_changes_nothing_and_shows_the_json(player, show):
    out = json.loads(await fpp_playlist_set_item("Test Show", "main", 1, enabled=False, dry_run=True,
                                                 host=player.address))
    assert posted(player) == [] and player.store["playlist"] == three_songs()
    assert not (show / "FPP backups").exists()
    body = out["would_send"]["body"]
    assert body["mainPlaylist"][0]["enabled"] == 0 and body["mainPlaylist"][1:] == three_songs()["mainPlaylist"][1:]
    assert out["changes"] == [f"main #1 {CAROL} (Carol of the Bells.mp3): enabled 1 -> 0"]


async def test_dry_run_says_when_the_write_would_be_refused(player):
    playing(player, "Test Show")
    out = json.loads(await fpp_playlist_move("Test Show", "main", 1, 2, dry_run=True, host=player.address))
    assert "'Test Show' is playing" in out["would_refuse"] and posted(player) == []


async def test_first_edit_saves_a_copy_and_the_next_does_not(player, show):
    first = json.loads(await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address))
    [copy] = list((show / "FPP backups" / "2026-12-10").iterdir())
    assert first["backup"] == str(copy) and json.loads(copy.read_text())["mainPlaylist"] == three_songs()["mainPlaylist"]
    second = json.loads(await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address))
    assert second["backup"].startswith("saved earlier in this run")


async def test_copy_and_delete(player, show):
    player.keep_playlist("Copy of Test")
    out = json.loads(await fpp_playlist_copy("Test Show", "Copy of Test", host=player.address))
    assert [r[1] for r in out["stored"]["main"]] == [CAROL, HUNTRX, MARIAH]
    assert posted(player)[0]["name"] == "Copy of Test"
    with pytest.raises(ToolError, match="exists already"):
        await fpp_playlist_copy("Test Show", "Copy of Test", host=player.address)

    gone = json.loads(await fpp_playlist_delete("Copy of Test", host=player.address))
    assert ("DELETE", "/api/playlist/Copy%20of%20Test") in player.requests
    assert gone["deleted"] == "Copy of Test" and "no playlist" in gone["stored"]
    assert gone["backup"].endswith(".json") and json.loads(open(gone["backup"]).read())["name"] == "Copy of Test"


async def test_delete_waits_while_it_plays_and_dry_run_sends_nothing(player):
    playing(player, "Test Show")
    with pytest.raises(ToolError, match="'Test Show' is playing"):
        await fpp_playlist_delete("Test Show", host=player.address)
    out = json.loads(await fpp_playlist_delete("Test Show", dry_run=True, host=player.address))
    assert out["would_send"] == {"method": "DELETE", "path": "/api/playlist/Test%20Show"}
    assert not any(m == "DELETE" for m, _ in player.requests) and player.store["playlist"] is not None
    await fpp_playlist_delete("Test Show", force=True, host=player.address)
    assert player.store["playlist"] is None


async def test_edits_work_with_the_ui_password_on(player, monkeypatch):
    player.password = "secret"
    monkeypatch.setenv("FPP_PASSWORD", "secret")
    monkeypatch.setenv("FPP_HOST", player.address)
    out = json.loads(await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address))
    assert [r[1] for r in out["stored"]["main"]] == [HUNTRX, CAROL, MARIAH]


async def test_served_over_http_the_tools_keep_their_safety_arguments():
    server = build_server(("player",), allow_host=False)
    tools = {t.name: t for t in await server.list_tools()}
    for name in ("fpp_playlist_add", "fpp_playlist_remove", "fpp_playlist_move", "fpp_playlist_set_item",
                 "fpp_playlist_delete", "fpp_playlist_save"):
        props = tools[name].input_schema["properties"]
        assert {"dry_run", "force"} <= set(props) and "host" not in props, name
        assert "dry_run=true" in tools[name].description and tools[name].annotations.destructive_hint


async def test_an_edit_through_the_http_server_without_host(player, monkeypatch):
    monkeypatch.setenv("FPP_HOST", player.address)
    server = build_server(("player",), allow_host=False)
    result = await server.call_tool(
        "fpp_playlist_add", {"name": "Test Show", "items": ["Wham - Last Christmas", {"pause": 3}], "position": 1})
    out = json.loads(result[0].text if isinstance(result, list) else result.content[0].text)
    assert [r[1] for r in out["stored"]["main"]][:3] == ["Wham - Last Christmas.fseq", "(pause)", CAROL]
    assert len(posted(player)) == 1


async def test_a_long_add_lists_a_few_changes_and_keeps_the_stored_rows_under_2_kb(player):
    names = [n for n, _, _ in SONGS] * 2  # 26 items
    text = await fpp_playlist_add("Test Show", names, host=player.address)
    assert len(text.encode()) <= common.LIMIT
    out = json.loads(text)
    assert len(posted(player)[0]["mainPlaylist"]) == 29
    assert out["changes"][:5] == [f"main #{i + 4}: added {n}.fseq ({m})" for i, (n, m, _) in enumerate(SONGS[:5])]
    assert out["changes"][5].startswith("and 21 more")
    rows = out["stored"]["main"]
    assert [r[1] for r in rows[:3]] == [CAROL, HUNTRX, MARIAH] and len(rows) >= 10
    if len(rows) < 29:
        assert out["omitted"] == 29 - len(rows) and "fpp_playlist_get" in out["more"]


@pytest.mark.parametrize("width", [60, 130, 160, 240])
def test_long_names_keep_the_write_reply_under_2_kb_with_stored_rows(width):
    from fpp_mcp.tools.playlists import _stored_reply

    names = [f"{i:02d} " + "x" * (width - 3) for i in range(30)]
    stored = {"name": "Test Show", "mainPlaylist": [entry(f"{n}.fseq", f"{n} audio.mp3", 200.0) for n in names]}
    changes = [f"main #{i + 1}: added {n}.fseq ({n} audio.mp3)" for i, n in enumerate(names)]
    text = _stored_reply(stored, "Test Show", changes, "/show/FPP backups/2026-12-10/playlist Test Show 120000.json", None)
    assert len(text.encode()) <= common.LIMIT, len(text.encode())
    out = json.loads(text)
    assert out["stored"]["main"], "the stored rows were all trimmed away"
    assert out["changes"][-1].startswith("and ") and "fpp_playlist_get" in out["changes"][-1]


async def test_a_save_fpp_answers_with_status_error_is_an_error(player):
    # FPP answers 200 with Status "Error" when it cannot write the playlist file.
    player.set_reply("POST", "/api/playlist/Test Show",
                     {**three_songs(), "Status": "Error", "Message": "Unable to open file for writing"})
    with pytest.raises(ToolError, match="did not save 'Test Show': Unable to open file for writing"):
        await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address)


async def test_a_delete_fpp_answers_with_status_error_is_an_error(player):
    player.set_reply("DELETE", "/api/playlist/Test Show", {"Status": "Error", "Message": "Unable to delete Playlist."})
    with pytest.raises(ToolError, match="did not delete 'Test Show': Unable to delete Playlist"):
        await fpp_playlist_delete("Test Show", host=player.address)


async def test_a_paused_playlist_is_called_paused(player):
    playing(player, "Test Show")
    status = player.overrides["GET__api_fppd_status.json"]
    player.set_reply("GET", "/api/fppd/status", {**status, "status_name": "paused"})
    with pytest.raises(ToolError, match="'Test Show' is paused"):
        await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address)


async def test_until_when_follows_the_players_repeat_not_the_stored_one(player):
    # The stored playlist says repeat, but it was started without: it ends after this pass.
    stored = three_songs()
    stored["repeat"] = 1
    player.store["playlist"] = stored
    playing(player, "Test Show", index=2, count=4)
    with pytest.raises(ToolError) as err:
        await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address)
    assert "repeats" not in str(err.value)
    # Started with repeat (fppd's repeat_mode 1), it goes on after this pass.
    player.store["playlist"] = three_songs()
    status = player.overrides["GET__api_fppd_status.json"]
    player.set_reply("GET", "/api/fppd/status", {**status, "repeat_mode": 1})
    with pytest.raises(ToolError, match="the end of this pass; it repeats until stopped"):
        await fpp_playlist_move("Test Show", "main", 1, 2, host=player.address)
