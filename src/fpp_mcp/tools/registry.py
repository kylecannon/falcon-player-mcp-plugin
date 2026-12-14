"""Tool registry: each tool belongs to a group.

player: needs only the FPP API, so it can be served from the Pi.
local:  needs this computer's show folder.
"""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

GROUPS = ("player", "local")
# How the FPP plugin's api.php says a request may change things. Only api.php sets it, after
# checking FPP's UI password setting or the plugin's token; it never passes on a client's copy.
WRITES_HEADER = "X-FPP-Writes"
WRITES_ALLOWED = "allowed"
WRITES_REFUSED = (
    "Nothing was changed: this player has no UI password and the request carried no valid X-FPP-MCP-Token, so only "
    "read tools work; set a token on the plugin's settings page in FPP (Content Setup > FPP MCP) and send it in that header."
)
_local_args: dict[str, tuple[str, ...]] = {}
_player_docs: dict[str, str] = {}  # description when the local group is not built
_registry: dict[str, list[tuple[Callable[..., Any], dict[str, Any]]]] = {g: [] for g in GROUPS}


def tool(
    group: str,
    *,
    read_only: bool = True,
    destructive: bool = False,
    local_args: tuple[str, ...] = (),
    player_doc: str | None = None,
    **kwargs: Any,
):
    """Register a function as a tool in a group.

    `local_args` names arguments that read this machine's files; a server built
    without the local group offers the tool without them."""
    if group not in _registry:
        raise ValueError(f"unknown tool group {group!r}")

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        ann = ToolAnnotations(readOnlyHint=read_only, destructiveHint=destructive)
        _registry[group].append((fn, {"annotations": ann, **kwargs}))
        if local_args:
            _local_args[fn.__name__] = local_args
        if player_doc:
            _player_docs[fn.__name__] = player_doc
        return fn

    return deco


def tool_names(group: str) -> list[str]:
    load_all()
    return [fn.__name__ for fn, _ in _registry[group]]


def load_all() -> None:
    from fpp_mcp.tools import (  # noqa: F401  (each module registers itself)
        control, local, playlists, read, schedule, status, upload,
    )


def _without(fn: Callable[..., Any], names: tuple[str, ...]) -> Callable[..., Any]:
    """The same tool with the named arguments removed; the function always gets None for them."""

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        return await fn(*args, **{**kwargs, **dict.fromkeys(names)})

    sig = inspect.signature(fn, eval_str=True)
    params = [p for name, p in sig.parameters.items() if name not in names]
    wrapper.__signature__ = sig.replace(parameters=params)  # type: ignore[attr-defined]
    return wrapper


def _writes_allowed(context: Context[Any, Any] | None) -> bool:
    """Whether the request behind this call carries WRITES_HEADER exactly once, as api.php sends it."""
    try:
        return context is not None and context.headers.getlist(WRITES_HEADER) == [WRITES_ALLOWED]  # type: ignore[union-attr]
    except (AttributeError, ValueError):  # no HTTP request behind the call
        return False


class _GatedServer(MCPServer):
    """Runs only tools registered read_only, unless the request may change things.

    The names allowed are the read-only ones, so a tool nobody classified is refused."""

    read_only_names: frozenset[str] = frozenset()

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None) -> Any:
        if name not in self.read_only_names and not _writes_allowed(context):
            raise ToolError(WRITES_REFUSED)
        return await super().call_tool(name, arguments, context)


def build_server(groups: tuple[str, ...] = GROUPS, allow_host: bool = True, gate_writes: bool = False) -> MCPServer:
    """allow_host=False drops the per-call `host` argument from every tool; a
    server without the local group drops every argument that reads local files.
    gate_writes=True refuses every tool that is not read_only unless the HTTP
    request carries WRITES_HEADER (dry_run of a write tool counts as a write)."""
    load_all()
    server = (_GatedServer if gate_writes else MCPServer)("fpp-mcp", instructions=instructions(groups))
    if isinstance(server, _GatedServer):
        server.read_only_names = frozenset(
            fn.__name__ for g in groups for fn, opts in _registry[g] if opts["annotations"].read_only_hint is True
        )
    for g in groups:
        for fn, opts in _registry[g]:
            drop = (() if allow_host else ("host",)) + (
                () if "local" in groups else _local_args.get(fn.__name__, ())
            )
            if "local" not in groups and fn.__name__ in _player_docs:
                opts = {**opts, "description": _player_docs[fn.__name__]}
            # Replies are compact JSON text; a structured copy would send each one twice.
            server.tool(structured_output=False, **opts)(_without(fn, drop) if drop else fn)
    return server


def instructions(groups: tuple[str, ...]) -> str:
    """What the server is for, read before any tool is loaded (tool search matches on it)."""
    text = (
        "Falcon Player (FPP) tools for a Christmas or holiday light show: the player's status and health, "
        "its files, playlists (contents and length checks), schedule and what it will play, sequence "
        "(.fseq) headers, and fppd's log. Use them for any question about the light show player, its "
        "playlists or its schedule. Replies are compact JSON under 2 KB; a trimmed reply says what it "
        "left out and how to get it, and verbose=true returns FPP's own reply. Write tools build playlists "
        "from sequence names and add, move, remove, enable, copy or delete items; each takes dry_run "
        "(the exact JSON, may pass 2 KB), waits while its playlist plays unless force=true, backs up "
        "first and returns what FPP stored. So do the schedule, playback, test mode, command and restart tools; "
        "show a schedule dry_run to the user and wait for a yes."
    )
    if "local" in groups:
        text += (
            " Tools on this computer compare the xLights show folder with the player's files (what needs uploading) "
            "and the xLights controller setup with the player's outputs."
        )
    return text
