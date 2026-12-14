# Working on the code

You need [uv](https://docs.astral.sh/uv/). From the repository:

```bash
FPP_MCP_KEYCHAIN=off uv run pytest -q
```

It takes two to three minutes. The tests start a stand-in player on your own computer (`tests/fake_fpp.py`), so they never contact a real one. `FPP_MCP_KEYCHAIN=off` keeps them away from your Mac's Keychain.

To start the server as an AI app does, with your changes:

```bash
FPP_HOST=192.168.1.50 uv run fpp-mcp
```

It waits for MCP messages on standard input, so it looks idle. To try tools by hand, use the [MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector) or any app that supports MCP.

The tests for `api.php` are skipped unless PHP, with its curl extension, is installed. `pluginInfo.json` is checked against FPP's own rules only when `FPP_PLUGIN_SCHEMA` names a copy of `pluginInfo.schema.json` from [FPP's plugin template](https://github.com/FalconChristmas/fpp-plugin-Template). That file has its own licence, so it isn't kept here. Run that check after changing `pluginInfo.json`.

## The HTTP form

`fpp-mcp serve-http` serves the player tools over HTTP instead, at `http://127.0.0.1:8765/mcp`. It is what the [FPP plugin](plugin.md) runs on the player.

It has **no sign-in of its own**, so it listens only on `127.0.0.1` and refuses requests sent by a website open in your browser. It also refuses every tool that changes something unless the request says it may, in the `X-FPP-Writes` header. On the player, the plugin's `api.php` checks FPP's password or the token and sets that header. Any other program on the same machine could set it too. It controls only the player in `FPP_HOST`, and leaves out the tools that read this computer's files.

## Where things are

| Path | What it holds |
|---|---|
| `src/fpp_mcp/client.py` | Calls to FPP's API; every failure becomes one sentence that says what to do next |
| `src/fpp_mcp/config.py`, `connect.py`, `auth.py` | Settings, which player to use, and its password |
| `src/fpp_mcp/safety.py` | Dry runs, the check for what is playing, backup copies |
| `src/fpp_mcp/tools/` | The tools; `registry.py` collects them into a server |
| `api.php`, `pluginInfo.json`, `settings.*`, `menu.inc`, `scripts/` | The FPP plugin. FPP needs these at the top of the repository |
| `docs/tools.md` | The tool list, written by `docs/make_tools.py` |

## Adding a tool

1. Write an async function in `src/fpp_mcp/tools/` and register it with `@tool("player")` or `@tool("local")`. A `local` tool reads this computer's files; a `player` tool needs only the player.
2. If it changes anything, pass `read_only=False, destructive=True`, take `dry_run`, and use `safety.py` to check what is playing and save a copy first. Read the player again afterwards and report that.
3. Keep the reply under 2 KB, so it doesn't fill the assistant's working memory. `capped` and `capped_named` in `tools/common.py` trim long lists and say what was left out.
4. Check the route, the body and the reply in FPP's source. FPP can answer HTTP 200 with a `Status` of `Error`, which is a failure.
5. Add a line for it in `docs/make_tools.py` and run `uv run python docs/make_tools.py`. A test fails until the tool list is up to date.
