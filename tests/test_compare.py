"""fpp_compare against the fake FPP and a temporary show folder.

The fake player's file list is FPP 10.4's GET /api/files/{dir} shape
(GetFilesHelper, www/api/controllers/files.php): mtime is PHP
date('m/d/y  h:i A') in the player's zone (America/New_York in the fixtures).
"""

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.tools import local
from fpp_mcp.tools.registry import _registry, load_all

NY = ZoneInfo("America/New_York")


def stamp(year, month, day, hour, minute) -> float:
    return datetime(year, month, day, hour, minute, tzinfo=NY).timestamp()


@pytest.fixture
def show(tmp_path, monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    seq = tmp_path / "Sequences"
    seq.mkdir()
    for name, size in (("A.fseq", 100), ("B.fseq", 200), ("C.fseq", 300)):
        f = seq / name
        f.write_bytes(b"x" * size)
        os.utime(f, (stamp(2026, 12, 9, 10, 0),) * 2)
    return seq


def fpp_lists(fake, files):
    fake.set_reply("GET", "/api/files/Sequences", {"status": "ok", "files": [
        {"name": n, "sizeBytes": size, "mtime": when} for n, size, when in files]})


def test_compare_is_a_read_only_local_tool():
    load_all()
    ann = {fn.__name__: o["annotations"] for fn, o in _registry["local"]}
    assert ann["fpp_compare"].read_only_hint is True and ann["fpp_outputs"].read_only_hint is True


async def test_one_touched_file_differs_and_the_rest_are_same_in_one_call(fake_fpp, show):
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 200, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["up_to_date"] is True and sorted(out["same"]) == ["A.fseq", "B.fseq", "C.fseq"] and out["differs"] == []
    calls_before = len(fake_fpp.requests)

    os.utime(show / "B.fseq", (stamp(2026, 12, 11, 9, 30),) * 2)  # touched: newer than FPP's copy
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["differs"] == [["B.fseq", "newer on disk", 200, 200]]
    assert out["same"] == ["A.fseq", "C.fseq"] and out["same_count"] == 2
    assert out["up_to_date"] is False and out["missing_on_fpp"] == [] and out["only_on_fpp"] == []
    assert len(fake_fpp.requests) - calls_before <= 4  # one comparison needs no second tool call


async def test_size_missing_and_extra_files(fake_fpp, show):
    (show / "D.fseq").write_bytes(b"y" * 10)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 999, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM"), ("Old.fseq", 5, "12/01/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["differs"] == [] and out["size_differs_fpp_newer"] == [["B.fseq", 200, 999]]
    assert out["up_to_date"] is False  # D.fseq is missing
    assert out["missing_on_fpp"] == ["D.fseq"] and out["only_on_fpp"] == ["Old.fseq"]
    assert out["same"] == ["A.fseq", "C.fseq"]


async def test_only_fseq_files_are_compared_in_sequences_unless_a_pattern_is_given(fake_fpp, show):
    (show / "A.xsq").write_bytes(b"x")
    (show / "Z.xsq").write_bytes(b"x")
    fpp_lists(fake_fpp, [(n, s, "12/09/26  07:00 PM") for n, s in (("A.fseq", 100), ("B.fseq", 200), ("C.fseq", 300))])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["missing_on_fpp"] == [] and out["up_to_date"] is True and out["same_count"] == 3
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", pattern="*.xsq", host=fake_fpp.address))
    assert out["missing_on_fpp"] == ["A.xsq", "Z.xsq"]


async def test_newer_on_disk_wins_over_a_size_difference(fake_fpp, show):
    os.utime(show / "B.fseq", (stamp(2026, 12, 11, 9, 30),) * 2)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 150, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["differs"] == [["B.fseq", "newer on disk", 200, 150]] and out["size_differs_fpp_newer"] == []


async def test_size_only_difference_with_newer_fpp_copy_is_up_to_date(fake_fpp, show):
    fpp_lists(fake_fpp, [("A.fseq", 90, "12/10/26  07:00 PM"), ("B.fseq", 200, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["up_to_date"] is True and out["size_differs_fpp_newer"] == [["A.fseq", 100, 90]]
    assert out["size_differs_fpp_newer_count"] == 1 and out["same_count"] == 2


async def test_several_local_folders_against_one_flat_fpp_folder(fake_fpp, show, tmp_path):
    other = tmp_path / "Light Shows"
    other.mkdir()
    (other / "D.fseq").write_bytes(b"y" * 10)
    os.utime(other / "D.fseq", (stamp(2026, 12, 9, 10, 0),) * 2)
    fpp_lists(fake_fpp, [(n, s, "12/09/26  07:00 PM") for n, s in (("A.fseq", 100), ("B.fseq", 200), ("C.fseq", 300), ("D.fseq", 10))])
    out = json.loads(await local.fpp_compare(["Sequences", "Light Shows"], "Sequences", host=fake_fpp.address))
    assert out["only_on_fpp"] == [] and out["up_to_date"] is True and out["same_count"] == 4
    (other / "A.fseq").write_bytes(b"q")
    out = json.loads(await local.fpp_compare(["Sequences", "Light Shows"], "Sequences", host=fake_fpp.address))
    assert out["conflicts"] == [["A.fseq", [str(show), str(other)]]] and out["up_to_date"] is False
    assert "A.fseq" not in out["only_on_fpp"]


async def test_same_minute_is_same_and_a_newer_player_copy_is_same(fake_fpp, show):
    # FPP prints minutes only: a file saved at 10:00:40 and uploaded at 10:00:55 is up to date.
    os.utime(show / "A.fseq", (stamp(2026, 12, 9, 19, 0) + 40,) * 2)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 200, "12/10/26  07:00 PM"),
                         ("C.fseq", 300, "12/10/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["up_to_date"] is True and out["same_count"] == 3


async def test_pattern_applies_to_both_sides_and_hidden_files_are_skipped(fake_fpp, show):
    (show / ".DS_Store").write_bytes(b"z")
    (show / "notes.txt").write_bytes(b"z")
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("other.mp3", 5, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", pattern="*.FSEQ", host=fake_fpp.address))
    assert out["missing_on_fpp"] == ["B.fseq", "C.fseq"] and out["only_on_fpp"] == []


async def test_compare_with_ui_password(fake_fpp, show, monkeypatch):
    fake_fpp.password = "secret-pw-123"
    monkeypatch.setenv("FPP_PASSWORD", "secret-pw-123")
    monkeypatch.setenv("FPP_HOST", fake_fpp.address)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["missing_on_fpp"] == ["B.fseq", "C.fseq"]


async def test_compare_stays_inside_the_show_folder(fake_fpp, show, tmp_path):
    with pytest.raises(ToolError, match="outside the show folder"):
        await local.fpp_compare("..", "Sequences", host=fake_fpp.address)
    with pytest.raises(ToolError, match="does not exist"):
        await local.fpp_compare("Nope", "Sequences", host=fake_fpp.address)
    with pytest.raises(ToolError, match="plain FPP folder"):
        await local.fpp_compare("Sequences", "../x", host=fake_fpp.address)


async def test_reply_stays_under_2kb_for_many_files(fake_fpp, show):
    for i in range(120):
        (show / f"Song number {i:03d}.fseq").write_bytes(b"x")
    fpp_lists(fake_fpp, [])
    text = await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address)
    out = json.loads(text)
    assert len(text.encode()) <= 2000 and out["missing_on_fpp_count"] == 123
    assert out["omitted"] == {"missing_on_fpp": 123 - len(out["missing_on_fpp"])}
    assert out["same_count"] == 0 and out["differs_count"] == 0 and out["only_on_fpp_count"] == 0


async def test_trimming_takes_the_lists_that_matter_last_and_names_each_loss(fake_fpp, show):
    for i in range(60):
        (show / f"Song {i:03d}.fseq").write_bytes(b"x")
        os.utime(show / f"Song {i:03d}.fseq", (stamp(2026, 12, 9, 10, 0),) * 2)
    os.utime(show / "A.fseq", (stamp(2026, 12, 11, 9, 30),) * 2)
    fpp_lists(fake_fpp, [(f"Song {i:03d}.fseq", 1, "12/09/26  07:00 PM") for i in range(60)]
              + [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 200, "12/09/26  07:00 PM")]
              + [(f"Only {i:03d}.fseq", 1, "12/09/26  07:00 PM") for i in range(60)])
    text = await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address)
    out = json.loads(text)
    assert len(text.encode()) <= 2000
    assert out["differs"] == [["A.fseq", "newer on disk", 100, 100]]
    assert out["same_count"] == 61 and out["only_on_fpp_count"] == 60
    assert out["omitted"] == {"same": 61 - len(out["same"])} and out["omitted"]["same"] > 0
    assert len(out["only_on_fpp"]) == 60  # only the first list in the trim order lost rows


def test_a_folder_named_twice_is_one_folder(tmp_path):
    from fpp_mcp.compare import local_files_multi

    (tmp_path / "A.fseq").write_bytes(b"x")
    files, conflicts = local_files_multi([tmp_path, tmp_path / "." ], None)
    assert list(files) == ["A.fseq"] and conflicts == {}


def test_music_default_compares_audio_only_and_patterns_take_commas():
    from fpp_mcp.compare import effective_pattern, matches

    pat = effective_pattern("Music", None)
    assert matches("Carol.MP3", pat) and matches("x.m4a", pat)
    assert not matches("xlights_networks.xml", pat) and not matches("Circles.fseq", pat)
    assert effective_pattern("Music", "*.wav") == "*.wav"
    assert matches("a.fseq", "*.xsq, *.fseq") and not matches("a.xml", "*.xsq,*.fseq")


# -- fixes from the whole-repo review

async def test_a_name_stored_nfd_locally_and_nfc_on_the_player_is_the_same_file(fake_fpp, show):
    import unicodedata

    nfd = unicodedata.normalize("NFD", "Café Noël.fseq")
    nfc = unicodedata.normalize("NFC", "Café Noël.fseq")
    assert nfd != nfc
    (show / nfd).write_bytes(b"x" * 50)
    os.utime(show / nfd, (stamp(2026, 12, 9, 10, 0),) * 2)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 200, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM"), (nfc, 50, "12/09/26  07:00 PM"),
                         (unicodedata.normalize("NFD", "Zoë.fseq"), 5, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["missing_on_fpp"] == [] and out["up_to_date"] is True
    assert out["same_count"] == 4 and nfd in out["same"]  # the local spelling is shown
    assert out["only_on_fpp"] == [unicodedata.normalize("NFD", "Zoë.fseq")]  # the player's spelling is shown


async def test_compare_reports_the_players_clock_drift_and_warns_beyond_a_minute(fake_fpp, show, monkeypatch):
    from datetime import timedelta, timezone

    from fpp_mcp.tools import common

    player = datetime(2026, 12, 11, 20, 30, 12, tzinfo=timezone.utc)  # the fake player's /api/time
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 200, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM")])
    monkeypatch.setattr(common, "local_now", lambda: (player - timedelta(seconds=30)).astimezone())
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["drift_s"] == 30 and "note" not in out
    monkeypatch.setattr(common, "local_now", lambda: (player - timedelta(seconds=300)).astimezone())
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["drift_s"] == 300 and "off by 300 s" in out["note"] and "within 300 s" in out["note"]
    fake_fpp.refuse = {"/api/time": 500}
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["drift_s"] is None and "note" not in out


def test_a_player_holding_both_spellings_loses_neither_file():
    import unicodedata

    from fpp_mcp.compare import compare_folders
    from fpp_mcp.tools.common import PlayerClock

    nfd = unicodedata.normalize("NFD", "Zoë.fseq")
    nfc = unicodedata.normalize("NFC", "Zoë.fseq")
    clock = PlayerClock(local_now=datetime(2026, 12, 10, tzinfo=ZoneInfo('America/Los_Angeles')), tz=ZoneInfo('America/Los_Angeles'))
    remote = [{"name": nfc, "sizeBytes": 5, "mtime": "12/09/26  07:00 PM"},
              {"name": nfd, "sizeBytes": 5, "mtime": "12/09/26  07:00 PM"}]
    out = compare_folders({nfd: (5, stamp(2026, 12, 9, 10, 0))}, remote, clock)
    assert out.same == [nfd] and out.only_on_fpp == [nfc]
    out = compare_folders({}, remote, clock)
    assert sorted(out.only_on_fpp) == sorted([nfc, nfd])


def test_mixed_spellings_across_two_local_folders_are_a_conflict(tmp_path):
    import unicodedata

    from fpp_mcp.compare import local_files_multi

    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    (a / unicodedata.normalize("NFD", "Zoë.fseq")).write_bytes(b"1")
    (b / unicodedata.normalize("NFC", "Zoë.fseq")).write_bytes(b"1")
    files, conflicts = local_files_multi([a, b], None)
    assert files == {} and len(conflicts) == 1 and len(next(iter(conflicts.values()))) == 2


async def test_without_fpp_show_dir_the_folder_tools_name_the_setting(fake_fpp, monkeypatch):
    from fpp_mcp.tools.read import fpp_fseq_info
    from fpp_mcp.tools.upload import fpp_upload

    monkeypatch.delenv("FPP_SHOW_DIR", raising=False)
    for call in (
        lambda: local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address),
        lambda: local.fpp_outputs(host=fake_fpp.address),
        lambda: fpp_upload("Sequences", host=fake_fpp.address),
        lambda: fpp_fseq_info(path="A.fseq", host=fake_fpp.address),
    ):
        with pytest.raises(ToolError, match="Set FPP_SHOW_DIR to the xLights show folder"):
            await call()
