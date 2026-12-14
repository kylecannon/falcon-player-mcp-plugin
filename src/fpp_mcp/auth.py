"""FPP UI-password credentials, kept per host.

FPP 10.4 protects all of /api with Apache Basic auth; users `admin` and `fpp`
share one password. The user is FPP_USER (default admin). The password comes
from FPP_PASSWORD, else the macOS Keychain (service `fpp-mcp`, account the
host). It is never put in argv, a URL, a log line or a tool reply: the
Keychain is written through `security -i` on stdin, and the value only ever
travels inside the client's Authorization header.
"""

from __future__ import annotations

import binascii
import getpass
import os
import subprocess
import sys

SERVICE = "fpp-mcp"
DEFAULT_USER = "admin"
SECURITY = "/usr/bin/security"
# `security` exit status for "item not found"
NOT_FOUND = 44


class KeychainError(Exception):
    """A Keychain failure, as one sentence."""


def _security(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    if os.environ.get("FPP_MCP_KEYCHAIN", "").lower() == "off":
        raise KeychainError("The macOS Keychain is switched off (FPP_MCP_KEYCHAIN=off).")
    try:
        return subprocess.run(
            [SECURITY, *args], input=stdin, capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        raise KeychainError(
            "The macOS Keychain is not available here; set FPP_PASSWORD instead."
        ) from None


def keychain_get(host: str) -> str | None:
    try:
        result = _security(["find-generic-password", "-s", SERVICE, "-a", host, "-w"])
    except KeychainError:
        return None
    # Not found, locked or denied all mean "no password set".
    return result.stdout.rstrip("\n") if result.returncode == 0 else None


def keychain_set(host: str, password: str) -> None:
    # `security -i` reads commands from stdin, so the password is not in argv.
    # Hex (-X) avoids any quoting of the value.
    hexed = binascii.hexlify(password.encode()).decode()
    line = f'add-generic-password -U -s "{SERVICE}" -a "{host}" -X {hexed}\n'
    result = _security(["-i"], stdin=line)
    if result.returncode != 0 or "error" in result.stderr.lower():
        raise KeychainError(f"Could not save the password for {host} in the macOS Keychain.")


def keychain_clear(host: str) -> bool:
    result = _security(["delete-generic-password", "-s", SERVICE, "-a", host])
    if result.returncode == 0:
        return True
    if result.returncode == NOT_FOUND:
        return False
    raise KeychainError(f"Could not remove the password for {host} from the macOS Keychain.")


def credentials_for(
    host: str, env: dict[str, str] | None = None, default_host: str | None = None
) -> tuple[str, str] | None:
    """(user, password) for this host, or None when no password is set.

    FPP_PASSWORD belongs to the configured player (`default_host`, FPP_HOST)
    only; any other host gets its own Keychain entry or nothing. The host must
    already be validated: it reaches `security -a` here.
    """
    env = os.environ if env is None else env
    password = None
    if default_host is not None and host.lower() == default_host.lower():
        password = env.get("FPP_PASSWORD")
    if not password and sys.platform == "darwin":
        password = keychain_get(host)
    if not password:
        return None
    return (env.get("FPP_USER") or DEFAULT_USER, password)


def _check_host(host: str) -> None:
    from fpp_mcp.client import FppClient

    FppClient(host)  # raises FppError with one sentence for a bad address


def set_password(host: str) -> None:
    _check_host(host)
    password = getpass.getpass(f"FPP UI password for {host}: ")
    # `security` hands back non-ASCII values as hex, so only plain printable ASCII is stored.
    if not password or not password.isascii() or not password.isprintable():
        raise KeychainError(
            "The password must be printable ASCII with no line breaks, so nothing was saved."
        )
    keychain_set(host, password)
    print(f"Saved the FPP password for {host} in the macOS Keychain.")


def clear_password(host: str) -> None:
    _check_host(host)
    if keychain_clear(host):
        print(f"Removed the FPP password for {host} from the macOS Keychain.")
    else:
        print(f"No FPP password was saved for {host}.")
