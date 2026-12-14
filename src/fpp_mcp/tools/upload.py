"""Upload files from the show folder to the player, many in one call.

FPP 10.4 (www/api/index.php:88, www/api/controllers/files.php:1788 PostFile):
`POST /api/file/{dir}/{name}` writes the request body to the media folder.
Without `sb` the file is opened with mode "w" (replaced, cut to the new length);
with `sb` it is opened "c+" (not cut) and the body is written at offset
sb * bs. FPP answers 200 with {"status": "OK", "written", "size", "offset"};
a bad folder is a 200 with another status text, so that is read as an error.

A file up to one block goes in a single POST. A larger one goes in blocks: the
first without `sb` (which cuts any older, longer copy), then each next block
with `sb=<index>&bs=<block size>`.
"""

from __future__ import annotations

import fnmatch
import glob as globlib
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.client import FppClient, FppError
from fpp_mcp.compare import MUSIC_PATTERN, compare_folders
from fpp_mcp.config import Settings
from fpp_mcp.connect import make_client
from fpp_mcp.tools.common import capped_named, dump, fpp_errors, need_show_folder, path_name, read_clock
from fpp_mcp.tools.read import resolve_local
from fpp_mcp.tools.registry import tool

BLOCK_BYTES = 4 * 1024 * 1024  # a file larger than this is sent in blocks of this size
BLOCK_SECONDS = 60.0  # time budget for one block (never below the player-read timeout)
ASSET_NOTE = "sent as it is on disk; nothing is converted to the player's channel range"


class Refused(FppError):
    """FPP answered, but not with success; the next file may still go."""


@dataclass
class Item:
    name: str
    path: Path
    dir: str
    size: int
    mtime: float


def _dir_for(name: str) -> str | None:
    if name.casefold().endswith(".fseq"):
        return "Sequences"
    if any(fnmatch.fnmatch(name.casefold(), p.strip()) for p in MUSIC_PATTERN.split(",")):
        return "Music"
    return None


def _nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def _place(path: Path, root: Path) -> str:
    """Where a file sits, relative to the show folder when it is inside it."""
    try:
        return str(path.parent.relative_to(root)) or "."
    except ValueError:
        return str(path.parent)


PROBLEMS_SHOWN = 5  # failures an error lists before "and N more", so one bad answer per file cannot fill it


def gather(paths: str | list[str]) -> tuple[list[Item], list[list[Any]], list[str]]:
    """The files named by `paths` (files, folders and wildcards under the show folder).

    Returns the files to consider, the names found in more than one place
    ([name, [places]]) and the names of other file types, which are not uploaded."""
    given = [paths] if isinstance(paths, str) else list(paths)
    if not given:
        raise ToolError("Give at least one file, folder or wildcard such as 'Light Shows/*.fseq'.")
    show = need_show_folder()
    found: list[Path] = []
    explicit: set[Path] = set()
    root = show.resolve()
    for item in given:
        literal = Path(item) if Path(item).is_absolute() else show / item
        if any(c in item for c in "*?[") and not literal.exists():  # "Song [Live].mp3" is a name, not a wildcard
            pattern = item if Path(item).is_absolute() else str(root / item)
            hits = [Path(h) for h in globlib.glob(pattern, recursive=True)]
            files = []
            for h in sorted(hits):
                real = h.resolve()
                if real.is_file() and root in real.parents:
                    files.append(real)
            if not files:
                raise ToolError(f"The wildcard {item!r} matches no file in the show folder {show}.")
            found += files
            explicit.update(files)
            continue
        target = resolve_local(item, "path")
        if target.is_dir():
            inside = []
            for e in target.iterdir():
                real = e.resolve()  # a link may point outside the show folder; never send what it points to
                if not e.name.startswith(".") and real.is_file() and root in real.parents:
                    inside.append(real)
            found += sorted(inside, key=lambda e: e.name.casefold())
        elif target.is_file():
            found.append(target)
            explicit.add(target)
        else:
            raise ToolError(f"{item!r} is neither a file nor a folder.")
    by_name: dict[str, list[Path]] = {}
    other: list[str] = []
    for f in dict.fromkeys(found):
        if _dir_for(f.name) is None:
            if f in explicit:
                raise ToolError(f"{f.name!r} is not a sequence (.fseq) or an audio file, so it is not uploaded.")
            other.append(f.name)
            continue
        by_name.setdefault(_nfc(f.name), []).append(f)
    items: list[Item] = []
    conflicts: list[list[Any]] = []
    for key, same in by_name.items():
        if len(same) > 1:
            conflicts.append([same[0].name, [_place(p, root) for p in same]])
            continue
        st = same[0].stat()
        items.append(Item(same[0].name, same[0], _dir_for(same[0].name) or "", st.st_size, st.st_mtime))
    items.sort(key=lambda i: (i.dir != "Sequences", i.name.casefold()))
    return items, conflicts, other


async def _listing(client: FppClient, folder: str) -> list[Any]:
    raw = await client.get_json(f"/api/files/{folder}")
    files = raw.get("files") if isinstance(raw, dict) else raw
    if not isinstance(files, list):
        raise ToolError(f"FPP at {client.host} has no folder {folder!r}; check the player's version.")
    return files


def _sizes(files: list[Any]) -> dict[str, Any]:
    return {_nfc(f["name"]): f.get("sizeBytes") for f in files if isinstance(f, dict) and isinstance(f.get("name"), str)}


# (host, folder, name) of uploads this process began and has not confirmed. FPP writes over its copy as the
# blocks arrive, so what a cut-off upload leaves is newer and shorter: just like a converted copy, which
# only_changed leaves alone.
_unfinished: set[tuple[str, str, str]] = set()


def _key(client: FppClient, item: Item) -> tuple[str, str, str]:
    return client.host.lower(), item.dir, _nfc(item.name)


def _check(reply: Any, name: str, expected: int | None) -> None:
    """FPP may answer a failed action with HTTP 200 and another status text."""
    status = None
    if isinstance(reply, dict):
        status = next((v for k, v in reply.items() if str(k).lower() == "status"), None)
    if not isinstance(reply, dict) or str(status or "").upper() != "OK":
        detail = status if isinstance(status, str) and status else "an unexpected reply"
        raise Refused(f"FPP did not accept {name!r}: {detail}.")
    if expected is not None and reply.get("written") is not None and str(reply["written"]) != str(expected):
        raise Refused(f"FPP wrote {reply['written']} of the {expected} bytes sent for {name!r}.")


async def _send(client: FppClient, item: Item, report: Any) -> None:
    """One file: a single POST, or blocks for a large one."""
    url = f"/api/file/{item.dir}/{path_name(item.name, 'file')}"
    seconds = max(BLOCK_SECONDS, Settings.from_env().timeout)
    with open(item.path, "rb") as fh:
        index = 0
        sent = 0
        while True:
            data = fh.read(BLOCK_BYTES)
            if not data and index > 0:
                break
            client.new_budget(seconds)
            params = {"bs": BLOCK_BYTES, "sb": index} if index > 0 else None
            reply = await client.post_bytes(url, data, **({"params": params} if params else {}))
            _check(reply, item.name, len(data))
            sent += len(data)
            index += 1
            await report(len(data), f"{item.name} {sent}/{item.size} bytes")
            if len(data) < BLOCK_BYTES:
                break
    if item.size != sent:
        raise FppError(f"{item.name!r} changed size on disk while it was read; upload it again.")


def _playing_refusal(status: dict[str, Any] | None, names: list[str]) -> str | None:
    """Why the upload must wait: one of the files is what the player is playing."""
    if not status or str(status.get("status_name") or "idle") == "idle":
        return None
    playing = {str(status.get(k)) for k in ("current_sequence", "current_song") if status.get(k)}
    hit = [n for n in names if _nfc(n) in {_nfc(p) for p in playing}]
    if not hit:
        return None
    cur = status.get("current_playlist")
    plist = cur.get("playlist") if isinstance(cur, dict) else None
    state = "is paused" if status.get("status_name") == "paused" else "is playing"
    return (f"{hit[0]!r} {state}" + (f" in playlist {plist!r}" if plist else "")
            + "; uploading would replace it while it plays. Wait until it ends, or pass force=true to upload anyway.")


@tool("local", title="Upload files to FPP", read_only=False, destructive=True)
async def fpp_upload(
    paths: str | list[str],
    only_changed: bool = True,
    dry_run: bool = False,
    force: bool = False,
    host: str | None = None,
    ctx: Context | None = None,
) -> str:
    """Upload files from the show folder to FPP in one call. `paths` is a file, a
    folder (its files, not subfolders), a wildcard such as 'Light Shows/*.fseq', or
    a list of these, absolute or relative to the show folder. .fseq goes to
    Sequences and audio (mp3, m4a, wav, ...) to Music; other files are skipped.
    With only_changed (the default) a file is sent only when fpp_compare would
    list it as missing or newer on disk; one that differs only in size is left
    alone, because xLights' own upload converts a sequence to the player's channel
    range, so the player's copy is often smaller. Files are sent as they are on
    disk: nothing is converted, so uploading a raw .fseq replaces such a converted
    copy with the full one. Large files go in blocks. The reply lists each file
    and reads FPP's file list back to confirm the sizes. dry_run=true lists what
    would be uploaded and sends nothing (that reply is not cut to 2 KB). The call
    is refused, naming it, if a file to upload is the sequence or song playing
    now, unless force=true."""
    items, conflicts, other = gather(paths)
    if not items:
        raise ToolError("No sequence or audio file found to upload" + (f" (skipped: {other[:5]})." if other else "."))

    async def report(done: int, message: str) -> None:
        nonlocal sent_bytes
        sent_bytes += done
        if ctx is not None:
            try:
                await ctx.report_progress(sent_bytes, total_bytes, message)
            except Exception:  # progress is a courtesy; the upload goes on without it
                pass

    sent_bytes = 0
    with fpp_errors():
        client = make_client(host)
        remote = {d: await _listing(client, d) for d in dict.fromkeys(i.dir for i in items)}
        clock = await read_clock(client)
        todo: list[Item] = []
        unchanged: list[str] = []
        size_only: list[str] = []
        why: dict[str, str] = {}
        for folder, files in remote.items():
            mine = [i for i in items if i.dir == folder]
            result = compare_folders({i.name: (i.size, i.mtime) for i in mine}, files, clock)
            reasons = {n: "missing on FPP" for n in result.missing_on_fpp}
            reasons.update({row[0]: row[1] for row in result.differs})
            _unfinished.difference_update(_key(client, i) for i in mine if i.name in result.same)
            cut_off = {i.name for i in mine if _key(client, i) in _unfinished}
            reasons.update({n: "an earlier upload did not finish" for n in cut_off if n not in reasons})
            size_only += [row[0] for row in result.size_differs_fpp_newer if row[0] not in cut_off]
            unchanged += result.same
            for i in mine:
                if not only_changed:
                    why[i.name] = reasons.get(i.name, "sent again (only_changed is off)")
                    todo.append(i)
                elif i.name in reasons:
                    why[i.name] = reasons[i.name]
                    todo.append(i)
        total_bytes = sum(i.size for i in todo)
        refusal = None
        if todo:
            refusal = _playing_refusal(await safety.player_status(client), [i.name for i in todo])
        if dry_run:
            return safety.dry_run_reply(
                "POST", "/api/file/{dir}/{name}", None,
                [f"upload {i.name} to {i.dir} ({i.size} bytes; {why[i.name]})" for i in todo]
                or ["nothing to upload: every file is up to date"],
                would_upload=[[i.name, i.dir, i.size, why[i.name]] for i in todo],
                unchanged=unchanged, size_differs_only=size_only, conflicts=conflicts or None,
                other_files_skipped=other or None, would_refuse=refusal if refusal and not force else None,
                blocks=f"files over {BLOCK_BYTES} bytes go in blocks", note=ASSET_NOTE,
            )
        if refusal and not force:
            raise ToolError(f"Nothing was uploaded: {refusal}")
        done: list[Item] = []
        failed: list[list[str]] = []
        untried: list[str] = []
        uploader = make_client(host)
        for n, item in enumerate(todo):
            _unfinished.add(_key(client, item))
            try:
                await _send(uploader, item, report)
                done.append(item)
            except FppError as err:
                failed.append([item.name, str(err)])
                if err.status is None and not isinstance(err, Refused):
                    untried = [i.name for i in todo[n + 1:]]  # the player is out of reach; stop
                    break
        rows: list[list[Any]] = []
        mismatched: list[str] = []
        if done:
            reader = make_client(host)
            after: dict[str, dict[str, int]] = {}
            lost = ""
            try:
                for d in dict.fromkeys(i.dir for i in done):
                    after[d] = _sizes(await _listing(reader, d))
            except FppError as err:
                lost = str(err).rstrip(".")[:200]
            for i in done:
                got = after.get(i.dir, {}).get(_nfc(i.name))
                ok = got == i.size
                if ok:
                    _unfinished.discard(_key(client, i))
                elif i.dir not in after:
                    mismatched.append(f"{i.name[:80]} (sent, but could not be confirmed: {lost})")
                else:
                    mismatched.append(f"{i.name[:80]} (FPP lists {got} bytes, sent {i.size})")
                rows.append([i.name, i.dir, i.size, "ok" if ok else "size differs on FPP"])
    out: dict[str, Any] = {"uploaded": rows, "confirmed": not mismatched and not failed,
                           "unchanged": unchanged, "size_differs_only": size_only, "note": ASSET_NOTE}
    if refusal:
        out["forced"] = True
    if conflicts:
        out["conflicts"] = conflicts
    if other:
        out["other_files_skipped"] = len(other)
    if failed or mismatched:
        problems = [f"{n[:80]}: {m.rstrip('.')[:200]}" for n, m in failed] + mismatched
        if len(problems) > PROBLEMS_SHOWN:
            problems = problems[:PROBLEMS_SHOWN] + [f"and {len(problems) - PROBLEMS_SHOWN} more"]
        not_tried = [n[:80] for n in untried[:PROBLEMS_SHOWN]] + ([f"and {len(untried) - PROBLEMS_SHOWN} more"]
                                                if len(untried) > PROBLEMS_SHOWN else [])
        partial = [i.name[:80] for i in todo if _key(client, i) in _unfinished]
        more = f" and {len(partial) - PROBLEMS_SHOWN} more" if len(partial) > PROBLEMS_SHOWN else ""
        raise ToolError(
            f"Uploaded {len(rows) - len(mismatched)} of {len(todo)} files; problems: " + "; ".join(problems)
            + (f"; not attempted: {', '.join(not_tried)}" if untried else "")
            + f". The player may hold only part of: {', '.join(partial[:PROBLEMS_SHOWN])}{more}. Check the player and "
            "call again: these are sent again and unchanged files are skipped. After a restart of this server, name "
            "them and pass only_changed=false, or they are skipped as differing only in size."
        )
    return capped_named(out, [k for k in ("unchanged", "size_differs_only", "conflicts", "uploaded") if k in out],
                        more="dry_run=true lists every file; fpp_compare shows what is on FPP")
