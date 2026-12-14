"""fpp_upload against a fake player that keeps the files it is sent, and a temporary show folder."""

import json
import os
import time
from datetime import datetime
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.tools import upload
from fpp_mcp.tools.registry import _registry, load_all
from fpp_mcp.tools.upload import fpp_upload
from playlist_stock import idle, playing

OLD = "12/08/26  07:00 PM"


def stamp(*ymdhm):
    return datetime(*ymdhm).timestamp()


class Player:
    """FPP's file routes: POST /api/file/<dir>/<name> stores, GET /api/files/<dir> lists."""

    def __init__(self, fake):
        self.fake = fake
        self.files = {"Sequences": {}, "Music": {}}  # name -> [bytes, mtime text]
        self.reject: dict[str, str] = {}  # name -> status text FPP answers with, as HTTP 200
        self.keep_half: set[str] = set()
        for d in self.files:
            fake.set_reply("GET", f"/api/files/{d}", lambda m, p, b, d=d: self.listing(d))
        idle(fake)

    def have(self, folder, name, data, when=OLD):
        self.files[folder][name] = [bytearray(data), when]
        self.route(folder, name)

    def route(self, folder, name):
        self.fake.set_reply("POST", f"/api/file/{folder}/{name}", lambda m, p, b: self.post(folder, name, b))

    def listing(self, folder):
        return {"status": "ok", "files": [{"name": n, "mtime": t, "sizeBytes": len(d)}
                                          for n, (d, t) in self.files[folder].items()]}

    def post(self, folder, name, body):
        query = parse_qs(urlsplit(self.fake.requests[-1][1]).query)
        if name in self.reject:
            return {"status": self.reject[name], "file": name}
        store = self.files[folder].setdefault(name, [bytearray(), OLD])
        sent = len(body)
        if name in self.keep_half:
            body = body[: len(body) // 2]
        if "sb" in query:  # FPP opens the file "c+" and writes at sb * bs
            at = int(query["sb"][0]) * int(query["bs"][0])
            store[0][at:at + len(body)] = body
        else:  # FPP opens it "w": replaced
            store[0] = bytearray(body)
        store[1] = datetime.now().strftime("%m/%d/%y  %I:%M %p")
        return {"status": "OK", "file": name, "dir": folder, "written": sent, "size": len(store[0]), "offset": 0}

    def posts(self):
        return [(unquote(p.split("?")[0]), p) for m, p in self.fake.requests if m == "POST"]


@pytest.fixture
def show(monkeypatch, tmp_path):
    folder = tmp_path / "show"
    (folder / "Light Shows").mkdir(parents=True)
    monkeypatch.setenv("FPP_SHOW_DIR", str(folder))
    return folder


@pytest.fixture
def player(fake_fpp):
    return Player(fake_fpp)


def make(folder, name, data, when=(2026, 12, 7, 9, 0)):
    (folder / name).write_bytes(data)
    os.utime(folder / name, (stamp(*when),) * 2)


def stocked(show, player):
    """A.fseq current, B.fseq touched since FPP's copy, C.fseq new, D.fseq smaller on FPP (converted), song.mp3 new."""
    d = show / "Light Shows"
    make(d, "A.fseq", b"a" * 20)
    make(d, "B.fseq", b"b" * 30, (2026, 12, 9, 23, 0))
    make(d, "C.fseq", b"c" * 40)
    make(d, "D.fseq", b"d" * 50)
    make(d, "song.mp3", b"m" * 25)
    make(d, "notes.txt", b"x")
    player.have("Sequences", "A.fseq", b"a" * 20)
    player.have("Sequences", "B.fseq", b"o" * 30)
    player.have("Sequences", "D.fseq", b"d" * 10, "12/10/26  07:00 PM")
    for name in ("C.fseq", ):
        player.route("Sequences", name)
    player.route("Music", "song.mp3")


def test_it_is_a_destructive_local_tool():
    load_all()
    ann = {fn.__name__: o["annotations"] for fn, o in _registry["local"]}
    assert ann["fpp_upload"].read_only_hint is False and ann["fpp_upload"].destructive_hint is True


async def test_only_changed_files_go_and_a_second_call_sends_nothing(fake_fpp, show, player):
    stocked(show, player)
    out = json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))
    assert [(r[0], r[1]) for r in out["uploaded"]] == [("B.fseq", "Sequences"), ("C.fseq", "Sequences"), ("song.mp3", "Music")]
    assert out["confirmed"] is True and all(r[3] == "ok" for r in out["uploaded"])
    assert out["unchanged"] == ["A.fseq"] and out["size_differs_only"] == ["D.fseq"]
    assert [p for p, _ in player.posts()] == ["/api/file/Sequences/B.fseq", "/api/file/Sequences/C.fseq", "/api/file/Music/song.mp3"]
    assert bytes(player.files["Sequences"]["B.fseq"][0]) == b"b" * 30 and bytes(player.files["Sequences"]["D.fseq"][0]) == b"d" * 10
    assert "as it is on disk" in out["note"] and len(json.dumps(out)) < 2000

    before = len(player.posts())
    again = json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))
    assert again["uploaded"] == [] and len(player.posts()) == before


async def test_only_changed_off_sends_every_file(fake_fpp, show, player):
    stocked(show, player)
    out = json.loads(await fpp_upload(["Light Shows/*.fseq"], only_changed=False, host=fake_fpp.address))
    assert [r[0] for r in out["uploaded"]] == ["A.fseq", "B.fseq", "C.fseq", "D.fseq"]
    assert bytes(player.files["Sequences"]["D.fseq"][0]) == b"d" * 50


async def test_the_sequence_playing_is_refused_by_name_and_goes_with_force(fake_fpp, show, player):
    stocked(show, player)
    playing(fake_fpp, "Upbeat", 1, 3)
    fake_fpp.set_reply("GET", "/api/fppd/status", {
        "status_name": "playing", "current_playlist": {"playlist": "Upbeat", "index": "1", "count": "3"},
        "current_sequence": "B.fseq"})
    with pytest.raises(ToolError, match=r"Nothing was uploaded: 'B.fseq' is playing in playlist 'Upbeat'"):
        await fpp_upload("Light Shows", host=fake_fpp.address)
    assert player.posts() == []
    out = json.loads(await fpp_upload("Light Shows", force=True, host=fake_fpp.address))
    assert out["forced"] is True and "B.fseq" in [r[0] for r in out["uploaded"]]
    assert bytes(player.files["Sequences"]["B.fseq"][0]) == b"b" * 30


async def test_a_file_that_is_not_playing_is_not_held_up(fake_fpp, show, player):
    stocked(show, player)
    fake_fpp.set_reply("GET", "/api/fppd/status", {"status_name": "playing", "current_sequence": "A.fseq",
                                                   "current_playlist": {"playlist": "Upbeat"}})
    out = json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))  # A.fseq is up to date, so not replaced
    assert len(out["uploaded"]) == 3


async def test_dry_run_lists_and_sends_nothing(fake_fpp, show, player):
    stocked(show, player)
    out = json.loads(await fpp_upload("Light Shows", dry_run=True, host=fake_fpp.address))
    assert out["dry_run"] is True and out["changed"].startswith("nothing")
    assert [r[0] for r in out["would_upload"]] == ["B.fseq", "C.fseq", "song.mp3"]
    assert out["would_upload"][0][3] == "newer on disk"
    assert player.posts() == []
    assert all(m == "GET" for m, _ in fake_fpp.requests)
    assert bytes(player.files["Sequences"]["B.fseq"][0]) == b"o" * 30


async def test_dry_run_names_the_refusal_without_raising(fake_fpp, show, player):
    stocked(show, player)
    fake_fpp.set_reply("GET", "/api/fppd/status", {"status_name": "playing", "current_sequence": "C.fseq",
                                                   "current_playlist": {"playlist": ""}})
    player.have("Sequences", "C.fseq", b"z" * 5, "12/01/26  07:00 PM")
    out = json.loads(await fpp_upload("Light Shows", dry_run=True, host=fake_fpp.address))
    assert "'C.fseq' is playing" in out["would_refuse"] and player.posts() == []


async def test_a_large_file_goes_in_blocks_and_replaces_a_longer_copy(monkeypatch, fake_fpp, show, player):
    monkeypatch.setattr(upload, "BLOCK_BYTES", 16)
    data = bytes(range(40))
    make(show, "Big.fseq", data, (2026, 12, 9, 23, 0))
    player.have("Sequences", "Big.fseq", b"L" * 100)  # the copy on FPP is longer
    out = json.loads(await fpp_upload("Big.fseq", host=fake_fpp.address))
    assert out["uploaded"] == [["Big.fseq", "Sequences", 40, "ok"]]
    urls = [p for _, p in player.posts()]
    assert urls == ["/api/file/Sequences/Big.fseq", "/api/file/Sequences/Big.fseq?bs=16&sb=1",
                    "/api/file/Sequences/Big.fseq?bs=16&sb=2"]
    assert bytes(player.files["Sequences"]["Big.fseq"][0]) == data  # no stale tail


async def test_progress_is_reported_per_block(monkeypatch, fake_fpp, show, player):
    monkeypatch.setattr(upload, "BLOCK_BYTES", 16)
    make(show, "Big.fseq", b"q" * 40, (2026, 12, 9, 23, 0))
    player.route("Sequences", "Big.fseq")

    class Ctx:
        def __init__(self):
            self.seen = []

        async def report_progress(self, progress, total=None, message=None):
            self.seen.append((progress, total, message))

    ctx = Ctx()
    await fpp_upload("Big.fseq", host=fake_fpp.address, ctx=ctx)
    assert [s[0] for s in ctx.seen] == [16, 32, 40] and {s[1] for s in ctx.seen} == {40}


async def test_http_200_with_an_error_status_is_an_error(fake_fpp, show, player):
    stocked(show, player)
    player.reject["C.fseq"] = "Invalid Directory"
    with pytest.raises(ToolError, match=r"Uploaded 2 of 3 files; problems: C.fseq: .*Invalid Directory"):
        await fpp_upload("Light Shows", host=fake_fpp.address)
    assert len(player.posts()) == 3  # the other files still went


async def test_a_size_that_does_not_read_back_is_reported(fake_fpp, show, player):
    stocked(show, player)
    player.keep_half.add("song.mp3")
    with pytest.raises(ToolError, match=r"song.mp3 \(FPP lists 12 bytes, sent 25\)"):
        await fpp_upload("Light Shows", host=fake_fpp.address)


async def test_names_in_two_folders_are_a_conflict_and_other_files_are_refused_by_name(fake_fpp, show, player):
    make(show, "A.fseq", b"1")
    make(show / "Light Shows", "A.fseq", b"2")
    player.route("Sequences", "A.fseq")
    with pytest.raises(ToolError, match="No sequence or audio file"):
        await fpp_upload([".", "Light Shows"], host=fake_fpp.address)
    make(show, "n.txt", b"x")
    with pytest.raises(ToolError, match="'n.txt' is not a sequence"):
        await fpp_upload("n.txt", host=fake_fpp.address)
    assert player.posts() == []


async def test_a_path_outside_the_show_folder_is_refused(fake_fpp, show, player):
    with pytest.raises(ToolError, match="outside the show folder"):
        await fpp_upload("/etc", host=fake_fpp.address)


async def test_a_link_in_a_named_folder_to_a_file_outside_is_not_sent(fake_fpp, show, player, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    make(outside, "Secret.fseq", b"s" * 33)
    (show / "Light Shows" / "Link.fseq").symlink_to(outside / "Secret.fseq")
    make(show / "Light Shows", "Real.fseq", b"r" * 5)
    player.route("Sequences", "Real.fseq")
    player.route("Sequences", "Link.fseq")
    player.route("Sequences", "Secret.fseq")
    out = json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))
    assert [r[0] for r in out["uploaded"]] == ["Real.fseq"]
    assert [p for p, _ in player.posts()] == ["/api/file/Sequences/Real.fseq"]


async def test_many_conflicts_keep_the_reply_under_2_kb(fake_fpp, show, player):
    from fpp_mcp.tools import common

    deep = show / ("a much longer folder name for the duplicate copies " * 2).strip()
    deep.mkdir()
    for i in range(40):
        make(show / "Light Shows", f"Song number {i:02d} with a long title.fseq", b"1")
        make(deep, f"Song number {i:02d} with a long title.fseq", b"2")
    make(show / "Light Shows", "Only.fseq", b"o")
    player.route("Sequences", "Only.fseq")
    text = await fpp_upload(["Light Shows", deep.name], host=fake_fpp.address)
    assert len(text.encode()) <= common.LIMIT
    out = json.loads(text)
    assert out["omitted"] and out["more"]


async def test_many_failures_keep_the_error_short(fake_fpp, show, player):
    for i in range(120):
        name = f"Song number {i:03d} with a long title.fseq"
        make(show / "Light Shows", name, b"x")
        player.route("Sequences", name)
        player.reject[name] = "Invalid Directory"
    with pytest.raises(ToolError) as err:
        await fpp_upload("Light Shows", host=fake_fpp.address)
    assert len(str(err.value)) < 2000 and "and 115 more" in str(err.value)


async def test_a_name_with_brackets_is_a_file_not_a_wildcard(fake_fpp, show, player):
    make(show / "Light Shows", "Song [Live].mp3", b"m" * 4)
    player.route("Music", "Song [Live].mp3")
    out = json.loads(await fpp_upload("Light Shows/Song [Live].mp3", host=fake_fpp.address))
    assert [r[0] for r in out["uploaded"]] == ["Song [Live].mp3"]


def cut_after(player, folder, name, blocks):
    """The player takes `blocks` requests for this file, then answers HTTP 500 until mended."""
    left = [blocks]

    def post(m, p, b):
        if left[0] <= 0:
            return 500, {"error": "gone"}
        left[0] -= 1
        return player.post(folder, name, b)

    player.fake.set_reply("POST", f"/api/file/{folder}/{name}", post)


async def test_a_cut_off_upload_is_named_and_the_next_call_sends_it_again(monkeypatch, fake_fpp, show, player):
    monkeypatch.setattr(upload, "BLOCK_BYTES", 10)
    make(show / "Light Shows", "Big.fseq", b"z" * 35)
    cut_after(player, "Sequences", "Big.fseq", 2)
    with pytest.raises(ToolError) as err:
        await fpp_upload("Light Shows", host=fake_fpp.address)
    assert "may hold only part of: Big.fseq" in str(err.value) and "only_changed=false" in str(err.value)
    assert len(player.files["Sequences"]["Big.fseq"][0]) == 20  # newer and shorter, like a converted copy
    player.route("Sequences", "Big.fseq")
    out = json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))
    assert [r[0] for r in out["uploaded"]] == ["Big.fseq"] and out["confirmed"] is True
    assert bytes(player.files["Sequences"]["Big.fseq"][0]) == b"z" * 35
    assert json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))["uploaded"] == []


async def test_files_that_could_not_be_confirmed_are_named(fake_fpp, show, player):
    make(show / "Light Shows", "A.fseq", b"a" * 20)
    player.route("Sequences", "A.fseq")
    seen = []

    def listing(m, p, b):
        seen.append(p)
        return player.listing("Sequences") if len(seen) == 1 else (500, {"error": "gone"})

    fake_fpp.set_reply("GET", "/api/files/Sequences", listing)
    with pytest.raises(ToolError) as err:
        await fpp_upload("Light Shows", host=fake_fpp.address)
    assert "A.fseq" in str(err.value) and "could not be confirmed" in str(err.value)


async def test_long_names_keep_the_error_under_2_kb(fake_fpp, show, player):
    for i in range(9):
        name = f"{i} " + "x" * 230 + ".fseq"
        make(show / "Light Shows", name, b"x")
        player.route("Sequences", name)
        player.keep_half.add(name)
    with pytest.raises(ToolError) as err:
        await fpp_upload("Light Shows", host=fake_fpp.address)
    assert "and 4 more" in str(err.value) and len(str(err.value).encode()) < 2000


async def test_a_copy_mended_by_someone_else_is_no_longer_unfinished(monkeypatch, fake_fpp, show, player):
    make(show / "Light Shows", "Big.fseq", b"z" * 35)
    cut_after(player, "Sequences", "Big.fseq", 0)
    with pytest.raises(ToolError):
        await fpp_upload("Light Shows", host=fake_fpp.address)
    player.have("Sequences", "Big.fseq", b"z" * 35)
    assert json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))["uploaded"] == []
    player.have("Sequences", "Big.fseq", b"z" * 9, "12/10/26  07:00 PM")  # xLights' own converted copy
    assert json.loads(await fpp_upload("Light Shows", host=fake_fpp.address))["size_differs_only"] == ["Big.fseq"]
