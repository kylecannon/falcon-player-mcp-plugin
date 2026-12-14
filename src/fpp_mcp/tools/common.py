"""Helpers the read tools share: error wrapping, the 2 KB cap and the player's clock."""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.client import FppClient, FppError
from fpp_mcp.config import show_folder

LIMIT = 2000  # bytes a compact reply may use unless the caller asks for verbose


@contextlib.contextmanager
def fpp_errors() -> Iterator[None]:
    """Show an FppError to the agent as the tool's error, one sentence."""
    try:
        yield
    except FppError as err:
        raise ToolError(str(err)) from None


def need_show_folder() -> Path:
    """The show folder, for a tool that cannot work without one."""
    show = show_folder()
    if show is None:
        raise ToolError(
            "No show folder is set. Set FPP_SHOW_DIR to the xLights show folder in this server's "
            "configuration and start it again."
        )
    return show


def dump(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


MORE_VERBOSE = "verbose=true returns FPP's full reply"


def capped(data: dict[str, Any], lists: list[list[Any]], *, from_start: bool = False, more: str = MORE_VERBOSE) -> str:
    """JSON of `data` under LIMIT bytes.

    `data` holds the lists in `lists`; items are dropped from the end of the
    last non-empty list (from the start with from_start, for logs where the
    newest line matters) until it fits, `omitted` says how many went, and
    `more` tells the caller how to get the rest.
    """
    omitted = 0
    text = dump(data)
    while len(text.encode()) > LIMIT:
        target = next((x for x in reversed(lists) if x), None)
        if target is None:
            break
        target.pop(0 if from_start else -1)
        omitted += 1
        data["omitted"] = omitted
        data["more"] = more
        text = dump(data)
    return text


def capped_named(data: dict[str, Any], trim_order: list[str], *, more: str = MORE_VERBOSE) -> str:
    """JSON of `data` under LIMIT bytes, saying what each list lost.

    Every list named in `trim_order` gets a `<name>_count` of its full length
    first. Rows then go from the end of the first non-empty list in the order
    given (put the lists that matter last), `omitted` maps each list name to
    the number of rows it lost, and `more` tells the caller how to get the rest.
    """
    for key in trim_order:
        data[f"{key}_count"] = len(data[key])
    lost: dict[str, int] = {}
    text = dump(data)
    while len(text.encode()) > LIMIT:
        key = next((k for k in trim_order if data[k]), None)
        if key is None:
            break
        data[key].pop()
        lost[key] = lost.get(key, 0) + 1
        data["omitted"] = lost
        data["more"] = more
        text = dump(data)
    return text


def path_name(name: str, what: str) -> str:
    """A playlist or sequence name made safe for one URL path segment."""
    if not name or name in (".", "..") or "/" in name or "\\" in name or any(ord(c) < 32 for c in name):
        raise ToolError(f"The {what} name {name!r} is not a plain name; give it without folders.")
    return quote(name, safe="")


def seconds_text(value: Any) -> str | None:
    """m:ss, or h:mm:ss from an hour up."""
    try:
        s = round(float(value))
    except (TypeError, ValueError):
        return None
    h, rest = divmod(s, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def local_now() -> datetime:
    """This computer's clock. Tests replace this to fix the time."""
    return datetime.now(timezone.utc).astimezone()


@dataclass
class PlayerClock:
    local_now: datetime
    tz: tzinfo | None = None  # the player's zone, when it could be read
    player_now: datetime | None = None

    @property
    def drift_seconds(self) -> int | None:
        """Player clock minus this computer's, in whole seconds."""
        if self.player_now is None:
            return None
        return round((self.player_now - self.local_now).total_seconds())

    def local(self, naive: datetime) -> datetime:
        """A time shown in the player's local clock, with the player's offset."""
        return naive.replace(tzinfo=self.tz or self.local_now.tzinfo)


def parse_date_output(parts: list[str]) -> datetime | None:
    """A naive datetime from the words of `date` output, in either form; None if it is neither."""
    try:
        if len(parts) == 6 and parts[4].upper() not in ("AM", "PM"):
            return datetime.strptime(" ".join(parts[:4] + parts[5:]), "%a %b %d %H:%M:%S %Y")
        if len(parts) == 7:
            return datetime.strptime(" ".join(parts[:5] + parts[6:]), "%a %b %d %I:%M:%S %p %Y")
    except ValueError:
        pass
    return None


async def read_clock(client: FppClient) -> PlayerClock:
    """Player time zone (GET /api/settings/TimeZone) and clock (GET /api/time).

    Either may fail on an odd player; then the clock says what it could not
    learn and times fall back to this computer's zone.
    """
    clock = PlayerClock(local_now=local_now())
    try:
        setting = await client.get_json("/api/settings/TimeZone")
        zone = setting.get("value") if isinstance(setting, dict) else None
        if isinstance(zone, str) and zone:
            clock.tz = ZoneInfo(zone)
    except (FppError, ZoneInfoNotFoundError, ValueError, OSError):
        pass
    try:
        reply = await client.get_json("/api/time")
        # `date` prints "Tue Apr  2 08:06:34 EDT 2019" (24-hour, 6 words) or
        # "Thu Dec 10 06:09:11 PM PST 2026" (12-hour, 7 words); the zone name is
        # not a UTC offset, so drop it and use the zone setting instead.
        parts = str(reply.get("time", "")).split() if isinstance(reply, dict) else []
        if clock.tz is not None:
            naive = parse_date_output(parts)
            if naive is not None:
                clock.player_now = naive.replace(tzinfo=clock.tz)
    except (FppError, ValueError):
        pass
    return clock
