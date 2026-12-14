"""Write docs/tools.md from the tool registry.

    uv run python docs/make_tools.py           write the page
    uv run python docs/make_tools.py --check   fail if the page is out of date

Names, groups, read or write, and arguments come from the code. The line about
each tool and the routes it uses are below; a tool without one, or a line
without a tool, is an error, so the page cannot miss a tool.
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

from fpp_mcp.tools import registry

PAGE = Path(__file__).with_name("tools.md")

# heading -> tool -> (what it does, the FPP routes it uses)
TOOLS: dict[str, dict[str, tuple[str, str]]] = {
    "See how the player is": {
        "fpp_status": ("What is playing, time left, what comes next, volume, test mode and warnings",
                       "GET /api/fppd/status, /api/system/info"),
        "fpp_health": ("Whether anything needs attention: warnings, disk, temperature, memory, clock",
                       "GET /api/system/status, /api/fppd/warnings, /api/time"),
        "fpp_logs": ("The newest lines of FPP's log, with an optional text filter",
                     "GET /api/file/Logs/fppd.log, /api/fppd/log"),
        "fpp_files": ("The files in one of the player's folders, with sizes and dates", "GET /api/files/{folder}"),
        "fpp_fseq_info": ("What a sequence file says about itself: length, channels and its song",
                          "GET /api/sequence/{name}/meta"),
    },
    "Playlists": {
        "fpp_playlists": ("Every playlist with its number of items and running time", "GET /api/playlists/validate"),
        "fpp_playlist_get": ("One playlist, item by item", "GET /api/playlist/{name}"),
        "fpp_playlist_validate": ("Missing files, wrong lengths, and items that are turned off or empty",
                                  "GET /api/playlists/validate, /api/playlist/{name}, /api/sequence/{name}/meta, /api/files/Music"),
        "fpp_playlist_save": ("Create or replace a playlist from sequence names; songs and lengths are looked up",
                              "POST /api/playlist/{name}"),
        "fpp_playlist_add": ("Add items at the end or at a position", "POST /api/playlist/{name}"),
        "fpp_playlist_remove": ("Remove one item", "POST /api/playlist/{name}"),
        "fpp_playlist_move": ("Move one item", "POST /api/playlist/{name}"),
        "fpp_playlist_set_item": ("Turn one item on or off", "POST /api/playlist/{name}"),
        "fpp_playlist_copy": ("Copy a playlist to a new name", "POST /api/playlist/{name}"),
        "fpp_playlist_delete": ("Delete a playlist", "DELETE /api/playlist/{name}"),
    },
    "Schedule": {
        "fpp_schedule_get": ("The schedule's entries, highest priority first", "GET /api/schedule"),
        "fpp_schedule_preview": ("What will play on each of the next 1 to 31 days", "GET /api/fppd/schedule/range"),
        "fpp_schedule_entry_add": ("Add one entry", "POST /api/schedule, /api/schedule/reload"),
        "fpp_schedule_entry_remove": ("Remove one entry", "POST /api/schedule, /api/schedule/reload"),
        "fpp_schedule_set": ("Replace the whole schedule", "POST /api/schedule, /api/schedule/reload"),
    },
    "Playback": {
        "fpp_play": ("Start a playlist or one sequence, optionally at a given item",
                     "POST /api/playlist/{name}/start/{repeat}, /api/command/Start Playlist At Item"),
        "fpp_stop": ("Stop after this item, at the end of the playlist, or at once",
                     "POST /api/playlists/stopgracefully, /api/playlists/stopgracefullyafterloop, /api/playlists/stop"),
        "fpp_next": ("Skip to the next item", "POST /api/command/Next Playlist Item"),
        "fpp_prev": ("Go back one item", "POST /api/command/Prev Playlist Item"),
        "fpp_pause": ("Pause", "POST /api/playlists/pause"),
        "fpp_resume": ("Resume after a pause", "POST /api/playlists/resume"),
        "fpp_volume": ("Read or set the volume", "GET and POST /api/system/volume"),
    },
    "Test the lights and run the player": {
        "fpp_test_mode": ("Light everything, a channel range or one model with a test pattern",
                          "GET and POST /api/testmode, GET /api/models"),
        "fpp_command": ("Run any FPP command by name, including your scripts", "GET /api/commands, POST /api/command/{name}"),
        "fpp_restart_fppd": ("Restart FPP's player program", "POST /api/system/fppd/restart"),
        "fpp_reboot": ("Reboot the player", "POST /api/system/reboot"),
    },
    "Between your computer and the player": {
        "fpp_compare": ("Which files are missing or older on the player than in your show folder",
                        "GET /api/files/{folder}"),
        "fpp_upload": ("Send sequences and songs from your show folder", "POST /api/file/{folder}/{name}"),
        "fpp_outputs": ("Whether the player's outputs match your xLights controllers",
                        "GET /api/channel/output/universeOutputs"),
        "fpp_backup": ("Save the player's whole configuration, passwords included, to your computer",
                       "POST /api/backups/configuration, GET /api/backups/configuration/JsonBackups/{file}"),
    },
}

HEAD = """# Tools

Written by `docs/make_tools.py` from the code; edit that file, not this one.

- **Reads** tools change nothing. **Changes** tools can, and each takes `dry_run` to show what it would do first.
- Tools in the last table work with files on your computer, so they need the server running there. The others need only the player, except that `fpp_fseq_info` can also read a sequence in your show folder when given `path`.
- Every tool also takes `host`, to ask a player other than the one in `FPP_HOST`. Where `verbose` is listed, it returns FPP's own full reply.
- The last column names the FPP routes a tool is built on. A tool may read a few more to check names or confirm the result.
"""


def page() -> str:
    registry.load_all()
    known = {fn.__name__: (group, fn, opts) for group in registry.GROUPS for fn, opts in registry._registry[group]}
    described = [name for tools in TOOLS.values() for name in tools]
    if missing := sorted(set(known) - set(described)):
        raise SystemExit(f"docs/make_tools.py has no line for: {', '.join(missing)}")
    if gone := sorted(set(described) - set(known)):
        raise SystemExit(f"docs/make_tools.py describes tools that do not exist: {', '.join(gone)}")
    last = list(TOOLS)[-1]
    out = [HEAD]
    for heading, tools in TOOLS.items():
        out.append(f"## {heading}\n\n| Tool | | What it does | Arguments | FPP routes |\n|---|---|---|---|---|")
        for name, (what, routes) in tools.items():
            group, fn, opts = known[name]
            if (group == "local") != (heading == last):
                raise SystemExit(f"{name} is in the {group} group, so it is under the wrong heading")
            kind = "Reads" if opts["annotations"].read_only_hint else "Changes"
            args = ", ".join(f"`{p}`" for p in inspect.signature(fn).parameters if p not in ("host", "ctx"))
            out.append(f"| `{name}` | {kind} | {what} | {args or 'none'} | {routes} |")
        out.append("")
    return "\n".join(out)


def main() -> None:
    text = page()
    if "--check" in sys.argv[1:]:
        if not PAGE.exists() or PAGE.read_text(encoding="utf-8") != text:
            raise SystemExit("docs/tools.md is out of date; run: uv run python docs/make_tools.py")
        return
    PAGE.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
