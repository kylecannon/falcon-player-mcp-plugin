"""Read an .fseq file's header from disk, without touching the channel data.

Returns the dict FPP's GET /api/sequence/{name}/meta does (fsequtils -j,
src/fseq/FSEQUtils.cpp), by the same rules as FPP's reader (src/fseq/FSEQFile.cpp),
so the tool answers alike for a file on disk and a file on the player.

Layout, as FSEQFile.cpp reads it:
  Magic "PSEQ" or "FSEQ" (v1/v2), or "ESEQ" (an effect file: 20-byte header,
  channel count at 8, one range start at 12 and length at 16, 50 ms steps).
  Common: 4 u16 channel data offset (where the header ends), 6 minor, 7 major,
  10 u32 channels per frame, 14 u32 frames, 18 step ms (0 means 50).
  v2: 20 low nibble compression, 20 high nibble and 21 the compression block count
  (12 bits), 22 sparse range count, 24 u64 id; from 32 the 8-byte block entries,
  then 6-byte sparse ranges (u24 start, u24 length), then variable headers.
  v1: variable headers start at 28 (bytes 8-9 are 28 in files FPP writes).
  A variable header is u16 length (counting these 4 bytes), 2 code bytes, data;
  they run to the channel data offset. "ED" headers point at data elsewhere in
  the file and are left out.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

COMPRESSION = {0: "none", 1: "zstd", 2: "zlib"}
DEFAULT_STEP_MS = 50  # FSEQ_DEFAULT_STEP_TIME
RANGE_SIZE = 6
BLOCK_SIZE = 8


class FseqError(Exception):
    """The file is not a readable .fseq; the message is one sentence."""


def _text(raw: bytes) -> str:
    """The way fsequtils prints a header value: text up to the first NUL when every
    byte is printable ASCII, otherwise a binary-data marker."""
    raw = raw.split(b"\0", 1)[0]
    if all(32 <= b <= 127 for b in raw):
        return raw.decode("ascii")
    return f"<binary data of length {len(raw)}>"


def read_fseq_header(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            peek = f.read(8)
            if len(peek) < 8 or peek[1:4] != b"SEQ" or peek[0:1] not in (b"P", b"F", b"E"):
                raise FseqError(f"{path.name} is not an .fseq file (no PSEQ header).")
            eseq = peek[0:1] == b"E"
            offset = 20 if eseq else struct.unpack_from("<H", peek, 4)[0]
            major = 2 if eseq else peek[7]
            minimum = 20 if eseq else 32 if major == 2 else 19
            if offset < minimum:
                raise FseqError(f"{path.name} has a truncated .fseq header.")
            f.seek(0)
            head = f.read(offset)
            size = path.stat().st_size
    except OSError as err:
        raise FseqError(f"Could not read {path.name}: {err.strerror or err}.") from None
    if len(head) != offset:
        raise FseqError(f"{path.name} has a truncated .fseq header.")
    minor = 0 if eseq else head[6]
    try:
        if eseq or major == 2:
            return _v2(head, path.name, minor, size, eseq)
        if major == 1:
            return _v1(head, path.name, minor, size)
    except struct.error:
        raise FseqError(f"{path.name} has a truncated .fseq header.") from None
    raise FseqError(f"{path.name} is .fseq version {major}.{minor}, which is not supported (1 and 2 are).")


def _variable_headers(head: bytes, pos: int) -> list[tuple[bytes, bytes]]:
    """FSEQFile::parseVariableHeaders: (code, data) for each header inside the file's header."""
    out: list[tuple[bytes, bytes]] = []
    while pos + 4 < len(head):
        (length,) = struct.unpack_from("<H", head, pos)
        code = head[pos + 2 : pos + 4]
        pos += 4
        if length <= 4:
            continue
        if code == b"ED":  # data lives elsewhere in the file
            if pos + 14 > len(head):
                break
            pos += 14
            continue
        if pos + length - 4 > len(head):
            break
        data = head[pos : pos + length - 4]
        pos += length - 4
        out.append((code, data))
    return out


def _printed(headers: list[tuple[bytes, bytes]]) -> dict[str, str]:
    """What fsequtils prints: printable two-letter codes with non-empty data."""
    return {
        code.decode("ascii"): _text(data)
        for code, data in headers
        if data and 32 < code[0] <= 127 and 32 < code[1] <= 127
    }


def _frames_present(frames: int, size: int, offset: int, channels: int) -> int:
    """FramesPresent: an uncompressed file cut short holds fewer frames than it says."""
    if channels == 0:
        return frames
    present = (size - offset) // channels if size > offset else 0
    return frames if present >= frames else present


def _v2(head: bytes, name: str, minor: int, size: int, eseq: bool) -> dict[str, Any]:
    offset = len(head)
    if eseq:
        (channels,) = struct.unpack_from("<I", head, 8)
        start, length = struct.unpack_from("<II", head, 12)
        ranges = [(start - 1 if start else start, length)]
        meta_frames = (size - 20) // channels if channels and size >= 20 else 0
        return _meta(name, "2.0", 0, 50, meta_frames, channels, ranges, {}, 0)
    channels, frames = struct.unpack_from("<II", head, 10)
    step = head[18] or DEFAULT_STEP_MS
    comp = head[20] & 0x0F
    blocks = ((head[20] & 0xF0) << 4) | head[21]
    nranges = head[22]
    (uid,) = struct.unpack_from("<Q", head, 24)
    pos = 32 + min(blocks, (offset - 32) // BLOCK_SIZE) * BLOCK_SIZE
    # A table of more than 255 ranges written with only the low byte of the count:
    # the header size at 8-9 gives the real count when it adds up to the channels.
    (table_end,) = struct.unpack_from("<H", head, 8)
    if table_end > pos + nranges * RANGE_SIZE and table_end <= offset and (table_end - pos) % RANGE_SIZE == 0:
        full = (table_end - pos) // RANGE_SIZE
        total = sum(int.from_bytes(head[pos + i * RANGE_SIZE + 3 : pos + i * RANGE_SIZE + 6], "little") for i in range(full))
        if full & 0xFF == nranges and total == channels:
            nranges = full
    nranges = min(nranges, (offset - pos) // RANGE_SIZE)
    ranges = [
        (int.from_bytes(head[pos + i * RANGE_SIZE : pos + i * RANGE_SIZE + 3], "little"),
         int.from_bytes(head[pos + i * RANGE_SIZE + 3 : pos + i * RANGE_SIZE + 6], "little"))
        for i in range(nranges)
    ]
    pos += nranges * RANGE_SIZE
    raw_headers = _variable_headers(head, pos)
    # 2.3+: an "SR" header holds the whole range table when it is longer than the 255
    # the header can count; FPP takes it only when it extends the header's table and
    # adds up to the channel count, and never prints it.
    for code, data in raw_headers:
        if code == b"SR":
            extra = [
                (int.from_bytes(data[i : i + 3], "little"), int.from_bytes(data[i + 3 : i + 6], "little"))
                for i in range(0, len(data) - len(data) % RANGE_SIZE, RANGE_SIZE)
            ]
            if (len(data) % RANGE_SIZE == 0 and len(extra) > 255 and len(ranges) == 255 and extra[:255] == ranges
                    and sum(n for _, n in extra) == channels):
                ranges = extra
    headers = _printed([h for h in raw_headers if h[0] != b"SR"])
    if comp == 0:
        frames = _frames_present(frames, size, offset, channels)
    return _meta(name, f"2.{minor}", uid, step, frames, channels, ranges, headers, comp)


def _meta(name, version, uid, step, frames, channels, ranges, headers, comp) -> dict[str, Any]:
    maxc = max([channels] + [s + n for s, n in ranges])
    meta: dict[str, Any] = {
        "Name": name,
        "Version": version,
        "ID": str(uid),
        "StepTime": step,
        "NumFrames": frames,
        "MaxChannel": min(maxc, 0xFFFFFFFF),
        "ChannelCount": channels,
        "variableHeaders": headers,
    }
    if ranges:
        meta["Ranges"] = [{"Start": s, "Length": n} for s, n in ranges]
    meta["CompressionType"] = comp
    meta["CompressionTypeString"] = COMPRESSION.get(comp, f"unknown ({comp})")
    return meta


def _v1(head: bytes, name: str, minor: int, size: int) -> dict[str, Any]:
    offset = len(head)
    channels, frames = struct.unpack_from("<II", head, 10)
    step = head[18] or DEFAULT_STEP_MS
    return {
        "Name": name,
        "Version": f"1.{minor}",
        "StepTime": step,
        "NumFrames": _frames_present(frames, size, offset, channels),
        "MaxChannel": channels,
        "ChannelCount": channels,
        # FPP reads variable headers from 28 to the data offset, whatever bytes 8-9 say.
        "variableHeaders": _printed(_variable_headers(head, 28)),
        "CompressionType": 0,
        "CompressionTypeString": "none",
    }
