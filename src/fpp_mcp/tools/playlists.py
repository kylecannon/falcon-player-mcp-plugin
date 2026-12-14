"""Playlist writes: build one from sequence names, edit items, copy, delete.

Every tool follows fpp_mcp.safety: dry_run sends nothing and shows the exact
JSON; a change to the playlist that is playing waits unless force; the first
change to a playlist in this process saves a copy first; the reply is what FPP
stored, read back. FPP's /item route only appends, so an edit reads the whole
playlist, changes it, checks FPP still has what was read (FPP 10.4 has no
version or ETag) and writes the whole playlist back.
"""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.client import FppClient, FppError
from fpp_mcp.connect import make_client
from fpp_mcp.playlist import (
    LABELS,
    Spec,
    describe,
    editable,
    new_playlist,
    parse_item,
    plain_entry,
    section_key,
    sequence_entry,
    sequence_file,
    with_totals,
)
from fpp_mcp.tools.common import capped, dump, fpp_errors, path_name, seconds_text
from fpp_mcp.tools.read import PARALLEL_READS, _seq_seconds, header_media, playlist_summary
from fpp_mcp.tools.registry import tool

PROBLEMS_LIMIT = 1800  # bytes of problems a refusal lists
CHANGES_SHOWN = 5  # changes a reply lists before "and N more"; the stored rows say the rest


# ------------------------------------------------------------- resolving items


async def _names(client: FppClient, folder: str) -> list[str]:
    """File names in one FPP media folder; empty when FPP has no such folder."""
    try:
        raw = await client.get_json(f"/api/files/{folder}")
    except FppError as err:
        if err.status == 404:
            return []
        raise
    files = raw.get("files") if isinstance(raw, dict) else None
    return [str(f["name"]) for f in files or [] if isinstance(f, dict) and f.get("name") and not f.get("isDirectory")]


def _refuse(problems: list[str], next_step: str) -> ToolError:
    text = "; ".join(problems)
    if len(text.encode()) > PROBLEMS_LIMIT:
        text = text.encode()[:PROBLEMS_LIMIT].decode(errors="ignore") + "..."
    return ToolError(f"Nothing was changed: {text}. {next_step}")


def _maybe(names: list[str]) -> str:
    return f" (on FPP: {', '.join(repr(n) for n in names)})" if names else " (nothing like it on FPP)"


async def resolve(client: FppClient, items: list[Any]) -> list[dict[str, Any]]:
    """Playlist items for `items`, each sequence with the media its own header
    names and its length (frames times step). Stops, listing candidates, when a
    sequence, media file or script is not on FPP; a name is never guessed."""
    if not isinstance(items, list) or not items:
        raise ToolError("Give at least one item.")
    specs = [parse_item(x) for x in items]
    problems: list[str] = []
    seqs = [s for s in specs if s.kind == "sequence"]
    if seqs:
        on_fpp = await _names(client, "Sequences")
        for s in seqs:
            if s.name not in on_fpp:
                problems.append(f"sequence {s.name!r} is not on FPP{_maybe(safety.candidates(s.name, on_fpp))}")
    scripts = [s for s in specs if s.kind == "script"]
    if scripts:
        on_fpp = await _names(client, "Scripts")
        for s in scripts:
            if s.name not in on_fpp:
                problems.append(f"script {s.name!r} is not on FPP{_maybe(safety.candidates(s.name, on_fpp))}")
    if problems:
        raise _refuse(problems, "Use the names FPP has (fpp_files lists them).")

    gate = asyncio.Semaphore(PARALLEL_READS)

    async def meta(name: str) -> Any:
        async with gate:
            try:
                return await client.get_json(f"/api/sequence/{path_name(name, 'sequence')}/meta")
            except FppError as err:
                return err

    unique = sorted({s.name for s in seqs})
    metas = dict(zip(unique, await asyncio.gather(*(meta(n) for n in unique))))
    media: list[str] | None = None
    entries: list[dict[str, Any]] = []
    for s in specs:
        if s.kind != "sequence":
            entries.append(plain_entry(s))
            continue
        m = metas[s.name]
        seconds = _seq_seconds(m) if isinstance(m, dict) else None
        if seconds is None:
            why = str(m) if isinstance(m, FppError) else "FPP could not read its header"
            problems.append(f"{s.name}: length unknown ({why[:80]})")
            continue
        _, header_file, binary = header_media(m)
        chosen = s.media or header_file
        if chosen:
            if media is None:
                media = await _names(client, "Music") + await _names(client, "Videos")
            if chosen not in media:
                # The title after any "Artist - " in the file or sequence name first, then the whole name.
                like = [c for want in (chosen.rsplit(" - ", 1)[-1], s.name.rsplit(" - ", 1)[-1], chosen)
                        for c in safety.candidates(want, media)]
                whose = "the media given" if s.media else "its header's media"
                problems.append(f"{s.name}: {whose} {chosen!r} is not on FPP{_maybe(list(dict.fromkeys(like))[:5])}")
                continue
        elif binary:
            problems.append(f"{s.name}: its media header holds binary data, so its media file is unknown")
            continue
        entries.append(sequence_entry(s.name, chosen, round(seconds, 3)))
    if problems:
        raise _refuse(
            problems,
            "To use a media file FPP has, give the item as {sequence: name, media: file}; "
            "or upload the missing file first.",
        )
    return entries


# ------------------------------------------------------------- the write path


async def _read(client: FppClient, path: str) -> dict[str, Any] | None:
    """The stored playlist, or None when FPP has none by that name."""
    try:
        raw = await client.get_json(path)
    except FppError as err:
        if err.status == 404:
            return None
        raise
    if not isinstance(raw, dict):
        raise ToolError(f"FPP at {client.host} returned an unexpected playlist; check the player's version.")
    return raw


Edit = Callable[[dict[str, Any] | None], Awaitable[tuple[dict[str, Any], list[str]]]]


async def write_playlist(
    name: str, edit: Edit, *, action: str, host: str | None, dry_run: bool, force: bool,
    must_exist: bool = True, playing_matters: bool = True,
) -> str:
    """Read `name`, let `edit` build the new playlist, then write it safely.

    `edit` gets the stored playlist (None when there is none) and returns the
    whole playlist to send and a list of the changes in words."""
    path = f"/api/playlist/{path_name(name, 'playlist')}"
    with fpp_errors():
        client = make_client(host)
        before = await _read(client, path)
        if before is None and must_exist:
            raise ToolError(f"FPP at {client.host} has no playlist named {name!r}; list them with fpp_playlists.")
        status = await safety.player_status(client) if playing_matters and before is not None else None
        body, changes = await edit(editable(before) if before is not None else None)
        body["name"] = name
        with_totals(body)
        refusal = safety.playing_refusal(status, name, action, before) if status else None
        if dry_run:
            return safety.dry_run_reply(
                "POST", path, body, changes,
                would_refuse=refusal if refusal and not force else None,
                backup=None if before is None else "a copy is saved before the first real change in this run",
            )
        if refusal and not force:
            raise ToolError(f"Nothing was changed: {refusal}")
        writer = make_client(host)  # a fresh time budget for the write and the read-back
        now = await _read(writer, path)
        if not safety.same_playlist(before, now):
            raise ToolError(
                f"Nothing was changed: {name!r} on FPP changed since it was read (someone or something else "
                "saved it meanwhile). Read it again with fpp_playlist_get and repeat the change."
            )
        backup = _backup(writer.host, name, before)
        _check_reply(await writer.post_json(path, body), writer.host, f"save {name!r}", backup)
        stored = await _read(writer, path)
    if stored is None:
        raise ToolError(f"FPP at {writer.host} accepted {name!r} but has no playlist by that name on reading it back; "
                        "check the player's log.")
    return _stored_reply(stored, name, changes, backup, body, forced=bool(refusal))


def _backup(host: str, name: str, content: Any) -> str:
    try:
        return safety.save_backup(host, "playlist", name, content)
    except OSError as err:
        raise ToolError(
            f"Nothing was changed: the backup copy of {name!r} could not be saved ({err}); "
            f"check {safety.backup_root()} can be written, or set FPP_SHOW_DIR or {safety.DATA_DIR_ENV}."
        ) from None


def _check_reply(reply: Any, host: str, what: str, backup: str) -> None:
    """FPP answers some failed playlist writes with HTTP 200 and Status "Error"
    (www/api/controllers/playlist.php: a file it could not write, a playlist that
    is not there to delete); treat those as the errors they are."""
    if isinstance(reply, dict) and str(reply.get("Status", "")).lower() == "error":
        why = str(reply.get("Message") or "no reason given").rstrip(". ")
        raise ToolError(f"FPP at {host} did not {what}: {why}. Backup: {backup}.")


CHANGE_LINE_CHARS = 120  # a change line names a sequence and its media; long names are cut
CHANGES_BYTES = 600  # what the change lines may use, so the stored rows keep room under the limit


def _changes(changes: list[str]) -> list[str]:
    """At most CHANGES_SHOWN changes in at most CHANGES_BYTES, and how many more,
    so a long add, or one with long names, leaves room for the stored rows."""
    shown: list[str] = []
    used = 0
    for line in changes:
        if len(line) > CHANGE_LINE_CHARS:
            line = line[: CHANGE_LINE_CHARS - 1] + "…"
        size = len(line.encode())
        if len(shown) >= CHANGES_SHOWN or used + size > CHANGES_BYTES:
            break
        shown.append(line)
        used += size
    if len(shown) < len(changes):
        shown.append(f"and {len(changes) - len(shown)} more; fpp_playlist_get lists every item")
    return shown


def _stored_reply(stored: dict[str, Any], name: str, changes: list[str], backup: str,
                  sent: dict[str, Any] | None, forced: bool = False) -> str:
    summary, lists = playlist_summary(stored, name)
    out: dict[str, Any] = {"saved": name, "changes": _changes(changes), "backup": backup}
    if forced:
        out["forced"] = "changed while it was playing (force=true)"
    if sent is not None and not safety.same_playlist(stored, sent):
        out["note"] = "FPP stored something other than what was sent; the rows below are what it stored"
    out["stored"] = summary
    return capped(out, lists, more="fpp_playlist_get(verbose=true) returns the whole stored playlist")


def _items(playlist: dict[str, Any], section: str) -> tuple[str, list[dict[str, Any]]]:
    key = section_key(section)
    return key, playlist[key]


def _index(items: list[Any], index: int, section_key_: str, *, end: bool = False) -> int:
    """A 1-based item number checked against the section; returns the 0-based index."""
    top = len(items) + (1 if end else 0)
    if not isinstance(index, int) or isinstance(index, bool) or not 1 <= index <= top:
        where = LABELS[section_key_]
        raise ToolError(
            f"Item {index!r} is not in {where}, which has {len(items)} item(s); items are numbered from 1 "
            f"as fpp_playlist_get shows them" + (f", and {top} adds at the end." if end else ".")
        )
    return index - 1


# ------------------------------------------------------------- tools

_WRITE = {"read_only": False, "destructive": True}
_SAFETY_DOC = (
    " dry_run=true sends nothing and returns the exact JSON that would be sent (that reply is not cut to "
    "2 KB). A change to the playlist that is playing is refused, naming it and until when, unless "
    "force=true. The first change to a playlist in this run saves a copy under the show folder's "
    "FPP backups/<date>/ first, and the reply says where. The reply is what FPP stored, read back."
)


def _safety_doc(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Add the safety rules to a write tool's description (read when the server is built)."""
    fn.__doc__ = (fn.__doc__ or "") + _SAFETY_DOC
    return fn


@tool("player", title="FPP playlist save", **_WRITE)
@_safety_doc
async def fpp_playlist_save(
    name: str,
    main: list[str | dict[str, Any]],
    lead_in: list[str | dict[str, Any]] | None = None,
    lead_out: list[str | dict[str, Any]] | None = None,
    repeat: bool = False,
    random: bool = False,
    desc: str = "",
    dry_run: bool = False,
    force: bool = False,
    host: str | None = None,
) -> str:
    """Create or replace a whole playlist from plain sequence names (.fseq may be
    left off). Each sequence's media file and length come from its own header on
    FPP, never from its name; a sequence without media plays as sequence only.
    Items may also be {pause: seconds}, {script: name, args?}, {command: name,
    args?}, or {sequence: name, media: file} to choose a media file FPP has. If any
    sequence, media file or script is missing on FPP, nothing is saved and the
    reply lists what FPP has that is close."""

    async def build(before: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
        sections = {"mainPlaylist": main, "leadIn": lead_in or [], "leadOut": lead_out or []}
        reader = make_client(host)  # its own time budget for the header reads
        resolved = {k: await resolve(reader, v) if v else [] for k, v in sections.items()}
        body = new_playlist(name, resolved, repeat=repeat, random=random, desc=desc)
        info = body["playlistInfo"]
        what = "replaced" if before is not None else "created"
        old = f" (had {len([e for k in ('leadIn', 'mainPlaylist', 'leadOut') for e in before.get(k) or []])} items)" if before else ""
        return body, [f"{what}{old}: {info['total_items']} items, {seconds_text(info['total_duration'])}"]

    if not isinstance(main, list) or not main:
        raise ToolError("Give `main`, a list of at least one sequence name.")
    return await write_playlist(name, build, action="replacing it", host=host, dry_run=dry_run, force=force,
                                must_exist=False)


@tool("player", title="FPP playlist add", **_WRITE)
@_safety_doc
async def fpp_playlist_add(
    name: str,
    items: list[str | dict[str, Any]],
    section: str = "main",
    position: int | None = None,
    dry_run: bool = False,
    force: bool = False,
    host: str | None = None,
) -> str:
    """Add items to one section (main, lead_in or lead_out) of a playlist: at the end,
    or at `position`, numbered from 1 as fpp_playlist_get shows them (position 2
    makes the first new item number 2). Items are sequence names (media and length
    from each header), {pause: seconds}, {script: name, args?}, {command: name,
    args?} or {sequence: name, media: file}; a missing file stops the add and the
    reply lists what FPP has."""

    async def add(before: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
        assert before is not None
        key, current = _items(before, section)
        at = len(current) if position is None else _index(current, position, key, end=True)
        new = await resolve(make_client(host), items)
        current[at:at] = new
        return before, [f"{LABELS[key]} #{at + i + 1}: added {describe(e)}" for i, e in enumerate(new)]

    return await write_playlist(name, add, action="adding to it", host=host, dry_run=dry_run, force=force)


@tool("player", title="FPP playlist remove", **_WRITE)
@_safety_doc
async def fpp_playlist_remove(
    name: str,
    section: str = "main",
    index: int | None = None,
    sequence: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    host: str | None = None,
) -> str:
    """Remove one item from a section (main, lead_in or lead_out): give `index`,
    numbered from 1 as fpp_playlist_get shows them, or `sequence`, a sequence name
    that appears once in that section."""
    if (index is None) == (sequence is None):
        raise ToolError("Give index or sequence, one of them.")

    async def remove(before: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
        assert before is not None
        key, current = _items(before, section)
        at = _index(current, index, key) if index is not None else _find(current, sequence or "", key)
        gone = current.pop(at)
        return before, [f"{LABELS[key]} #{at + 1}: removed {describe(gone)}"]

    return await write_playlist(name, remove, action="removing from it", host=host, dry_run=dry_run, force=force)


def _find(items: list[dict[str, Any]], sequence: str, key: str) -> int:
    wanted = {sequence.strip(), sequence_file(sequence)}
    hits = [i for i, e in enumerate(items) if isinstance(e, dict) and e.get("sequenceName") in wanted]
    if not hits:
        raise ToolError(f"{sequence!r} is not in {LABELS[key]}; fpp_playlist_get shows what is.")
    if len(hits) > 1:
        raise ToolError(
            f"{sequence!r} is in {LABELS[key]} {len(hits)} times, as items "
            f"{', '.join(str(i + 1) for i in hits)}; give index to say which."
        )
    return hits[0]


@tool("player", title="FPP playlist move", **_WRITE)
@_safety_doc
async def fpp_playlist_move(
    name: str,
    section: str,
    index: int,
    to: int,
    dry_run: bool = False,
    force: bool = False,
    host: str | None = None,
) -> str:
    """Move the item numbered `index` in a section (main, lead_in or lead_out) so it
    becomes item number `to`; both are numbered from 1 as fpp_playlist_get shows
    them. The other items keep their order."""

    async def move(before: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
        assert before is not None
        key, current = _items(before, section)
        src, dst = _index(current, index, key), _index(current, to, key)
        item = current.pop(src)
        current.insert(dst, item)
        return before, [f"{LABELS[key]}: moved {describe(item)} from #{src + 1} to #{dst + 1}"]

    return await write_playlist(name, move, action="moving its items", host=host, dry_run=dry_run, force=force)


@tool("player", title="FPP playlist item", **_WRITE)
@_safety_doc
async def fpp_playlist_set_item(
    name: str,
    section: str,
    index: int,
    enabled: bool | None = None,
    play_once: bool | None = None,
    dry_run: bool = False,
    force: bool = False,
    host: str | None = None,
) -> str:
    """Turn one item on or off (`enabled`), or set its `play_once` flag (FPP's
    playOnce). FPP 10.4 stores playOnce but its player does not act on it: the item
    still plays on every pass. `index` is numbered from 1 in the section (main,
    lead_in or lead_out) as fpp_playlist_get shows it."""
    if enabled is None and play_once is None:
        raise ToolError("Give enabled, play_once or both.")

    async def set_item(before: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
        assert before is not None
        key, current = _items(before, section)
        at = _index(current, index, key)
        entry = current[at]
        changes = []
        for field, value in (("enabled", enabled), ("playOnce", play_once)):
            if value is not None:
                changes.append(f"{LABELS[key]} #{at + 1} {describe(entry)}: {field} {entry.get(field)} -> {int(value)}")
                entry[field] = int(value)
        return before, changes

    return await write_playlist(name, set_item, action="changing its items", host=host, dry_run=dry_run, force=force)


@tool("player", title="FPP playlist copy", **_WRITE)
async def fpp_playlist_copy(
    name: str, new_name: str, dry_run: bool = False, host: str | None = None
) -> str:
    """Copy a playlist to a new name. Refuses if `new_name` exists already; delete
    it first or choose another name. dry_run=true sends nothing and returns the
    exact JSON that would be sent. The reply is what FPP stored, read back."""
    source = f"/api/playlist/{path_name(name, 'playlist')}"
    with fpp_errors():
        original = await _read(make_client(host), source)
    if original is None:
        raise ToolError(f"FPP has no playlist named {name!r}; list them with fpp_playlists.")

    async def copy(before: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
        if before is not None:
            raise ToolError(f"Nothing was changed: a playlist named {new_name!r} exists already; "
                            "delete it first or choose another name.")
        body = editable(original)
        return body, [f"copied {name!r} to {new_name!r}"]

    return await write_playlist(new_name, copy, action="copying", host=host, dry_run=dry_run, force=False,
                                must_exist=False, playing_matters=False)


@tool("player", title="FPP playlist delete", **_WRITE)
async def fpp_playlist_delete(
    name: str, dry_run: bool = False, force: bool = False, host: str | None = None
) -> str:
    """Delete a playlist. Refused while it plays unless force=true. The first change
    to it in this run saves a copy under FPP backups/<date>/ first, and the reply
    says where. dry_run=true sends nothing and says what would go. The reply comes
    from reading FPP again after the delete."""
    path = f"/api/playlist/{path_name(name, 'playlist')}"
    with fpp_errors():
        client = make_client(host)
        before = await _read(client, path)
        if before is None:
            raise ToolError(f"FPP at {client.host} has no playlist named {name!r}; list them with fpp_playlists.")
        info = before.get("playlistInfo") if isinstance(before.get("playlistInfo"), dict) else {}
        changes = [f"deleted {name!r} ({info.get('total_items', '?')} items, {seconds_text(info.get('total_duration')) or '?'})"]
        refusal = safety.playing_refusal(await safety.player_status(client), name, "deleting it", before)
        if dry_run:
            return safety.dry_run_reply("DELETE", path, None, changes,
                                        would_refuse=refusal if refusal and not force else None)
        if refusal and not force:
            raise ToolError(f"Nothing was changed: {refusal}")
        writer = make_client(host)
        backup = _backup(writer.host, name, before)
        _check_reply(await writer.delete(path), writer.host, f"delete {name!r}", backup)
        after = await _read(writer, path)
    if after is not None:
        raise ToolError(f"FPP at {writer.host} still has {name!r} after the delete; check the player's log.")
    out: dict[str, Any] = {"deleted": name, "changes": changes, "backup": backup, "stored": "FPP has no playlist by that name now"}
    if refusal:
        out["forced"] = "deleted while it was playing (force=true)"
    return dump(out)
