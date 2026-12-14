"""The safety rules every write tool follows.

- dry_run: `dry_run_reply` shows exactly what would be sent and what would change.
- A write that would interrupt what is playing is refused unless `force`;
  `playing_refusal` names what plays and until when.
- Before the first change to a playlist or the schedule in this process,
  `save_backup` keeps a copy under `<show>/FPP backups/<date>/`, or under the
  data folder when there is no show folder (as on the player itself).
- Every write reads back from FPP and returns what is stored (the tools do this).
- Never invent a file name: `candidates` lists what exists, to stop with.
"""

from __future__ import annotations

import difflib
import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

from fpp_mcp.client import FppClient, FppError
from fpp_mcp.config import show_folder
from fpp_mcp.tools import common
from fpp_mcp.tools.common import dump, seconds_text

BACKUP_FOLDER = "FPP backups"
DATA_DIR_ENV = "FPP_MCP_DATA_DIR"  # where backups go when there is no show folder, such as the plugin's data folder
SECTION_KEYS = ("leadIn", "mainPlaylist", "leadOut")

# (host, kind, name) -> where this process saved its copy; None when there was nothing to save.
_backed_up: dict[tuple[str, str, str], str | None] = {}


def forget_backups() -> None:
    """Start again as a new process would (tests use this)."""
    _backed_up.clear()


# ---------------------------------------------------------------- dry run


def dry_run_reply(method: str, path: str, body: Any, changes: list[str], **extra: Any) -> str:
    """What a write would send and change, sending nothing.

    The body is the exact JSON that would go to FPP, so this reply is not cut
    to 2 KB."""
    send: dict[str, Any] = {"method": method, "path": path}
    if body is not None:
        send["content_type"] = "application/json"
        send["body"] = body
    out: dict[str, Any] = {"dry_run": True, "changed": "nothing; this was a dry run", "would_send": send,
                           "changes": changes}
    out.update({k: v for k, v in extra.items() if v is not None})
    return dump(out)


# ---------------------------------------------------------------- playing


async def player_status(client: FppClient) -> dict[str, Any] | None:
    """fppd's status; None when fppd is not running (nothing can be playing)."""
    try:
        raw = await client.get_json("/api/fppd/status")
    except FppError as err:
        if err.status in (502, 503, 504):  # Apache answers these for fppd routes while fppd is stopped
            return None
        raise
    return raw if isinstance(raw, dict) else None


def playing_playlist(status: dict[str, Any] | None) -> str | None:
    """The playlist that is playing (or paused mid-way), if any."""
    if not status or str(status.get("status_name") or "idle") == "idle":
        return None
    cur = status.get("current_playlist")
    name = cur.get("playlist") if isinstance(cur, dict) else None
    return name if isinstance(name, str) and name else None


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def until_text(status: dict[str, Any], playlist: dict[str, Any] | None) -> str:
    """Until when the playing playlist plays.

    The scheduler's end time when the schedule started it; otherwise the end of
    the current pass, from the item's time left and the lengths of the items
    after it, on this machine's clock."""
    name = playing_playlist(status)
    sched = status.get("scheduler") if isinstance(status.get("scheduler"), dict) else {}
    cur = sched.get("currentPlaylist") if isinstance(sched.get("currentPlaylist"), dict) else {}
    if cur.get("playlistName") == name:
        end = cur.get("actualEndTimeStr") or cur.get("scheduledEndTimeStr")
        if end:
            return f"{end} (its scheduled end)"
    left = _num(status.get("seconds_remaining")) or 0.0
    info = status.get("current_playlist") if isinstance(status.get("current_playlist"), dict) else {}
    index = _num(info.get("index"))
    if not playlist or not index:
        return f"at least {_clock(left)}, when the current item ends"
    items = [e for k in SECTION_KEYS for e in playlist.get(k) or [] if isinstance(e, dict)]
    left += sum(_num(e.get("duration")) or 0.0 for e in items[int(index):])
    text = f"about {_clock(left)}, {seconds_text(left)} from now"
    # The player's own repeat (fppd's repeat_mode), not the stored playlist's: a
    # playlist started without repeat plays once whatever its file says.
    if _num(status.get("repeat_mode")):
        text += ", the end of this pass; it repeats until stopped"
    return text


def _clock(seconds_from_now: float) -> str:
    """The time `seconds_from_now` on this machine's clock, such as 4:51 PM."""
    when = common.local_now() + timedelta(seconds=seconds_from_now)
    return when.strftime("%I:%M %p").lstrip("0")


def playing_refusal(status: dict[str, Any] | None, playlist_name: str | None, action: str,
                    playlist: dict[str, Any] | None = None) -> str | None:
    """Why `action` must wait, or None when nothing it would interrupt is playing.

    `playlist_name` is the playlist the write changes; None means any playback
    would be interrupted."""
    name = playing_playlist(status)
    if name is None or (playlist_name is not None and name != playlist_name):
        return None
    assert status is not None
    item = status.get("current_sequence") or status.get("current_song")
    state = "is paused" if status.get("status_name") == "paused" else "is playing"
    what = f"{name!r} {state}" + (f" ({item})" if item else "")
    return (
        f"{what} until {until_text(status, playlist)}; {action} would change it while it plays. "
        "Wait until it ends, or pass force=true to do it anyway."
    )


# ---------------------------------------------------------------- backups


def backup_root() -> Path:
    """`<show>/FPP backups` when FPP_SHOW_DIR names a folder that exists; otherwise under the data
    folder (FPP_MCP_DATA_DIR, else this user's data folder for fpp-mcp)."""
    show = show_folder()
    if show is not None and show.is_dir():
        return show / BACKUP_FOLDER
    data = os.environ.get(DATA_DIR_ENV)
    if data:
        return Path(data).expanduser() / BACKUP_FOLDER
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "fpp-mcp" / BACKUP_FOLDER


def save_backup(host: str, kind: str, name: str, content: Any) -> str:
    """Keep a copy of `content` before the first change to it in this process.

    Returns what to tell the caller: where the copy is, where an earlier copy
    from this run is, or that there was nothing to save (it did not exist). Raises OSError when the
    copy cannot be written, so the write does not go ahead without it."""
    key = (host, kind, name)
    if _backed_up.get(key):
        return f"saved earlier in this run: {_backed_up[key]}"
    # One this run created has no earlier copy; it gets one before its first change after that.
    if content is None:
        _backed_up[key] = None
        return "nothing to back up: it did not exist"
    now = common.local_now()
    folder = backup_root() / now.date().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{kind} {name} {now.strftime('%H%M%S')}"
    text = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
    for n in range(1, 100):
        file = folder / (f"{stem}.json" if n == 1 else f"{stem} ({n}).json")
        try:
            with open(file, "x", encoding="utf-8") as fh:  # never replace an earlier copy
                fh.write(text)
        except FileExistsError:
            continue
        _backed_up[key] = str(file)
        return str(file)
    raise OSError(f"too many backups named {stem!r} in {folder}")


# ---------------------------------------------------------------- comparing and names


def same_playlist(a: Any, b: Any) -> bool:
    """Equal apart from playlistInfo, which FPP works out again on each POST
    (updatePlaylistInfo), so a stored copy's totals need not match an edited one's."""
    def strip(p: Any) -> Any:
        return {k: v for k, v in p.items() if k != "playlistInfo"} if isinstance(p, dict) else p

    return strip(a) == strip(b)


def candidates(wanted: str, names: list[str], n: int = 5) -> list[str]:
    """Existing names most like `wanted`, best first, for a refusal to list.

    Names are compared without their extensions, so a shared ".mp3" counts
    for nothing."""

    def stem(name: str) -> str:
        return name.lower().rsplit(".", 1)[0].strip()

    by_stem: dict[str, list[str]] = {}
    for name in names:
        by_stem.setdefault(stem(name), []).append(name)
    want = stem(wanted)
    close = difflib.get_close_matches(want, list(by_stem), n=n, cutoff=0.6)
    words = [w for w in want.replace("-", " ").split() if len(w) > 2]
    sharing = [k for k in by_stem if k not in close and words
               and sum(w in k.split() for w in words) >= max(1, (len(words) + 1) // 2)]
    return [name for k in (close + sharing) for name in by_stem[k]][:n]
