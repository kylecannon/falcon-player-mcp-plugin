"""Building FPP playlists: items, sections and the version 4 JSON FPP stores.

The shapes are the ones recorded from a real player (FPP 10.4).
Nothing here talks to FPP; the playlist tools resolve each sequence's media and
length first and hand the results in.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

SECTIONS = {  # what a caller may write -> FPP's key
    "main": "mainPlaylist", "mainplaylist": "mainPlaylist",
    "lead-in": "leadIn", "lead_in": "leadIn", "leadin": "leadIn",
    "lead-out": "leadOut", "lead_out": "leadOut", "leadout": "leadOut",
}
SECTION_KEYS = ("leadIn", "mainPlaylist", "leadOut")
LABELS = {"leadIn": "lead-in", "mainPlaylist": "main", "leadOut": "lead-out"}


def section_key(section: str) -> str:
    key = SECTIONS.get((section or "").strip().lower())
    if key is None:
        raise ToolError(f"Unknown section {section!r}; use main, lead_in or lead_out.")
    return key


@dataclass
class Spec:
    """One item a caller asked for, before it is resolved against the player."""

    kind: str  # sequence, pause, script, command
    name: str = ""  # sequence, script or command name
    media: str | None = None  # a media file the caller chose for a sequence
    seconds: float = 0.0
    args: Any = None


def sequence_file(name: str) -> str:
    """A plain sequence name with .fseq added when it has no extension."""
    name = name.strip()
    return name if name.lower().endswith(".fseq") else f"{name}.fseq"


def parse_item(item: Any) -> Spec:
    """A sequence name, {pause: seconds}, {script: name, args?},
    {command: name, args?} or {sequence: name, media: file}."""
    if isinstance(item, str) and item.strip():
        return Spec("sequence", sequence_file(item))
    if isinstance(item, dict):
        if "pause" in item:
            try:
                seconds = float(item["pause"])
            except (TypeError, ValueError):
                seconds = -1
            if seconds <= 0:
                raise ToolError(f"A pause needs a number of seconds above 0, not {item['pause']!r}.")
            return Spec("pause", seconds=seconds)
        if isinstance(item.get("script"), str) and item["script"].strip():
            return Spec("script", item["script"].strip(), args=item.get("args", ""))
        if isinstance(item.get("command"), str) and item["command"].strip():
            args = item.get("args", [])
            return Spec("command", item["command"].strip(), args=args if isinstance(args, list) else [args])
        if isinstance(item.get("sequence"), str) and item["sequence"].strip():
            media = item.get("media")
            return Spec("sequence", sequence_file(item["sequence"]), media=media if isinstance(media, str) and media else None)
    raise ToolError(
        f"Cannot use {item!r} as a playlist item; give a sequence name, {{pause: seconds}}, "
        "{script: name}, {command: name, args} or {sequence: name, media: file}."
    )


def sequence_entry(sequence: str, media: str | None, seconds: float) -> dict[str, Any]:
    """A sequence item: type both when it has media, else sequence only."""
    if media:
        return {
            "type": "both", "enabled": 1, "playOnce": 0, "sequenceName": sequence, "mediaName": media,
            "videoOut": "--Default--", "streamSlot": 1, "extraMediaName": "", "extraMediaOut": "--Default--",
            "extraMediaSlot": 2, "displayMode": "argsOnly", "timecode": "Default", "duration": seconds,
        }
    return {"type": "sequence", "enabled": 1, "playOnce": 0, "sequenceName": sequence, "timecode": "Default",
            "duration": seconds}


def plain_entry(spec: Spec) -> dict[str, Any]:
    """A pause, script or command item."""
    if spec.kind == "pause":
        return {"type": "pause", "enabled": 1, "playOnce": 0, "duration": spec.seconds}
    if spec.kind == "script":
        return {"type": "script", "enabled": 1, "playOnce": 0, "scriptName": spec.name,
                "scriptArgs": "" if spec.args is None else str(spec.args), "blocking": 0}
    if spec.kind == "command":
        return {"type": "command", "enabled": 1, "playOnce": 0, "command": spec.name,
                "args": [str(a) for a in spec.args or []]}
    raise ValueError(spec.kind)


def with_totals(playlist: dict[str, Any]) -> dict[str, Any]:
    """The playlist with `empty` and `playlistInfo` worked out from its items."""
    info: dict[str, Any] = {}
    for key in SECTION_KEYS:
        items = [e for e in playlist.get(key) or [] if isinstance(e, dict)]
        info[f"{key}_items"] = len(items)
        info[f"{key}_duration"] = round(sum(_seconds(e.get("duration")) for e in items), 3)
    info["total_items"] = sum(info[f"{k}_items"] for k in SECTION_KEYS)
    info["total_duration"] = round(sum(info[f"{k}_duration"] for k in SECTION_KEYS), 3)
    playlist["empty"] = info["total_items"] == 0
    playlist["playlistInfo"] = info
    return playlist


def _seconds(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def new_playlist(name: str, sections: dict[str, list[dict[str, Any]]], *, repeat: bool = False,
                 random: bool = False, desc: str = "") -> dict[str, Any]:
    """A whole version 4 playlist in the format FPP stores."""
    return with_totals({
        "name": name, "version": 4, "repeat": int(bool(repeat)), "loopCount": 0, "desc": desc or "",
        "random": int(bool(random)), "globalPauseBetweenSequencesMS": 0, "empty": False,
        "leadIn": sections.get("leadIn", []), "mainPlaylist": sections.get("mainPlaylist", []),
        "leadOut": sections.get("leadOut", []),
    })


def editable(playlist: dict[str, Any]) -> dict[str, Any]:
    """A copy to change, with every section a list."""
    out = copy.deepcopy(playlist)
    for key in SECTION_KEYS:
        if not isinstance(out.get(key), list):
            out[key] = []
    return out


def describe(entry: dict[str, Any]) -> str:
    """One item in a few words, for the list of changes."""
    kind = entry.get("type")
    if kind == "pause":
        return f"pause {entry.get('duration')} s"
    if kind == "script":
        return f"script {entry.get('scriptName')}"
    if kind == "command":
        return f"command {entry.get('command')}"
    seq = entry.get("sequenceName") or entry.get("mediaName") or f"({kind})"
    return f"{seq} ({entry['mediaName']})" if entry.get("mediaName") and entry.get("sequenceName") else str(seq)
