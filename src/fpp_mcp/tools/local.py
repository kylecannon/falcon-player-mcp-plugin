"""Tools that need the xLights show folder on this computer. They run only in the stdio server.

FPP_SHOW_DIR names the folder; without it these tools say so. The tools here only read it.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.client import FppError
from fpp_mcp.compare import compare_folders, effective_pattern, local_files_multi
from fpp_mcp.connect import make_client
from fpp_mcp.tools.common import capped, capped_named, dump, fpp_errors, need_show_folder, read_clock
from fpp_mcp.tools.read import resolve_local
from fpp_mcp.tools.registry import tool

# ------------------------------------------------------------- compare

CLOCK_NOTE_S = 60  # beyond this much clock drift the newer/older verdicts are doubtful


@tool("local", title="Compare show folder with FPP")
async def fpp_compare(
    local_dir: str | list[str], dir: str, pattern: str | None = None, host: str | None = None, verbose: bool = False
) -> str:
    """Is FPP up to date? Compares a folder in the show folder (absolute, or relative
    to it) with one FPP media folder (Sequences, Music, ...). `local_dir` may be a
    list of folders, compared together against FPP's one flat folder; a name found
    in two of them is a conflict. A local file newer than FPP's copy is `differs`
    (newer on disk); one FPP has newer that differs only in size (upload converts
    sequences, so sizes differ) is up to date, listed in size_differs_fpp_newer;
    files not on FPP are missing_on_fpp, files only on FPP only_on_fpp. For
    Sequences with no `pattern` only *.fseq files are compared, and for Music only
    audio files. `pattern` is a case-insensitive wildcard such as *.fseq, or several
    separated by commas, applied to both sides. Rows in differs
    are [name, reason, local bytes, FPP bytes]. Every list has a `<list>_count`; a
    trimmed reply says in `omitted` how many rows each list lost. verbose=true
    returns FPP's raw file list."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", dir or ""):
        raise ToolError("The folder must be a plain FPP folder name such as Sequences or Music.")
    given = [local_dir] if isinstance(local_dir, str) else list(local_dir)
    if not given:
        raise ToolError("Give at least one local folder.")
    folders = []
    for item in given:
        folder = resolve_local(item, "local folder")
        if not folder.is_dir():
            raise ToolError(f"{item!r} is not a folder.")
        folders.append(folder)
    with fpp_errors():
        client = make_client(host)
        raw = await client.get_json(f"/api/files/{dir}")
        if verbose:
            return dump(raw)
        files = raw.get("files") if isinstance(raw, dict) else raw
        if not isinstance(files, list):
            status = raw.get("status") if isinstance(raw, dict) else None
            raise ToolError(f"FPP at {client.host} has no folder {dir!r} ({status or 'unexpected reply'}).")
        clock = await read_clock(client)
    pattern = effective_pattern(dir, pattern)
    try:
        local, conflicts = local_files_multi(folders, pattern)
    except OSError as err:
        raise ToolError(f"Could not read {local_dir!r}: {err.strerror or err}.") from None
    drift = clock.drift_seconds
    result = compare_folders(local, files, clock, pattern, conflicts)
    out: dict[str, Any] = {
        "local_dir": str(folders[0]) if isinstance(local_dir, str) else [str(f) for f in folders],
        "dir": dir,
        "pattern": pattern,
        "up_to_date": result.up_to_date,
        "differs": result.differs,
        "missing_on_fpp": result.missing_on_fpp,
        "conflicts": result.conflicts,
        "size_differs_fpp_newer": result.size_differs_fpp_newer,
        "only_on_fpp": result.only_on_fpp,
        "same": result.same,
        "drift_s": drift,
    }
    if drift is not None and abs(drift) > CLOCK_NOTE_S:
        out["note"] = (
            f"the player's clock is off by {abs(drift)} s, so newer or older verdicts "
            f"within {abs(drift)} s of each other cannot be trusted"
        )
    return capped_named(out, ["same", "size_differs_fpp_newer", "only_on_fpp", "conflicts", "missing_on_fpp", "differs"],
                        more="rows of the less important lists go first; narrow with pattern to see them")


# ------------------------------------------------------------- outputs

# FPP's universe `type` numbers (the Universe Outputs page, www/co-universes.php).
UNIVERSE_TYPES = {0: "E1.31 multicast", 1: "E1.31 unicast", 2: "Art-Net broadcast", 3: "Art-Net unicast",
                  4: "DDP raw", 5: "DDP one-based", 6: "KiNet v1", 7: "KiNet v2"}
# The /api/channel/output/{file} key for config/co-universes.json (www/config.php); a
# file name such as "co-universes" is not a key and FPP answers 200 "Invalid file".
OUTPUT_KEY = "universeOutputs"
# Types that repeat channelCount for each universeCount (UDPOutput.cpp, UniverseRangeFits).
REPEATING_TYPES = {0, 1, 2, 3, 6, 7, 9}


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_outputs(doc: Any) -> list[list[Any]]:
    """Rows [type, address, start channel (1-based), channels] for each enabled output."""
    rows: list[list[Any]] = []
    entries = doc.get("channelOutputs") if isinstance(doc, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not _int(entry.get("enabled", 1)):
            continue
        universes = entry.get("universes")
        if isinstance(universes, list):
            for u in universes:
                if isinstance(u, dict) and _int(u.get("active", 1)):
                    utype = _int(u.get("type"))
                    kind = UNIVERSE_TYPES.get(utype, f"type {u.get('type')}")
                    count = _int(u.get("channelCount"))
                    if utype in REPEATING_TYPES:
                        count *= max(1, _int(u.get("universeCount", 1)))
                    rows.append([kind, u.get("address") or "", _int(u.get("startChannel")), count])
        elif _int(entry.get("channelCount")):
            rows.append([str(entry.get("type", "output")), entry.get("address") or "", _int(entry.get("startChannel")) or 1,
                         _int(entry.get("channelCount"))])
    return rows


def xlights_channels(show: Path) -> tuple[int, list[list[Any]]]:
    """Total channels and [controller, ip, protocol, channels] rows from xlights_networks.xml."""
    try:
        root = ET.parse(show / "xlights_networks.xml").getroot()
    except OSError:
        raise ToolError(f"There is no xlights_networks.xml in the show folder {show}.") from None
    except ET.ParseError:
        raise ToolError(f"xlights_networks.xml in {show} is not valid XML.") from None
    rows: list[list[Any]] = []
    for ctl in root.iter("Controller"):
        if ctl.get("ActiveState") == "Inactive":
            continue
        count = sum(
            _int(n.get("MaxChannels")) for n in ctl.iter("network") if (n.get("Enabled") or "Yes").lower() != "no"
        )
        if count:
            rows.append([ctl.get("Name"), ctl.get("IP"), ctl.get("Protocol"), count])
    return sum(r[3] for r in rows), rows


@tool("local", title="FPP outputs vs xLights")
async def fpp_outputs(host: str | None = None, verbose: bool = False) -> str:
    """FPP's configured channel outputs (type, address, start channel, channel count)
    and whether their total matches the controllers in xlights_networks.xml in the
    show folder. A mismatch means FPP's output setup and xLights disagree.
    verbose=true returns FPP's raw output file."""
    show = need_show_folder()
    with fpp_errors():
        client = make_client(host)
        try:
            doc = await client.get_json(f"/api/channel/output/{OUTPUT_KEY}")
        except FppError as err:
            # Only a 404 for the output file itself means "no file"; the version check
            # can also report a 404, and that error must reach the user as it is.
            if f"has no /api/channel/output/{OUTPUT_KEY} (HTTP 404)" not in str(err):
                raise
            doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("channelOutputs"), list):
        raise ToolError(f"FPP at {client.host} has no universe output file (co-universes.json) with channel outputs.")
    if verbose:
        return dump(doc)
    outputs = parse_outputs(doc)
    fpp_total = sum(r[3] for r in outputs)
    xl_total, controllers = xlights_channels(show)
    out: dict[str, Any] = {
        "fpp_channels": fpp_total,
        "fpp_last_channel": max((r[2] + r[3] - 1 for r in outputs), default=0),
        "xlights_channels": xl_total,
        "matches": fpp_total == xl_total,
    }
    if fpp_total != xl_total:
        out["difference"] = fpp_total - xl_total
    out["output_cols"] = ["type", "address", "start", "channels"]
    out["outputs"] = outputs
    out["xlights_cols"] = ["controller", "ip", "protocol", "channels"]
    out["xlights_controllers"] = controllers
    return capped(
        out, [controllers, outputs],
        more="verbose=true returns FPP's output file; the xLights controllers are in xlights_networks.xml",
    )
