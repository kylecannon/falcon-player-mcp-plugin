"""fpp_playlist_save against the fake FPP: items from sequence headers, the
version 4 JSON, refusals, dry_run and the backup copy."""

import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.playlist import new_playlist, parse_item, sequence_entry
from fpp_mcp.tools import common
from fpp_mcp.tools.playlists import fpp_playlist_save
from fpp_mcp.tools.registry import _registry, load_all
from playlist_stock import LIGHT_SHOW, NOW, SONGS, entry, idle, playing, stock, three_songs

NAMES = [n for n, _, _ in SONGS]


@pytest.fixture(autouse=True)
def show(monkeypatch, tmp_path):
    """A temporary show folder, a fixed clock and a fresh run (no backups made yet)."""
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
    return fake_fpp


def posts(fake):
    return [(p, json.loads(b), t) for m, p, b, t in fake.bodies if m == "POST"]


def test_write_tools_are_player_tools_marked_destructive():
    load_all()
    tools = {fn.__name__: opts["annotations"] for fn, opts in _registry["player"]}
    for n in ("fpp_playlist_save", "fpp_playlist_add", "fpp_playlist_remove", "fpp_playlist_move",
              "fpp_playlist_set_item", "fpp_playlist_copy", "fpp_playlist_delete"):
        assert tools[n].destructive_hint is True and tools[n].read_only_hint is False, n


async def test_save_13_songs_stores_13_items_with_media_and_length(player, show):
    player.keep_playlist("Christmas 2026")
    out = json.loads(await fpp_playlist_save("Christmas 2026", NAMES, host=player.address))

    [(path, body, ctype)] = posts(player)
    assert path == "/api/playlist/Christmas 2026" and ctype == "application/json"
    assert body["version"] == 4 and body["name"] == "Christmas 2026"
    main = body["mainPlaylist"]
    assert len(main) == 13
    for item, (name, media, frames) in zip(main, SONGS):
        assert item == entry(f"{name}.fseq", media, round(frames * 25 / 1000, 3))
    # The reply is the stored playlist, read back after the write.
    assert player.requests[-1] == ("GET", "/api/playlist/Christmas%202026")
    stored = out["stored"]
    assert stored["items"] == 13 and len(stored["main"]) == 13
    assert stored["length"] == "40:24"  # near 40 minutes
    assert all(row[2] for row in stored["main"]) and all(row[3] for row in stored["main"])
    assert len(json.dumps(out, separators=(",", ":")).encode()) < 2000 and "omitted" not in out
    assert out["backup"] == "nothing to back up: it did not exist"


async def test_huntrx_media_comes_from_its_header_not_its_name(player):
    player.keep_playlist("One")
    out = json.loads(await fpp_playlist_save("One", ["HUNTRX - How Its Done"], host=player.address))
    [(_, body, _)] = posts(player)
    assert body["mainPlaylist"][0]["sequenceName"] == "HUNTRX - How Its Done.fseq"
    assert body["mainPlaylist"][0]["mediaName"] == "Huntrx How its done.mp3"  # not the decoy How Its Done.mp3
    assert out["stored"]["main"][0][2] == "Huntrx How its done.mp3"


async def test_a_sequence_without_media_is_a_sequence_item_and_sections_and_options_are_kept(player):
    player.keep_playlist("Mixed")
    await fpp_playlist_save(
        "Mixed", [LIGHT_SHOW[0], {"pause": 8}, {"command": "Volume Set", "args": [70]}],
        lead_in=[{"script": "lights-on.sh"}], lead_out=[NAMES[0]], repeat=True, random=True, desc="test",
        host=player.address)
    [(_, body, _)] = posts(player)
    assert body["mainPlaylist"][0] == entry("Arcade.fseq", None, 300.0)
    assert body["mainPlaylist"][1] == {"type": "pause", "enabled": 1, "playOnce": 0, "duration": 8.0}
    assert body["mainPlaylist"][2]["command"] == "Volume Set" and body["mainPlaylist"][2]["args"] == ["70"]
    assert body["leadIn"][0]["scriptName"] == "lights-on.sh"
    assert body["leadOut"][0]["mediaName"] == "Carol of the Bells.mp3"
    assert (body["repeat"], body["random"], body["desc"]) == (1, 1, "test")
    assert body["playlistInfo"]["total_items"] == 5


async def test_missing_sequence_refuses_lists_candidates_and_sends_nothing(player):
    with pytest.raises(ToolError) as err:
        await fpp_playlist_save("X", [NAMES[0], "Wham - Last Xmas", "Nothing Like It At All"], host=player.address)
    text = str(err.value)
    assert "Nothing was changed" in text
    assert "'Wham - Last Xmas.fseq' is not on FPP" in text and "Wham - Last Christmas.fseq" in text
    assert "'Nothing Like It At All.fseq' is not on FPP" in text
    assert posts(player) == []


async def test_media_the_player_lacks_is_never_guessed(player):
    # Header names the Mac's file, with the artist; FPP only has the title-named copy.
    from playlist_stock import meta

    player.set_reply("GET", "/api/sequence/Lindsey Stirling - Carol of the Bells.fseq/meta",
                     meta("x.fseq", 100, "/Users/demo/Music/Lindsey Stirling - Carol of the Bells.mp3"))
    with pytest.raises(ToolError) as err:
        await fpp_playlist_save("X", [NAMES[0]], host=player.address)
    text = str(err.value)
    assert "'Lindsey Stirling - Carol of the Bells.mp3' is not on FPP" in text
    assert "Carol of the Bells.mp3" in text and "{sequence: name, media: file}" in text
    assert posts(player) == []
    # Choosing one FPP has works, and a media file FPP lacks is refused.
    player.keep_playlist("X")
    await fpp_playlist_save("X", [{"sequence": NAMES[0], "media": "Carol of the Bells.mp3"}], host=player.address)
    assert posts(player)[0][1]["mainPlaylist"][0]["mediaName"] == "Carol of the Bells.mp3"
    with pytest.raises(ToolError, match="the media given 'Made Up.mp3' is not on FPP"):
        await fpp_playlist_save("X", [{"sequence": NAMES[0], "media": "Made Up.mp3"}], host=player.address)


async def test_a_title_named_file_is_listed_when_the_header_has_a_long_artist(player):
    from playlist_stock import meta

    player.set_reply("GET", "/api/sequence/The Kill - Sleigh Ride.fseq/meta",
                     meta("x.fseq", 100, "/Users/demo/Music/Trans-Siberian Orchestra Christmas Band - Sleigh Ride.mp3"))
    with pytest.raises(ToolError) as err:
        await fpp_playlist_save("X", ["The Kill - Sleigh Ride"], host=player.address)
    assert "(on FPP: 'Sleigh Ride.mp3'" in str(err.value)


async def test_dry_run_changes_nothing_and_shows_the_exact_json(player, show):
    store = player.keep_playlist("Christmas 2026", three_songs("Christmas 2026"))
    out = json.loads(await fpp_playlist_save("Christmas 2026", NAMES, dry_run=True, host=player.address))
    assert out["dry_run"] is True and "nothing" in out["changed"]
    assert posts(player) == [] and not any(m == "DELETE" for m, _ in player.requests)
    assert store["playlist"] == three_songs("Christmas 2026")
    assert not (show / "FPP backups").exists()
    send = out["would_send"]
    assert (send["method"], send["path"], send["content_type"]) == ("POST", "/api/playlist/Christmas%202026", "application/json")
    # Exactly what a real save sends.
    await fpp_playlist_save("Christmas 2026", NAMES, host=player.address)
    assert posts(player)[0][1] == send["body"]


async def test_first_write_saves_a_copy_under_fpp_backups_and_says_where(player, show):
    player.keep_playlist("Christmas 2026", three_songs("Christmas 2026"))
    out = json.loads(await fpp_playlist_save("Christmas 2026", NAMES[:2], host=player.address))
    folder = show / "FPP backups" / "2026-12-10"
    [copy] = list(folder.iterdir())
    assert out["backup"] == str(copy)
    saved = json.loads(copy.read_text())
    assert saved["mainPlaylist"] == three_songs()["mainPlaylist"]  # the playlist as it was before
    # The second change in the same run keeps the first copy and says so.
    again = json.loads(await fpp_playlist_save("Christmas 2026", NAMES[:3], host=player.address))
    assert again["backup"] == f"saved earlier in this run: {copy}"
    assert len(list(folder.iterdir())) == 1
    # A new run copies again, beside the first rather than over it.
    safety.forget_backups()
    third = json.loads(await fpp_playlist_save("Christmas 2026", NAMES[:1], host=player.address))
    assert third["backup"] != str(copy) and len(list(folder.iterdir())) == 2


async def test_without_a_show_folder_the_copy_goes_to_the_data_folder(player, monkeypatch, tmp_path):
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path / "no such folder"))
    monkeypatch.setenv("FPP_MCP_DATA_DIR", str(tmp_path / "plugin data"))
    player.keep_playlist("P", three_songs("P"))
    out = json.loads(await fpp_playlist_save("P", NAMES[:1], host=player.address))
    assert out["backup"].startswith(str(tmp_path / "plugin data" / "FPP backups" / "2026-12-10"))


async def test_with_no_show_folder_set_the_copy_goes_to_the_data_folder(player, monkeypatch, tmp_path):
    monkeypatch.delenv("FPP_SHOW_DIR")
    monkeypatch.setenv("FPP_MCP_DATA_DIR", str(tmp_path / "data"))
    player.keep_playlist("P", three_songs("P"))
    out = json.loads(await fpp_playlist_save("P", NAMES[:1], host=player.address))
    assert out["backup"].startswith(str(tmp_path / "data" / "FPP backups"))


async def test_replacing_the_playlist_that_plays_waits_unless_forced(player):
    player.keep_playlist("Christmas 2026", three_songs("Christmas 2026"))
    playing(player, "Christmas 2026")
    with pytest.raises(ToolError) as err:
        await fpp_playlist_save("Christmas 2026", NAMES, host=player.address)
    assert "'Christmas 2026' is playing" in str(err.value) and "force=true" in str(err.value)
    assert posts(player) == []
    out = json.loads(await fpp_playlist_save("Christmas 2026", NAMES, force=True, host=player.address))
    assert out["stored"]["items"] == 13 and "forced" in out


def test_builder_shapes():
    assert parse_item("Song").name == "Song.fseq" and parse_item("Song.FSEQ").name == "Song.FSEQ"
    with pytest.raises(ToolError):
        parse_item({"pause": 0})
    with pytest.raises(ToolError):
        parse_item(42)
    body = new_playlist("N", {"mainPlaylist": [sequence_entry("a.fseq", "a.mp3", 10.0)]})
    assert body["playlistInfo"]["total_duration"] == 10.0 and body["empty"] is False
    assert list(body)[:8] == ["name", "version", "repeat", "loopCount", "desc", "random",
                              "globalPauseBetweenSequencesMS", "empty"]
