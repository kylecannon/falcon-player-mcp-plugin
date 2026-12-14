"""Local .fseq header reading. Fixtures under tests/fixtures/show/Sequences are
small files written to the layout in FPP's FSEQFile.cpp: Small.fseq is v2 with two
sparse ranges and mf/sp variable headers; Legacy.fseq is v1."""

import json
import shutil
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.fseq import FseqError, read_fseq_header
from fpp_mcp.tools import read

SHOW = Path(__file__).parent / "fixtures" / "show"
SAME_FIELDS = {"name", "version", "channels", "max_channel", "frames", "step_ms", "fps", "length", "length_s",
               "sparse_ranges", "compression", "media_file", "media_header"}


@pytest.fixture(autouse=True)
def show(monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(SHOW))


async def test_local_v2_gives_the_same_fields_as_a_sequence_on_the_player(fake_fpp):
    local = json.loads(await read.fpp_fseq_info(path="Sequences/Small.fseq"))
    remote = json.loads(await read.fpp_fseq_info("Carol of the Bells.fseq", host=fake_fpp.address))
    assert set(local) == set(remote) == SAME_FIELDS
    assert local == {
        "name": "Small.fseq", "version": "2.0", "channels": 100, "max_channel": 120, "frames": 20, "step_ms": 50,
        "fps": 20.0, "length": "0:01", "length_s": 1.0, "sparse_ranges": [[0, 40], [60, 60]],
        "compression": "none", "media_file": "Small Song.mp3", "media_header": "/Users/demo/Music/Small Song.mp3",
    }


async def test_local_v1_header_and_windows_media_path():
    out = json.loads(await read.fpp_fseq_info(path="Sequences/Legacy.fseq"))
    assert (out["version"], out["channels"], out["frames"], out["step_ms"]) == ("1.0", 64, 10, 100)
    assert out["media_file"] == "Old Song.mp3" and out["sparse_ranges"] == []


async def test_only_the_header_is_read(tmp_path, monkeypatch):
    # A file cut off right after its header still answers; as FPP does for an uncompressed file,
    # the frames it holds are counted from its size (none here).
    src = (SHOW / "Sequences" / "Small.fseq").read_bytes()
    offset = int.from_bytes(src[4:6], "little")
    (tmp_path / "Cut.fseq").write_bytes(src[:offset])
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    out = json.loads(await read.fpp_fseq_info(path="Cut.fseq"))
    assert out["frames"] == 0 and out["channels"] == 100 and out["media_file"] == "Small Song.mp3"


async def test_real_show_file_with_833_compression_blocks():
    # Carol Header.fseq is the first 6,864 bytes (the whole header) of a real show sequence:
    # v2.2, zstd, 833 blocks (needs the 12-bit count), four sparse ranges, media file named.
    # FPP's own reading of this header: 833 blocks end at byte 6696, the ranges at 6720, and
    # the ranges add up to the 7,653 channels.
    raw = read_fseq_header(SHOW / "Sequences" / "Carol Header.fseq")
    assert raw["Ranges"] == [{"Start": 0, "Length": 4314}, {"Start": 4320, "Length": 288},
                             {"Start": 4620, "Length": 144}, {"Start": 4770, "Length": 2907}]
    assert sum(r["Length"] for r in raw["Ranges"]) == raw["ChannelCount"] == 7653
    assert raw["MaxChannel"] == 7677 and raw["NumFrames"] == 6640 and raw["StepTime"] == 25
    out = json.loads(await read.fpp_fseq_info(path="Sequences/Carol Header.fseq"))
    assert out["media_file"] == "Carol of the Bells.mp3" and out["compression"] == "zstd"
    assert out["max_channel"] == 7677 and out["length"] == "2:46"


def variable(code: bytes, data: bytes) -> bytes:
    return (len(data) + 4).to_bytes(2, "little") + code + data


def v1_file(headers: bytes, magic=b"PSEQ", header_len=28, channels=64, frames=10, step=100, data_frames=10):
    offset = (28 + len(headers) + 3) // 4 * 4
    head = bytearray(offset)
    head[0:4] = magic
    head[4:6] = offset.to_bytes(2, "little")
    head[7] = 1
    head[8:10] = header_len.to_bytes(2, "little")
    head[10:14] = channels.to_bytes(4, "little")
    head[14:18] = frames.to_bytes(4, "little")
    head[18] = step
    head[28 : 28 + len(headers)] = headers
    return bytes(head) + bytes(channels * data_frames)


def test_v1_written_by_fpp_has_28_at_bytes_8_to_9(tmp_path):
    # FPP's v1 writer puts 28 (the fixed header) at bytes 8-9; variable headers still run to the data offset.
    f = tmp_path / "Fpp.fseq"
    f.write_bytes(v1_file(variable(b"mf", b"/music/Song.mp3\0") + variable(b"sp", b"xLights\0"), magic=b"FSEQ"))
    assert f.read_bytes()[8:10] == b"\x1c\x00"
    raw = read_fseq_header(f)
    assert raw["variableHeaders"] == {"mf": "/music/Song.mp3", "sp": "xLights"}
    assert raw["Version"] == "1.0" and raw["ChannelCount"] == raw["MaxChannel"] == 64 and raw["NumFrames"] == 10


def test_v1_step_is_one_byte_and_zero_means_50(tmp_path):
    (tmp_path / "Zero.fseq").write_bytes(v1_file(b"", step=0))
    assert read_fseq_header(tmp_path / "Zero.fseq")["StepTime"] == 50


def test_eseq_effect_file(tmp_path):
    head = bytearray(20)
    head[0:4] = b"ESEQ"
    head[8:12] = (30).to_bytes(4, "little")
    head[12:16] = (101).to_bytes(4, "little")
    head[16:20] = (30).to_bytes(4, "little")
    (tmp_path / "Fx.eseq").write_bytes(bytes(head) + bytes(30 * 7))
    raw = read_fseq_header(tmp_path / "Fx.eseq")
    assert raw["Ranges"] == [{"Start": 100, "Length": 30}] and raw["MaxChannel"] == 130
    assert (raw["ChannelCount"], raw["NumFrames"], raw["StepTime"]) == (30, 7, 50)


def test_max_channel_is_the_larger_of_channel_count_and_range_ends(tmp_path):
    data = bytearray((SHOW / "Sequences" / "Small.fseq").read_bytes())
    # Small.fseq: 100 channels, ranges [0,40] and [60,60]; make the channel count 130.
    data[10:14] = (130).to_bytes(4, "little")
    (tmp_path / "Big.fseq").write_bytes(bytes(data))
    assert read_fseq_header(tmp_path / "Big.fseq")["MaxChannel"] == 130


async def test_absolute_path_and_verbose():
    raw = json.loads(await read.fpp_fseq_info(path=str(SHOW / "Sequences" / "Small.fseq"), verbose=True))
    assert raw["variableHeaders"]["mf"].endswith("Small Song.mp3") and raw["Ranges"][1] == {"Start": 60, "Length": 60}


async def test_binary_media_header_is_unknown_media(tmp_path, monkeypatch):
    data = bytearray((SHOW / "Sequences" / "Small.fseq").read_bytes())
    at = data.index(b"/Users/demo/Music")
    data[at : at + 4] = b"\xff\xfe\xfd\xfc"
    (tmp_path / "Bin.fseq").write_bytes(bytes(data))
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    out = json.loads(await read.fpp_fseq_info(path="Bin.fseq"))
    assert out["media_file"] is None and "binary" in out["note"]


async def test_errors_are_one_sentence(tmp_path, monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    (tmp_path / "bad.fseq").write_bytes(b"not an fseq at all, just text" * 3)
    (tmp_path / "short.fseq").write_bytes(b"PSEQ")
    with pytest.raises(ToolError, match="not an .fseq"):
        await read.fpp_fseq_info(path="bad.fseq")
    with pytest.raises(ToolError, match="not an .fseq"):
        await read.fpp_fseq_info(path="short.fseq")
    with pytest.raises(ToolError, match="does not exist"):
        await read.fpp_fseq_info(path="missing.fseq")
    with pytest.raises(ToolError, match="outside the show folder"):
        await read.fpp_fseq_info(path="/etc/hosts")
    with pytest.raises(ToolError, match="Give name"):
        await read.fpp_fseq_info()
    with pytest.raises(ToolError, match="not both"):
        await read.fpp_fseq_info("a.fseq", path="b.fseq")


def test_unsupported_version(tmp_path):
    data = bytearray((SHOW / "Sequences" / "Small.fseq").read_bytes())
    data[7] = 9
    (tmp_path / "v9.fseq").write_bytes(bytes(data))
    with pytest.raises(FseqError, match="version 9.0"):
        read_fseq_header(tmp_path / "v9.fseq")
