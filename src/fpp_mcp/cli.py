"""Entry points: `fpp-mcp` (stdio, both groups) and `fpp-mcp serve-http` (player group)."""

from __future__ import annotations

import argparse

from fpp_mcp.tools.registry import build_server


def serve_http(host: str, port: int) -> None:
    """The FPP plugin's server: its api.php forwards requests here and says which may change things."""
    import uvicorn

    server = build_server(("player",), allow_host=False, gate_writes=True)
    app = server.streamable_http_app(json_response=True, stateless_http=True, host=host)
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="fpp-mcp")
    sub = parser.add_subparsers(dest="command")
    http = sub.add_parser("serve-http", help="serve the player tools over Streamable HTTP")
    # Loopback only: the server trusts the header api.php sets, so nothing else on the network may reach it.
    http.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1",))
    http.add_argument("--port", type=int, default=8765)
    for name, help_text in (
        ("set-password", "save the player's UI password in the macOS Keychain (prompts, no echo)"),
        ("clear-password", "remove the saved UI password for a player"),
    ):
        sub.add_parser(name, help=help_text).add_argument("host")
    args = parser.parse_args(argv)
    if args.command in ("set-password", "clear-password"):
        from fpp_mcp import auth
        from fpp_mcp.client import FppError

        try:
            (auth.set_password if args.command == "set-password" else auth.clear_password)(args.host)
        except (auth.KeychainError, FppError) as err:
            raise SystemExit(str(err)) from None
    elif args.command == "serve-http":
        serve_http(args.host, args.port)
    else:
        build_server().run("stdio")
