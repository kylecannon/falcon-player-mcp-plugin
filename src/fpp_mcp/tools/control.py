"""Playback, volume, test mode, commands, backups and restarts.

Every action is a POST (FPP blocks the GET forms cross-site and FPP 11 drops
them). Each tool follows fpp_mcp.safety: dry_run sends nothing and shows the
exact request; one that would interrupt a playing playlist (starting, stopping
now, test mode, restart, reboot) is refused, naming what plays and until when,
unless force=true; and the reply is read back from FPP, not what was sent.

Routes (FPP 10.4): www/api/index.php lines 236-240 (/playlists/stop, pause,
resume, stopgracefully, stopgracefullyafterloop), 252-254 (/playlist/:name/start/:repeat),
340 and 346 (/system/fppd/restart, /system/reboot), 355 and 362 (/system/volume,
/testmode); /api/command/{name} is fppd's own (src/commands/Commands.cpp, render_POST).
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.client import FppClient, FppError
from fpp_mcp.connect import make_client
from fpp_mcp.tools import common
from fpp_mcp.tools.common import capped, dump, fpp_errors, path_name
from fpp_mcp.tools.registry import tool
from fpp_mcp.tools.schedule import playable
from fpp_mcp.tools.status import compact_status

SETTLE_SECONDS = 0.4  # fppd takes a moment to act on a command; the read-back waits this long between tries
SETTLE_TRIES = 6
RESTART_TRIES = 20  # fppd's restart: tries at SETTLE_SECONDS * 5 apart
MAX_CHANNEL = 8192 * 1024  # FPPD_MAX_CHANNELS (src/Sequence.h)
_WRITE = {"read_only": False, "destructive": True}
_SAFETY_DOC = (
    " dry_run=true sends nothing and returns the exact request. While a playlist plays this is refused, "
    "naming it and until when, unless force=true. The reply is read back from FPP."
)
_SAFETY_DOC_PLAIN = " dry_run=true sends nothing and returns the exact request. The reply is read back from FPP."


def _doc(text: str):
    def deco(fn: Any) -> Any:
        fn.__doc__ = (fn.__doc__ or "") + text
        return fn

    return deco


# ------------------------------------------------------------- shared steps


def check_reply(reply: Any, host: str, what: str, *, empty_is_error: bool = True) -> str:
    """The text of FPP's answer to an action, or an error.

    FPP may answer a failed action with HTTP 200 and Status "Error" (or, for the
    test mode route, status "ERROR: ..."); fppd's command routes answer plain
    text, and PHP gives an empty reply when fppd did not answer."""
    if isinstance(reply, dict):
        status = str(reply.get("Status", reply.get("status", "")))
        if status.lower().startswith("error") or reply.get("success") is False:
            why = str(reply.get("Message") or reply.get("message") or reply.get("error") or status or "no reason given")
            raise ToolError(f"FPP at {host} did not {what}: {why.strip().rstrip('. ')}.")
        return str(reply.get("Message") or reply.get("message") or status or "")
    text = (reply if isinstance(reply, str) else "").strip()
    if not text and empty_is_error:
        raise ToolError(f"FPP at {host} gave no answer to {what}; fppd may not be running, so check fpp_status.")
    return text


async def post(client: FppClient, path: str, body: Any, what: str, *, empty_is_error: bool = True) -> str:
    data = b"" if body is None else json.dumps(body).encode()
    reply = await client.post_bytes(path, data, "application/json")
    return check_reply(reply, client.host, what, empty_is_error=empty_is_error)


def now_state(raw: dict[str, Any] | None) -> dict[str, Any]:
    """What the player is doing, from fppd's status; {"state": "fppd not running"} when it is down."""
    if raw is None:
        return {"state": "fppd not running"}
    c = compact_status(raw)
    return {k: c[k] for k in ("state", "playing", "volume", "test_mode") if k in c}


async def read_back(host: str | None, done: Any = None, tries: int = SETTLE_TRIES) -> tuple[dict[str, Any] | None, bool]:
    """fppd's status, waiting while `done(status)` is false (up to `tries` reads).
    Returns the last status and whether `done` held."""
    raw = None
    for n in range(tries):
        if n:
            await asyncio.sleep(SETTLE_SECONDS)
        raw = await safety.player_status(make_client(host))
        if done is None or done(raw):
            return raw, True
    return raw, False


async def refusal_for(client: FppClient, status: dict[str, Any] | None, action: str) -> str | None:
    """Why `action` must wait, or None when nothing is playing."""
    name = safety.playing_playlist(status)
    if name is None:
        return None
    playlist = None
    try:
        playlist = await client.get_json(f"/api/playlist/{path_name(name, 'playlist')}")
    except (FppError, ToolError):
        pass  # a sequence started by itself has no playlist; the item's time left is then all there is
    return safety.playing_refusal(status, None, action, playlist if isinstance(playlist, dict) else None)


ECHO_CHARS = 120  # what a reply echoes of the caller's own input, so a long argument cannot fill it
CHANGES_SHOWN = 5


def _short(text: Any) -> Any:
    if isinstance(text, str) and len(text) > ECHO_CHARS:
        return text[: ECHO_CHARS - 1] + "…"
    return text


def _echo(changes: list[str]) -> list[str]:
    shown = [_short(c) for c in changes[:CHANGES_SHOWN]]
    if len(changes) > CHANGES_SHOWN:
        shown.append(f"and {len(changes) - CHANGES_SHOWN} more")
    return shown


async def act(
    host: str | None, *, path: str, body: Any, what: str, changes: list[str], dry_run: bool, force: bool,
    action: str | None = None, done: Any = None, extra: dict[str, Any] | None = None,
    empty_is_error: bool = True, method: str = "POST", readback: bool = True,
) -> str:
    """The shared path of an action tool: refuse while it would interrupt play (when
    `action` says what it would interrupt), show the request on a dry run, send it,
    then read back the player's state, waiting until `done(status)` holds."""
    with fpp_errors():
        client = make_client(host)
        refusal = None
        if action:
            refusal = await refusal_for(client, await safety.player_status(client), action)
        if dry_run:
            return safety.dry_run_reply(method, path, body, changes, would_refuse=refusal if refusal and not force else None)
        if refusal and not force:
            raise ToolError(f"Nothing was done: {refusal}")
        reply = await post(make_client(host), path, body, what, empty_is_error=empty_is_error)
        raw, settled = await read_back(host, done) if readback else (None, True)
    out: dict[str, Any] = {"done": what, "changes": _echo(changes)}
    if reply:
        out["fpp_said"] = reply[:120]
    if refusal:
        out["forced"] = "done while it was playing (force=true)"
    out.update(extra or {})
    if readback:
        out["now"] = now_state(raw)
    if not settled:
        out["note"] = "fppd had not yet changed state when read back; check fpp_status in a moment"
    return capped(out, [])


# ------------------------------------------------------------- play and stop


def _flag(value: bool) -> str:
    return "true" if value else "false"


@tool("player", title="FPP play", **_WRITE)
@_doc(_SAFETY_DOC)
async def fpp_play(
    playlist: str | None = None, sequence: str | None = None, repeat: bool = False,
    start_item: int | None = None, dry_run: bool = False, force: bool = False, host: str | None = None,
) -> str:
    """Start a playlist, or one sequence by itself (give exactly one of `playlist` and
    `sequence`; .fseq may be left off a sequence). `repeat` loops it until stopped.
    `start_item` starts a playlist at that item, numbered from 1 as fpp_playlist_get counts them
    (lead-in first). The name must be one FPP can play; a name it does not have is refused with
    the closest ones. A schedule can still stop what is started here when its entry ends."""
    if (playlist is None) == (sequence is None):
        raise ToolError("Give exactly one of `playlist` (a playlist name) and `sequence` (a sequence name).")
    if start_item is not None and (isinstance(start_item, bool) or not isinstance(start_item, int) or start_item < 1):
        raise ToolError("start_item is the item's number from 1, as fpp_playlist_get shows it.")
    if start_item is not None and sequence is not None:
        raise ToolError("start_item is for a playlist; a sequence plays from its start.")
    name = playlist if sequence is None else (sequence if sequence.endswith(".fseq") else sequence + ".fseq")
    assert name is not None
    with fpp_errors():
        names = await playable(make_client(host))
    if name not in names:
        close = safety.candidates(name, names)
        near = f" (on FPP: {', '.join(repr(n) for n in close)})" if close else " (nothing like it on FPP)"
        raise ToolError(f"Nothing was started: {name!r} is not a playlist or sequence FPP can play{near}.")
    quoted = path_name(name, "playlist")
    if start_item is None:
        path, body = f"/api/playlist/{quoted}/start/{_flag(repeat)}", None
    else:  # fppd's "Start Playlist At Item": name, item, repeat, ifNotRunning, scheduleProtected
        path, body = "/api/command/Start%20Playlist%20At%20Item", [name, str(start_item), _flag(repeat), "false", "false"]
    where = f", at item {start_item}" if start_item else ""

    def started(raw: dict[str, Any] | None) -> bool:
        return raw is not None and (
            safety.playing_playlist(raw) == name or str(raw.get("current_sequence") or "") == name)

    return await act(
        host, path=path, body=body, what=f"start {name!r}", dry_run=dry_run, force=force, action=f"starting {name!r}",
        changes=[f"starts {name!r}{' on repeat' if repeat else ''}{where}"], done=started,
        empty_is_error=start_item is None,  # the PHP route answers empty when fppd did not; fppd's own command route may not
    )


_STOP_PATHS = {
    "graceful": ("/api/playlists/stopgracefully", "stops after the current item finishes"),
    "after_loop": ("/api/playlists/stopgracefullyafterloop", "stops when the playlist reaches its end"),
    "now": ("/api/playlists/stop", "stops at once"),
}


@tool("player", title="FPP stop", **_WRITE)
@_doc(" Only mode 'now' is refused while a playlist plays unless force=true; the other modes let it finish.")
async def fpp_stop(mode: str = "graceful", dry_run: bool = False, force: bool = False, host: str | None = None) -> str:
    """Stop the playlist that is playing. mode 'graceful' (default) stops after the current item,
    'after_loop' lets the playlist reach its end first (it stops repeating), 'now' stops at once."""
    if mode not in _STOP_PATHS:
        raise ToolError("mode must be graceful, after_loop or now.")
    path, text = _STOP_PATHS[mode]
    return await act(
        host, path=path, body=None, what=f"stop ({mode})", dry_run=dry_run, force=force,
        action="stopping it now" if mode == "now" else None, changes=[f"{mode}: {text}"],
        done=None if mode != "now" else lambda raw: raw is None or safety.playing_playlist(raw) is None,
    )


def _transport(name: str, title: str, path: str, body: Any, text: str, empty_is_error: bool = True) -> Any:
    async def fn(dry_run: bool = False, host: str | None = None) -> str:
        return await act(host, path=path, body=body, what=text, dry_run=dry_run, force=False,
                         changes=[text], empty_is_error=empty_is_error)

    fn.__name__ = name
    fn.__qualname__ = name
    fn.__doc__ = f"{text[0].upper()}{text[1:]} of the playlist that is playing (a POST; nothing happens if nothing plays)." + _SAFETY_DOC_PLAIN
    return tool("player", title=title, **_WRITE)(fn)


fpp_next = _transport("fpp_next", "FPP next item", "/api/command/Next%20Playlist%20Item", [], "skip to the next item", False)
fpp_prev = _transport("fpp_prev", "FPP previous item", "/api/command/Prev%20Playlist%20Item", [], "go back to the previous item", False)
fpp_pause = _transport("fpp_pause", "FPP pause", "/api/playlists/pause", None, "pause the item")
fpp_resume = _transport("fpp_resume", "FPP resume", "/api/playlists/resume", None, "resume the paused playlist")


# ------------------------------------------------------------- volume


@tool("player", title="FPP volume", **_WRITE)
@_doc(_SAFETY_DOC_PLAIN)
async def fpp_volume(level: int | None = None, dry_run: bool = False, host: str | None = None) -> str:
    """Read the volume (no `level`) or set it, 0 to 100."""
    if level is not None and (isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100):
        raise ToolError("level is a whole number from 0 to 100.")
    with fpp_errors():
        client = make_client(host)
        before = await _volume(client)
        if level is None:
            return dump({"volume": before})
        body = {"volume": level}
        if dry_run:
            return safety.dry_run_reply("POST", "/api/system/volume", body, [f"volume {before} -> {level}"])
        writer = make_client(host)
        check_reply(await writer.post_json("/api/system/volume", body), writer.host, "set the volume", empty_is_error=False)
        after = await _volume(make_client(host))
    out: dict[str, Any] = {"volume": after, "was": before}
    if after != level:
        out["note"] = f"FPP reports {after}, not the {level} that was set"
    return dump(out)


async def _volume(client: FppClient) -> Any:
    raw = await client.get_json("/api/system/volume")
    return raw.get("volume") if isinstance(raw, dict) else None


# ------------------------------------------------------------- test mode

COLOURS = {"red": "FF0000", "green": "00FF00", "blue": "0000FF", "white": "FFFFFF", "yellow": "FFFF00",
           "cyan": "00FFFF", "magenta": "FF00FF", "orange": "FF8000"}
RANGE = re.compile(r"\d+(-\d+)?(,\d+(-\d+)?)*")
RGB_PATTERN = "FF000000FF000000FF"  # ChannelTester.cpp: red, green, blue, three channels each
PATTERNS = {"rgb_cycle": ("RGBCycle", "RGBCycle-RGB"), "rgb_chase": ("RGBChase", "RGBChase-RGB"), "solid": ("RGBFill", None)}


def _colour(value: str) -> tuple[int, int, int]:
    text = COLOURS.get(value.strip().lower(), value.strip().lstrip("#"))
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", text):
        raise ToolError(f"colour {value!r} is not one of {', '.join(COLOURS)} or a hex colour such as #FF8800.")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


async def channel_set(client: FppClient, channels: str | None) -> tuple[str, str]:
    """FPP's channelSet text for `channels`: a range such as 1-520 (or 1-100,200-300), a
    model name (looked up on FPP), or every channel. Returns it and how to describe it."""
    if not channels:
        return f"1-{MAX_CHANNEL}", "all channels"
    text = channels.replace(" ", "")
    if RANGE.fullmatch(text):
        for part in text.split(","):
            lo, _, hi = part.partition("-")
            if int(lo) < 1 or (hi and int(hi) < int(lo)):
                raise ToolError(f"channels {channels!r} is not a range; give channel numbers from 1, such as 1-520.")
        return text, f"channels {text}"
    models = await client.get_json("/api/models")
    rows = [m for m in models if isinstance(m, dict) and m.get("Name")] if isinstance(models, list) else []
    for m in rows:
        if str(m["Name"]).lower() == channels.strip().lower():
            start, count = int(m["StartChannel"]), int(m["ChannelCount"])
            return f"{start}-{start + count - 1}", f"model {m['Name']} (channels {start}-{start + count - 1})"
    close = safety.candidates(channels, [str(m["Name"]) for m in rows])
    near = f" (models on FPP: {', '.join(repr(n) for n in close)})" if close else " (no model like it on FPP)"
    raise ToolError(f"channels {channels!r} is neither a channel range such as 1-520 nor a model name{near}.")


@tool("player", title="FPP test mode", **_WRITE)
@_doc(" Turning test mode on is refused while a playlist plays unless force=true; turning it off never is.")
async def fpp_test_mode(
    on: bool, pattern: str | None = None, channels: str | None = None, colour: str | None = None,
    cycle_ms: int = 1000, dry_run: bool = False, force: bool = False, host: str | None = None,
) -> str:
    """Turn the display test on or off. pattern is 'rgb_cycle' (default: every light red, then
    green, then blue), 'rgb_chase' (a red, green, blue chase) or 'solid' (one colour; give
    `colour` as a name or hex such as #FF8800, white by default). `channels` limits it to a range
    such as 1-520 (or 1-100,200-300) or one model's name; the default is every channel. cycle_ms
    is the time per step, 100 to 10000."""
    if not on:
        body: dict[str, Any] = {"enabled": 0}
        what, changes = "turn test mode off", ["test mode off"]
    else:
        if pattern is None:
            pattern = "solid" if colour else "rgb_cycle"
        if pattern not in PATTERNS:
            raise ToolError("pattern must be rgb_cycle, rgb_chase or solid.")
        if colour and pattern != "solid":
            raise ToolError("colour is for pattern 'solid'.")
        if isinstance(cycle_ms, bool) or not isinstance(cycle_ms, int) or not 100 <= cycle_ms <= 10000:
            raise ToolError("cycle_ms is a whole number from 100 to 10000.")
        with fpp_errors():
            channel_text, where = await channel_set(make_client(host), channels)
        mode, sub = PATTERNS[pattern]
        body = {"enabled": 1, "mode": mode, "cycleMS": cycle_ms, "channelSet": channel_text,
                "channelSetType": "channelRange", "channelsPerNode": 3}
        if pattern == "solid":
            r, g, b = _colour(colour or "white")
            body.update({"color1": r, "color2": g, "color3": b})
            shown = f"solid {colour or 'white'}"
        else:
            body.update({"subMode": sub, "colorPattern": RGB_PATTERN})
            shown = pattern.replace("_", " ")
        what, changes = "turn test mode on", [f"test mode on: {shown} on {where}"]
    result = await act(
        host, path="/api/testmode", body=body, what=what, dry_run=dry_run, force=force,
        action="test mode" if on else None, changes=changes, empty_is_error=False,
        done=lambda raw: raw is None or (raw.get("status_name") == "testing") == bool(on),
    )
    if dry_run:
        return result
    try:
        stored = await make_client(host).get_json("/api/testmode")
    except FppError:
        return result
    cfg = stored.get("config") if isinstance(stored, dict) and isinstance(stored.get("config"), dict) else stored
    out = json.loads(result)
    if isinstance(cfg, dict):
        out["stored"] = {k: _short(cfg[k]) for k in ("enabled", "mode", "subMode", "channelSet", "cycleMS") if k in cfg}
    return capped(out, [])


# ------------------------------------------------------------- commands

# Commands that start, stop or switch what plays, or restart the player; these wait while a playlist plays.
INTERRUPTING = {
    "Start Playlist", "Start Playlist At Item", "Start Playlist At Random Item", "Toggle Playlist", "Stop Now",
    "Insert Playlist Immediate", "Start Next Scheduled Item", "Test Start", "Restart FPPD", "Reboot",
    "Shutdown", "Switch To Remote Mode", "Switch To Player Mode", "Outputs Off", "All Lights Off",
}


@tool("player", title="FPP command", **_WRITE)
@_doc(" Commands that start, stop or switch what plays, or restart or shut down the player, are refused "
      "while a playlist plays unless force=true.")
async def fpp_command(
    name: str, args: list[str | int | float | bool] | None = None, dry_run: bool = False, force: bool = False,
    host: str | None = None,
) -> str:
    """Run any FPP command by name, for whatever the other tools do not cover, with its
    arguments as a list in the order FPP lists them. The name must be one FPP has
    (GET /api/commands; a name it does not have is refused with the closest ones, and a command
    that takes arguments is refused when it is given too few or too many)."""
    given = [(_flag(a) if isinstance(a, bool) else str(a)) for a in (args or [])]
    with fpp_errors():
        commands = await make_client(host).get_json("/api/commands")
    rows = {str(c["name"]): c for c in commands if isinstance(c, dict) and c.get("name")} if isinstance(commands, list) else {}
    if name not in rows:
        close = safety.candidates(name, list(rows))
        near = f" (on FPP: {', '.join(repr(n) for n in close)})" if close else " (nothing like it on FPP)"
        raise ToolError(f"Nothing was run: FPP has no command {name!r}{near}.")
    spec = [a for a in rows[name].get("args") or [] if isinstance(a, dict)]
    required = [a for a in spec if not a.get("optional")]
    open_ended = any(a.get("type") == "subcommand" for a in spec)  # Test Start declares 2 arguments and takes 4 or 5
    if len(given) < len(required) or (len(given) > len(spec) and not open_ended):
        want = ", ".join(f"{a.get('name')}{'?' if a.get('optional') else ''}" for a in spec) or "none"
        raise ToolError(f"Nothing was run: {name!r} takes {len(required)} to {len(spec)} arguments ({want}), not {len(given)}.")
    return await act(
        host, path=f"/api/command/{path_name(name, 'command')}", body=given, what=f"run {name!r}", dry_run=dry_run,
        force=force, action=f"running {name!r}" if name in INTERRUPTING else None,
        changes=[f"runs {name}({', '.join(given)})"], empty_is_error=False,  # a command may have nothing to say
    )


# ------------------------------------------------------------- backup


@tool("local", title="FPP backup", **_WRITE)
@_doc(" Saved under the show folder's FPP backups/<date>/ (or, with no show folder, under FPP_MCP_DATA_DIR,"
      " else ~/.local/share/fpp-mcp; the reply gives the path) and never over an earlier file. The file holds the"
      " player's passwords and tokens.")
async def fpp_backup(dry_run: bool = False, host: str | None = None) -> str:
    """Make a configuration backup on the player (POST /api/backups/configuration), download it to
    the show folder and return the path, size and what it holds."""
    path = "/api/backups/configuration"
    body = {"backup_comment": "fpp-mcp backup", "trigger_source": "fpp-mcp"}
    if dry_run:
        return safety.dry_run_reply(
            "POST", path, body, ["makes a configuration backup on the player"],
            then=f"GET /api/backups/configuration/JsonBackups/<file>, saved under {safety.backup_root()}/<date>/",
        )
    with fpp_errors():
        client = make_client(host)
        reply = await client.post_json(path, body)
        check_reply(reply, client.host, "make the configuration backup")
        remote = str(reply.get("backup_file_path") or "") if isinstance(reply, dict) else ""
        file = remote.rsplit("/", 1)[-1]
        if not file.endswith(".json"):
            raise ToolError(f"FPP at {client.host} made a backup but did not say where ({remote or 'no path'}); "
                            "check the player's backups page.")
        text = await make_client(host).get_text(f"/api/backups/configuration/JsonBackups/{path_name(file, 'backup')}")
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict) and {"Status", "file", "dir"} <= data.keys():  # DownloadJsonBackup's failures (backups.php)
        raise ToolError(f"FPP made {file} but could not give it back: {data['Status']}; it is on the player, not saved here.")
    if not isinstance(data, dict):
        raise ToolError(f"FPP made {file} but the download was not a backup file; it is on the player, not saved here.")
    folder = safety.backup_root() / common.local_now().date().isoformat()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"FPP configuration {file}"
        for n in range(1, 100):
            target = folder / (f"FPP configuration {file}" if n == 1 else f"FPP configuration {n} {file}")
            try:
                with open(target, "x", encoding="utf-8") as fh:  # never replace an earlier copy
                    fh.write(text)
                break
            except FileExistsError:
                continue
        else:
            raise OSError("too many backups with this name")
    except OSError as err:
        raise ToolError(f"FPP made {file} on the player but it could not be saved here ({err}); "
                        f"check {folder} can be written.") from None
    on_disk = target.stat().st_size
    return dump({"saved": str(target), "bytes": on_disk, "on_player": remote, "sections": len(data),
                 "copied_to_usb": bool(reply.get("copied_to_usb")) if isinstance(reply, dict) else None})


# ------------------------------------------------------------- restarts


@tool("player", title="FPP restart fppd", **_WRITE)
@_doc(" Refused while a playlist plays unless force=true; it stops what plays. The restart stops and starts fppd before FPP answers, which can take longer than the time budget (FPP_TIMEOUT); the reply then says so and still reports whether fppd answers again. On a server running on the player itself, the restart stops that server too, so an error here usually means it worked: check fpp_status before trying again.")
async def fpp_restart_fppd(dry_run: bool = False, force: bool = False, host: str | None = None) -> str:
    """Restart the fppd process (POST /api/system/fppd/restart) and wait for it to answer again."""
    with fpp_errors():
        client = make_client(host)
        refusal = await refusal_for(client, await safety.player_status(client), "restarting fppd")
        if dry_run:
            return safety.dry_run_reply("POST", "/api/system/fppd/restart", None, ["restarts fppd"],
                                        would_refuse=refusal if refusal and not force else None)
        if refusal and not force:
            raise ToolError(f"Nothing was done: {refusal}")
        late = None
        try:  # the route stops and starts fppd before it answers (system.php RestartFPPD), which can outlast the time budget
            await post(make_client(host), "/api/system/fppd/restart", None, "restart fppd", empty_is_error=False)
        except FppError as err:
            if err.status is not None:
                raise
            late = str(err)
        raw, up = None, False
        for n in range(RESTART_TRIES):
            if n:
                await asyncio.sleep(SETTLE_SECONDS * 5)
            try:
                raw = await make_client(host).get_json("/api/fppd/status")
            except FppError:
                continue
            up = isinstance(raw, dict)
            if up:
                break
    out: dict[str, Any] = {"done": "restart fppd", "fppd": "answering again" if up else "not answering yet"}
    if up:
        out["now"] = now_state(raw)
    else:
        out["note"] = "fppd had not answered after the restart; check fpp_status and fpp_logs in a moment"
    if late:
        out["request"] = f"the restart request did not return in time ({late})"
    if refusal:
        out["forced"] = "restarted while it was playing (force=true)"
    return dump(out)


@tool("player", title="FPP reboot", **_WRITE)
@_doc(" Refused while a playlist plays unless force=true. The player is unreachable for about a minute.")
async def fpp_reboot(dry_run: bool = False, force: bool = False, host: str | None = None) -> str:
    """Reboot the player's operating system (POST /api/system/reboot). The reply cannot read the result
    back, because the player is going down; call fpp_status after a minute."""
    out = await act(
        host, path="/api/system/reboot", body=None, what="reboot", dry_run=dry_run, force=force,
        action="rebooting", changes=["reboots the player"], empty_is_error=False,
        readback=False,
    )
    if dry_run:
        return out
    data = json.loads(out)
    data["note"] = "the player is going down and will be unreachable for about a minute; check fpp_status then"
    return dump(data)
