"""One way to build an FPP client, so every tool authenticates the same way."""

from __future__ import annotations

from fpp_mcp.auth import credentials_for
from fpp_mcp.client import FppClient
from fpp_mcp.config import Settings


def make_client(host: str | None = None) -> FppClient:
    """Client for `host` (default FPP_HOST): validated first, then given the
    credentials saved for that host. Raises FppError for a bad address."""
    s = Settings.from_env()
    target = host or s.host
    client = FppClient(target, s.timeout)  # validates the host before any Keychain lookup
    client.auth = credentials_for(target, default_host=s.host if s.host_explicit else None)
    return client
