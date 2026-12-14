"""Compare a folder on this computer with a media folder on the player.

Shared by fpp_compare and the upload tool, so both agree on what "up to date"
means. A file is up to date unless the copy on disk is newer than the player's.
FPP prints modification times to the minute, so both sides are cut to the
minute before they are compared. A size difference alone does not count: the
upload converts sequences to the player's channels, so the sizes differ even
when the copy on the player is current.
"""

from __future__ import annotations

import fnmatch
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from fpp_mcp.tools.common import PlayerClock


@dataclass
class Comparison:
    same: list[str] = field(default_factory=list)
    differs: list[list[Any]] = field(default_factory=list)  # [name, reason, local_bytes, fpp_bytes]
    size_differs_fpp_newer: list[list[Any]] = field(default_factory=list)  # [name, local_bytes, fpp_bytes]
    missing_on_fpp: list[str] = field(default_factory=list)
    only_on_fpp: list[str] = field(default_factory=list)
    conflicts: list[list[Any]] = field(default_factory=list)  # [name, [folders holding it]]

    @property
    def up_to_date(self) -> bool:
        return not self.differs and not self.missing_on_fpp and not self.conflicts


# Audio types FPP plays from its Music folder.
MUSIC_PATTERN = "*.mp3,*.m4a,*.aac,*.ogg,*.wav,*.flac,*.wma"


def effective_pattern(fpp_dir: str, pattern: str | None) -> str | None:
    """The player's folders hold only what it plays: .fseq in Sequences, audio in Music.
    Project files beside them in a show folder (.xsq, .xml, backups) are not meant for it."""
    if pattern is None and fpp_dir.casefold() == "sequences":
        return "*.fseq"
    if pattern is None and fpp_dir.casefold() == "music":
        return MUSIC_PATTERN
    return pattern


def matches(name: str, pattern: str | None) -> bool:
    """True when `pattern` is empty or one of its comma-separated globs matches, ignoring case."""
    if not pattern:
        return True
    return any(fnmatch.fnmatch(name.casefold(), p.strip().casefold()) for p in pattern.split(",") if p.strip())


def local_files(folder: Path, pattern: str | None = None) -> dict[str, tuple[int, float]]:
    """name -> (bytes, modified as epoch seconds) for the plain files directly in `folder`."""
    out: dict[str, tuple[int, float]] = {}
    for entry in folder.iterdir():
        if entry.name.startswith(".") or not entry.is_file():
            continue
        if not matches(entry.name, pattern):
            continue
        st = entry.stat()
        out[entry.name] = (st.st_size, st.st_mtime)
    return dict(sorted(out.items(), key=lambda kv: kv[0].casefold()))


def local_files_multi(
    folders: list[Path], pattern: str | None = None
) -> tuple[dict[str, tuple[int, float]], dict[str, list[str]]]:
    """Files from several local folders as one flat set, as FPP keeps them.

    Returns the files and the names found in more than one folder (name -> folders).
    A conflicting name is left out of the files.
    """
    found: dict[str, list[tuple[str, Path, tuple[int, float]]]] = {}  # NFC name -> (spelling, folder, info)
    unique = list(dict.fromkeys(Path(f).resolve() for f in folders))  # one folder named twice is one folder
    for folder in unique:
        for name, info in local_files(folder, pattern).items():
            found.setdefault(_nfc(name), []).append((name, folder, info))
    files: dict[str, tuple[int, float]] = {}
    conflicts: dict[str, list[str]] = {}
    for key, hits in found.items():
        if len(hits) == 1:
            files[hits[0][0]] = hits[0][2]
        else:
            conflicts[hits[0][0]] = [str(h[1]) for h in hits]
    return dict(sorted(files.items(), key=lambda kv: kv[0].casefold())), conflicts


def fpp_time(text: Any, clock: PlayerClock) -> datetime | None:
    """FPP's mtime, PHP date('m/d/y  h:i A') in the player's zone."""
    try:
        return clock.local(datetime.strptime(str(text), "%m/%d/%y  %I:%M %p"))
    except ValueError:
        return None


def _nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def compare_folders(
    local: dict[str, tuple[int, float]],
    remote_files: list[Any],
    clock: PlayerClock,
    pattern: str | None = None,
    conflicts: dict[str, list[str]] | None = None,
) -> Comparison:
    # macOS may store a name decomposed (NFD) where FPP keeps it composed (NFC):
    # match on the NFC form, and show each side's own spelling.
    remote: dict[str, list[tuple[str, Any, datetime | None]]] = {}  # NFC name -> every spelling the player holds
    for f in remote_files:
        if not isinstance(f, dict) or not isinstance(f.get("name"), str) or f.get("isDirectory"):
            continue
        if not matches(f["name"], pattern):
            continue
        remote.setdefault(_nfc(f["name"]), []).append((f["name"], f.get("sizeBytes"), fpp_time(f.get("mtime"), clock)))
    used: set[tuple[str, str]] = set()  # (NFC key, spelling) matched by a local file
    result = Comparison()
    for name, (size, mtime) in local.items():
        entries = remote.get(_nfc(name))
        if not entries:
            result.missing_on_fpp.append(name)
            continue
        entry = next((e for e in entries if e[0] == name), entries[0])  # the exact spelling when the player has it
        used.add((_nfc(name), entry[0]))
        _, fpp_size, fpp_mtime = entry
        local_minute = datetime.fromtimestamp(mtime, clock.local(datetime(2000, 1, 1)).tzinfo).replace(second=0, microsecond=0)
        if fpp_mtime is not None and local_minute > fpp_mtime:
            result.differs.append([name, "newer on disk", size, fpp_size])
        elif fpp_size == size:
            result.same.append(name)
        elif fpp_mtime is None:
            result.differs.append([name, "size", size, fpp_size])  # no time to judge by
        else:
            result.size_differs_fpp_newer.append([name, size, fpp_size])
    conflicts = conflicts or {}
    result.conflicts = [[n, folders] for n, folders in sorted(conflicts.items(), key=lambda kv: kv[0].casefold())]
    held = {_nfc(n) for n in conflicts}
    result.only_on_fpp = sorted(
        (e[0] for key, entries in remote.items() if key not in held for e in entries if (key, e[0]) not in used),
        key=str.casefold,
    )
    return result
