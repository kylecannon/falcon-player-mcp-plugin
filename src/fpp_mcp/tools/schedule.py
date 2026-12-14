"""Schedule writes: replace the whole schedule, add one entry, remove one.

FPP stores the schedule as one JSON array in schedule.json (www/api/controllers/
schedule.php): POST /api/schedule saves the array as sent, POST /api/schedule/reload
makes fppd read it again. The array's order is the priority: the first entry wins.
Every tool follows fpp_mcp.safety: dry_run sends nothing and shows the exact JSON; the
first change in this process saves a copy first; what FPP stores is read back, and
the reply carries the new fpp_schedule_preview.
"""

from __future__ import annotations

import json
import re
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.client import FppClient, FppError
from fpp_mcp.connect import make_client
from fpp_mcp.tools.common import capped, dump, fpp_errors
from fpp_mcp.tools.read import _day_text, fpp_schedule_preview
from fpp_mcp.tools.registry import tool

PREVIEW_DAYS = 7
DEFAULT_START_DATE = "2014-01-01"  # the FPP schedule page's own defaults
DEFAULT_END_DATE = "2099-12-31"

# Names this tool accepts for the schedule entry fields; the value is FPP's field.
ALIASES = {
    "days": "day", "start": "startTime", "end": "endTime", "start_time": "startTime", "end_time": "endTime",
    "start_date": "startDate", "end_date": "endDate", "stop": "stopType", "stop_type": "stopType",
    "start_offset": "startTimeOffset", "end_offset": "endTimeOffset",
}
FPP_FIELDS = {
    "enabled", "playlist", "sequence", "command", "args", "multisyncCommand", "multisyncHosts", "day",
    "startTime", "startTimeOffset", "endTime", "endTimeOffset", "repeat", "startDate", "startDateOffset",
    "endDate", "endDateOffset", "stopType",
}
# ScheduleEntry.h INX_*: the day field's named values and the weekday bits of INX_DAY_MASK.
DAY_VALUES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "everyday": 7, "every day": 7,
    "weekdays": 8, "weekends": 9, "mon/wed/fri": 10, "tue-thu": 11, "sun-thu": 12, "fri/sat": 13,
    "odd days": 14, "even days": 15,
}
DAY_BITS = {"sun": 0x4000, "mon": 0x2000, "tue": 0x1000, "wed": 0x800, "thu": 0x400, "fri": 0x200, "sat": 0x100}
DAY_MASK = 0x10000
STOP_VALUES = {"graceful": 0, "hard": 1, "now": 1, "graceful loop": 2, "graceful_loop": 2, "after loop": 2,
               "after_loop": 2}  # ScheduleEntry.cpp: stopType 0..2
SUN_TIMES = {"sunrise": "SunRise", "sunset": "SunSet", "dawn": "Dawn", "dusk": "Dusk"}  # ScheduleEntry.cpp
TIME = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


# ------------------------------------------------------------- entries


def _day(value: Any) -> int:
    if isinstance(value, bool):
        raise ToolError("days must be a name such as 'weekdays', a list of weekday names, or FPP's number.")
    if isinstance(value, int):
        if 0 <= value <= 15 or (value & DAY_MASK and not value & ~(DAY_MASK | 0x7F00)):
            return value
        raise ToolError(f"days {value} is not one of FPP's day numbers (0 to 15, or a weekday mask).")
    names = [value] if isinstance(value, str) else value
    if not isinstance(names, list) or not names:
        raise ToolError("days must be a name such as 'weekdays', a list of weekday names, or FPP's number.")
    keys = [str(n).strip().lower().replace("_", " ") for n in names]
    if len(keys) == 1 and keys[0] in DAY_VALUES:
        return DAY_VALUES[keys[0]]
    short = [k[:3] for k in keys]
    if all(s in DAY_BITS for s in short):
        return DAY_MASK | sum(DAY_BITS[s] for s in set(short))
    raise ToolError(
        f"days {value!r} is not understood; use one of {', '.join(sorted(DAY_VALUES))}, or a list of "
        "weekdays such as ['sat', 'sun']."
    )


def _time(value: Any, field: str) -> str:
    text = str(value).strip()
    if text.lower() in SUN_TIMES:
        return SUN_TIMES[text.lower()]
    m = TIME.fullmatch(text)
    if not m or int(m[1]) > 24 or int(m[2]) > 59 or int(m[3] or 0) > 59:
        raise ToolError(f"{field} {value!r} is not a time; give 24-hour HH:MM or HH:MM:SS, or SunRise, SunSet, Dawn or Dusk.")
    return f"{int(m[1]):02d}:{m[2]}:{m[3] or '00'}"


def _date(value: Any, field: str) -> str:
    text = str(value).strip()
    if not DATE.fullmatch(text):
        raise ToolError(f"{field} {value!r} is not a date; give YYYY-MM-DD.")
    return text


def _int_field(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise ToolError(f"{field} must be a whole number.")
    return int(value)


async def playable(client: FppClient) -> list[str]:
    """Playlists and sequences FPP can start (GET /api/playlists/playable)."""
    raw = await client.get_json("/api/playlists/playable")
    return [str(n) for n in raw] if isinstance(raw, list) else []


async def entry_from(client: FppClient, given: Any, names: list[str] | None = None) -> tuple[dict[str, Any], list[str]]:
    """One schedule entry in FPP's shape from what the agent gave, and the playable names.

    Plain names (days, start, end, start_date, end_date, stop) and FPP's own field
    names both work; anything else is refused, and a playlist FPP does not have is
    refused with the closest names, never guessed."""
    if not isinstance(given, dict):
        raise ToolError("Each schedule entry must be an object such as {playlist, start, end, days, start_date, end_date}.")
    raw: dict[str, Any] = {}
    for key, value in given.items():
        field = ALIASES.get(key, key)
        if field not in FPP_FIELDS:
            raise ToolError(
                f"The schedule entry has no field {key!r}; use playlist, start, end, days, start_date, end_date, "
                "repeat, stop, enabled (or FPP's own field names)."
            )
        if field in raw:
            raise ToolError(f"The schedule entry gives {field} twice (as {key!r} and by its other name).")
        raw[field] = value
    command = raw.get("command")
    target = raw.get("playlist")
    if not command and (not isinstance(target, str) or not target):
        raise ToolError("Each schedule entry needs a `playlist` (a playlist or sequence name) or a `command`.")
    if target and not command:
        names = names if names is not None else await playable(client)
        if target not in names:
            wanted = target if target.endswith(".fseq") or target in names else target
            close = safety.candidates(wanted, names)
            near = f" (on FPP: {', '.join(repr(n) for n in close)})" if close else " (nothing like it on FPP)"
            raise ToolError(f"The schedule entry's playlist {target!r} is not on FPP{near}; fpp_playlists lists them.")
    if "sequence" not in raw and target and target.endswith(".fseq"):
        raw["sequence"] = True
    entry: dict[str, Any] = {"enabled": 1}
    entry.update({k: v for k, v in raw.items() if k in ("playlist", "sequence", "command", "args",
                                                         "multisyncCommand", "multisyncHosts")})
    entry["enabled"] = int(bool(raw.get("enabled", 1)))
    entry["day"] = _day(raw.get("day", 7))
    entry["startTime"] = _time(raw["startTime"], "start") if "startTime" in raw else _need("start")
    entry["startTimeOffset"] = _int_field(raw.get("startTimeOffset", 0), "start_offset")
    entry["endTime"] = _time(raw["endTime"], "end") if "endTime" in raw else _need("end")
    entry["endTimeOffset"] = _int_field(raw.get("endTimeOffset", 0), "end_offset")
    repeat = raw.get("repeat", 0)
    entry["repeat"] = int(repeat) if isinstance(repeat, bool) else _int_field(repeat, "repeat")  # FPP also stores an interval here
    entry["startDate"] = _date(raw.get("startDate", DEFAULT_START_DATE), "start_date")
    entry["startDateOffset"] = _int_field(raw.get("startDateOffset", 0), "startDateOffset")
    entry["endDate"] = _date(raw.get("endDate", DEFAULT_END_DATE), "end_date")
    entry["endDateOffset"] = _int_field(raw.get("endDateOffset", 0), "endDateOffset")
    if entry["startDate"] > entry["endDate"]:
        raise ToolError(f"The schedule entry ends ({entry['endDate']}) before it starts ({entry['startDate']}).")
    stop = raw.get("stopType", 0)
    if isinstance(stop, str):
        if stop.strip().lower() not in STOP_VALUES:
            raise ToolError(f"stop {stop!r} is not understood; use graceful, hard or graceful loop.")
        stop = STOP_VALUES[stop.strip().lower()]
    if isinstance(stop, bool) or stop not in (0, 1, 2):
        raise ToolError("stop must be graceful, hard or graceful loop (FPP's 0, 1 or 2).")
    entry["stopType"] = stop
    return entry, names or []


def _need(field: str) -> Any:
    raise ToolError(f"The schedule entry needs `{field}`, a time such as 17:00.")


def describe(e: dict[str, Any]) -> str:
    what = e.get("playlist") or f"command {e.get('command', '?')}"
    return (f"{what} {e.get('startTime')}-{e.get('endTime')} {_day_text(e.get('day'))}, "
            f"{e.get('startDate')}..{e.get('endDate')}")


# ------------------------------------------------------------- the write path


async def _read(client: FppClient) -> list[dict[str, Any]]:
    raw = await client.get_json("/api/schedule")
    if not isinstance(raw, list):
        raise ToolError(f"FPP at {client.host} returned an unexpected schedule; check the player's version.")
    return raw


def _check(reply: Any, host: str, what: str) -> None:
    """FPP answers some failed actions with HTTP 200 and Status "Error"."""
    if isinstance(reply, dict) and str(reply.get("Status", reply.get("status", ""))).lower().startswith("error"):
        why = str(reply.get("Message") or reply.get("message") or reply.get("Status") or "no reason given")
        raise ToolError(f"FPP at {host} did not {what}: {why.rstrip('. ')}.")


async def write_schedule(host: str | None, build: Any, *, dry_run: bool) -> str:
    """Read the schedule, let `build(client, before)` make the new array and the
    changes in words, then write it, reload it and read it back."""
    with fpp_errors():
        client = make_client(host)
        before = await _read(client)
        body, changes = await build(client, before)
        if dry_run:
            return safety.dry_run_reply(
                "POST", "/api/schedule", body, changes,
                then="POST /api/schedule/reload, so fppd reads it; the reply then shows fpp_schedule_preview",
                backup="a copy is saved before the first real change in this run",
            )
        writer = make_client(host)  # a fresh time budget for the write and the read-back
        if await _read(writer) != before:
            raise ToolError(
                "Nothing was changed: the schedule on FPP changed since it was read (someone or something else "
                "saved it meanwhile). Read it again with fpp_schedule_get and repeat the change."
            )
        try:
            backup = safety.save_backup(writer.host, "schedule", "entries", before)
        except OSError as err:
            raise ToolError(
                f"Nothing was changed: the backup copy of the schedule could not be saved ({err}); check "
                f"{safety.backup_root()} can be written, or set FPP_SHOW_DIR or {safety.DATA_DIR_ENV}."
            ) from None
        _check(await writer.post_json("/api/schedule", body), writer.host, "save the schedule")
        try:
            _check(await writer.post_json("/api/schedule/reload"), writer.host, "reload the schedule")
        except FppError as err:
            raise ToolError(
                f"The schedule was saved (backup: {backup}) but fppd did not reload it ({err}); it reads the "
                "saved schedule at its next restart, or run fpp_restart_fppd."
            ) from None
        stored = await _read(make_client(host))
    out: dict[str, Any] = {"saved": len(stored), "changes": changes[:5], "backup": backup}
    if stored != body:
        out["note"] = "FPP stored something other than what was sent; fpp_schedule_get shows what it stored"
    try:
        preview = json.loads(await fpp_schedule_preview(PREVIEW_DAYS, host=host))
    except (ToolError, ValueError) as err:
        out["preview"] = f"could not be read back ({err})"
        return dump(out)
    plan = preview.get("plan") if isinstance(preview, dict) else None
    out["preview"] = preview
    return capped(out, [plan] if isinstance(plan, list) else [],
                  more="fpp_schedule_preview(days) shows the whole plan; fpp_schedule_get the stored entries")


_WRITE = {"read_only": False, "destructive": True}
_SHOW_FIRST = (
    " The agent must show the dry_run result to the user and wait for a yes before writing: the schedule "
    "decides what plays at the house on its own (the server does not enforce this, so do not skip "
    "it). dry_run=true sends nothing and returns the exact JSON that would be sent (not cut to 2 KB). The "
    "first change in this run saves a copy under the show folder's FPP backups/<date>/, then the schedule is "
    "saved with POST /api/schedule and reloaded with POST /api/schedule/reload. The reply is what FPP "
    "stored plus the new fpp_schedule_preview. Entries are in priority order: the first wins."
)


def _doc(fn: Any) -> Any:
    fn.__doc__ = (fn.__doc__ or "") + _SHOW_FIRST
    return fn


@tool("player", title="FPP schedule replace", **_WRITE)
@_doc
async def fpp_schedule_set(entries: list[dict[str, Any]], dry_run: bool = False, host: str | None = None) -> str:
    """Replace the whole schedule with `entries`, highest priority first. Each entry is
    {playlist, start, end, days?, start_date?, end_date?, repeat?, stop?, enabled?}: times are
    24-hour HH:MM (or SunRise, SunSet, Dawn, Dusk); days is 'everyday' (default), 'weekdays',
    'weekends', 'mon'..'sun', or a list such as ['sat','sun']; dates are YYYY-MM-DD (default 2014-01-01
    to 2099-12-31); repeat true plays the playlist again until the end time; stop is graceful
    (default), hard or graceful loop. FPP's own field names also work. A playlist FPP does not have
    is refused with the closest names. An empty list clears the schedule."""
    if not isinstance(entries, list):
        raise ToolError("Give `entries`, a list of schedule entries (an empty list clears the schedule).")

    async def build(client: FppClient, before: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        names: list[str] | None = None
        body = []
        for given in entries:
            if given in before:  # what FPP already holds goes back exactly as it is
                body.append(given)
                continue
            entry, names = await entry_from(client, given, names)
            body.append(entry)
        changes = [f"replaced {len(before)} entries with {len(body)}"] + [
            f"#{i}: {describe(e)}" for i, e in enumerate(body, 1)]
        return body, changes

    return await write_schedule(host, build, dry_run=dry_run)


@tool("player", title="FPP schedule entry add", **_WRITE)
@_doc
async def fpp_schedule_entry_add(
    entry: dict[str, Any], position: int = 1, dry_run: bool = False, host: str | None = None
) -> str:
    """Add one entry to the schedule at `position` (1 = highest priority, the default; it
    wins over entries below it). The entry is {playlist, start, end, days?, start_date?,
    end_date?, repeat?, stop?, enabled?}: times are 24-hour HH:MM; dates are YYYY-MM-DD, and an
    entry with dates plays only on those dates; days is 'everyday' (default), 'weekdays',
    'weekends', 'mon'..'sun', or a list such as ['sat','sun']; repeat true plays the playlist again
    until the end time; stop is graceful (default), hard or graceful loop. A playlist FPP does not
    have is refused with the closest names. The other entries are sent back unchanged."""

    async def build(client: FppClient, before: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        top = len(before) + 1
        if isinstance(position, bool) or not isinstance(position, int) or not 1 <= position <= top:
            raise ToolError(
                f"Position {position!r} is not in the schedule, which has {len(before)} entries; "
                f"1 is the highest priority and {top} the lowest."
            )
        new, _ = await entry_from(client, entry)
        body = before[: position - 1] + [new] + before[position - 1:]
        return body, [f"added at priority {position}: {describe(new)}"]

    return await write_schedule(host, build, dry_run=dry_run)


@tool("player", title="FPP schedule entry remove", **_WRITE)
@_doc
async def fpp_schedule_entry_remove(
    position: int, playlist: str | None = None, dry_run: bool = False, host: str | None = None
) -> str:
    """Remove the entry at `position`, numbered from 1 as fpp_schedule_get shows (priority
    order). Give `playlist` too and the entry is removed only if it is for that playlist, so
    a schedule that changed since it was read cannot lose the wrong row. The other entries are
    sent back unchanged."""

    async def build(client: FppClient, before: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        if isinstance(position, bool) or not isinstance(position, int) or not 1 <= position <= len(before):
            raise ToolError(
                f"Position {position!r} is not in the schedule, which has {len(before)} entries; "
                "entries are numbered from 1 as fpp_schedule_get shows them."
            )
        gone = before[position - 1]
        if playlist is not None and gone.get("playlist") != playlist:
            raise ToolError(
                f"Nothing was changed: entry {position} is for {gone.get('playlist') or gone.get('command')!r}, "
                f"not {playlist!r}; read the schedule again with fpp_schedule_get."
            )
        return before[: position - 1] + before[position:], [f"removed #{position}: {describe(gone)}"]

    return await write_schedule(host, build, dry_run=dry_run)
