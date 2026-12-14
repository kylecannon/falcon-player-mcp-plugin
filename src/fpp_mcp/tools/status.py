"""fpp_status: what is playing and what is next, on one compact screen."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.client import FppError
from fpp_mcp.connect import make_client
from fpp_mcp.tools.registry import tool


def _fmt_time(seconds: Any) -> str | None:
    try:
        s = int(float(seconds))
    except (TypeError, ValueError):
        return None
    return f"{s // 60}:{s % 60:02d}"


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


NO_NEXT = ("No playlist scheduled.", "Scheduler is disabled.")


def _uptime(seconds: Any) -> str | None:
    try:
        s = int(float(seconds))
    except (TypeError, ValueError):
        return None
    days, rest = divmod(s, 86400)
    return f"{days}d{rest // 3600}h" if days else f"{rest // 3600}h{rest % 3600 // 60}m"


def compact_status(raw: dict[str, Any], info: dict[str, Any] | None = None) -> dict[str, Any]:
    """One short summary of fppd's /api/fppd/status; `info` is /api/system/info."""
    info = info or {}
    state = _text(raw.get("status_name")) or "unknown"
    out: dict[str, Any] = {
        "version": raw.get("version") or info.get("Version"),
        "mode": raw.get("mode_name"),
        "state": state,
    }
    cur = raw.get("current_playlist") or {}
    item: dict[str, Any] = {
        "playlist": _text(cur.get("playlist")) or None,
        "item": f"{cur.get('index')}/{cur.get('count')}" if str(cur.get("index")) not in ("", "0", "None") else None,
        "sequence": _text(raw.get("current_sequence")) or None,
        "song": _text(raw.get("current_song")) or None,
        "elapsed": _fmt_time(raw.get("seconds_played")),
        "remaining": _fmt_time(raw.get("seconds_remaining")),
    }
    # Idle has nothing to show; every other state (playing, paused, stopping,
    # testing, media) shows whatever the player reports.
    if state != "idle" and (item["playlist"] or item["sequence"] or item["song"]):
        out["playing"] = {k: v for k, v in item.items() if v is not None}
    sched = raw.get("scheduler") or {}
    sched_next = sched.get("nextPlaylist") or {}
    nxt = raw.get("next_playlist") or {}
    name = _text(sched_next.get("playlistName")) or _text(nxt.get("playlist"))
    when = _text(sched_next.get("scheduledStartTimeStr")) or _text(nxt.get("start_time"))
    if name == "Scheduler is disabled." or sched.get("enabled") == 0:
        out["next"] = "scheduler disabled"
    elif name and name not in NO_NEXT:
        out["next"] = f"{name} at {when}" if when else name
    else:
        out["next"] = "nothing scheduled"
    out["volume"] = raw.get("volume")
    tm = raw.get("testMode")
    out["test_mode"] = state == "testing" or (isinstance(tm, dict) and str(tm.get("enabled")) in ("1", "true"))
    ranges = info.get("channelRanges")
    if ranges:
        out["channels"] = ranges
    up = _uptime(raw.get("uptimeTotalSeconds"))
    if up:
        out["fppd_uptime"] = up
    out["warnings"] = [str(w) for w in (raw.get("warnings") or [])][:5]
    return {k: v for k, v in out.items() if v is not None}


@tool("player", title="FPP status")
async def fpp_status(host: str | None = None, verbose: bool = False) -> str:
    """What the player is doing now: version, mode, playing or idle, playlist and
    item with elapsed and remaining time, next scheduled playlist, volume, test
    mode, channel range, fppd uptime and warnings. verbose=true returns FPP's raw reply."""
    try:
        client = make_client(host)
        raw = await client.get_json("/api/fppd/status")
        if verbose:
            return json.dumps(raw)
        if not isinstance(raw, dict):
            raise FppError(
                f"FPP at {client.host} returned an unexpected status reply; check the player's version."
            )
        try:
            info = await client.get_json("/api/system/info")
        except FppError:
            info = None  # channel range is optional; the status itself is what matters
    except FppError as err:
        raise ToolError(str(err)) from None
    return json.dumps(compact_status(raw, info if isinstance(info, dict) else None), separators=(",", ":"))
