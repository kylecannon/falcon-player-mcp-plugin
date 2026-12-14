"""Async HTTP client for FPP's REST API.

Generic verbs only, so tools are added without editing this file. Every
failure becomes an FppError whose message is one sentence: what failed, the
HTTP status when there is one, and the next step.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx

MIN_MAJOR_VERSION = 8
HOST_PATTERN = re.compile(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?")


class FppError(Exception):
    """A failure to show the user as one sentence."""

    def __init__(self, message: str = "", status: int | None = None):
        super().__init__(message)
        self.status = status


class FppClient:
    def __init__(self, host: str, timeout: float = 10.0, auth: tuple[str, str] | None = None):
        bad_host = FppError(
            "The FPP address must be a host name or IPv4 address with an optional port, "
            "such as 192.168.1.50 or fpp.local:80; fix FPP_HOST or the host argument."
        )
        match = HOST_PATTERN.fullmatch(host or "")
        port = int(host.rsplit(":", 1)[1]) if match and ":" in host else None
        if not match or (port is not None and not 0 < port < 65536):
            raise bad_host
        try:
            # httpx refuses some addresses the pattern lets through, such as IPv4
            # octets with leading zeros; refuse them here, as one sentence.
            # Reading .host makes httpx decode the name now (IDNA), so names like
            # "xn--zz" fail here rather than inside a request.
            httpx.URL(scheme="http", host=host.split(":")[0], port=port, path="/api/").host
        except (httpx.InvalidURL, UnicodeError):
            raise bad_host from None
        self.host = host
        self.timeout = timeout
        self.auth = auth
        self._hostname = host.split(":")[0]
        self._port = port
        self._version_checked = False
        self._deadline: float | None = None

    def new_budget(self, seconds: float) -> None:
        """Start a fresh time budget of `seconds` for the next request; an upload
        block needs its own, longer than a read's."""
        self.timeout = seconds
        self._deadline = None

    def _url(self, path: str) -> httpx.URL:
        if (
            not path.startswith("/api/")
            or any(c in path for c in "?#\\")
            or any(ord(c) < 33 for c in path)
            or ".." in path.split("/")
        ):
            raise FppError(
                f"Refusing to call {path!r}: only plain FPP /api/ paths are allowed; "
                "this is a bug in the tool, so report it."
            )
        return httpx.URL(scheme="http", host=self._hostname, port=self._port, path=path)

    def _timeout_error(self, method: str, path: str) -> FppError:
        return FppError(
            f"FPP at {self.host} did not answer {method} {path} within {self.timeout:g} s; "
            "check the player is powered and on the network, or raise FPP_TIMEOUT."
        )

    async def _request(
        self, method: str, path: str, *, check_version: bool = True, **kwargs: Any
    ) -> httpx.Response:
        # One budget of `timeout` seconds covers everything this client does,
        # the version check and every request after it.
        url = self._url(path)
        if self._deadline is None:
            self._deadline = time.monotonic() + self.timeout
        if check_version and not self._version_checked:
            await self._check_version()
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise self._timeout_error(method, path)
        try:
            async with asyncio.timeout(remaining):
                async with httpx.AsyncClient(
                    timeout=remaining, auth=self.auth, follow_redirects=False, trust_env=False
                ) as http:
                    resp = await http.request(method, url, **kwargs)
        except (TimeoutError, httpx.TimeoutException):
            raise self._timeout_error(method, path) from None
        except (httpx.TransportError, httpx.InvalidURL, UnicodeError):
            raise FppError(
                f"Could not reach FPP at {self.host} for {method} {path}; "
                "check the address (FPP_HOST) and that the player is on the network."
            ) from None
        if resp.status_code >= 400 or 300 <= resp.status_code < 400:
            raise FppError(self._status_message(method, path, resp.status_code), resp.status_code)
        return resp

    def _status_message(self, method: str, path: str, status: int) -> str:
        if status == 401:
            if self.auth:
                return (
                    f"The player at {self.host} refused the FPP password; "
                    f"check FPP_PASSWORD, or run fpp-mcp set-password {self.host}."
                )
            return (
                f"The player at {self.host} has a UI password. "
                f"Run fpp-mcp set-password {self.host}."
            )
        if status == 404:
            return (
                f"FPP at {self.host} has no {path} (HTTP 404); "
                "check the name or path, or that the player runs FPP 8 or later."
            )
        return (
            f"FPP at {self.host} answered {method} {path} with HTTP {status}; "
            "check the player's log and try again."
        )

    @staticmethod
    def _json(resp: httpx.Response, method: str, path: str, host: str) -> Any:
        try:
            return resp.json()
        except ValueError:
            raise FppError(
                f"FPP at {host} answered {method} {path} with something that is not JSON "
                f"(HTTP {resp.status_code}); check the path and the player's version."
            ) from None

    async def _check_version(self) -> None:
        """Refuse politely below FPP 8. Tries /api/fppd/version, then /api/system/info."""
        info: Any = None
        for path in ("/api/fppd/version", "/api/system/info"):
            try:
                resp = await self._request("GET", path, check_version=False)
            except FppError as err:
                # With fppd stopped Apache answers 502/503/504 for the fppd
                # routes; only a refused password ends the check here.
                if err.status == 401 or (path == "/api/system/info" and err.status != 404):
                    raise
                continue
            info = self._json(resp, "GET", path, self.host)
            break
        if not isinstance(info, dict):
            raise FppError(
                f"FPP at {self.host} did not report a version (HTTP 404); "
                "check this is a Falcon Player running FPP 8 or later."
            )
        major = info.get("majorVersion")
        if major is None:
            text = str(info.get("version") or info.get("Version") or "")
            try:
                major = int(text.split(".")[0].lstrip("vV"))
            except ValueError:
                major = None
        if major is not None and int(major) < MIN_MAJOR_VERSION:
            raise FppError(
                f"FPP at {self.host} is version {major}, and this server needs FPP "
                f"{MIN_MAJOR_VERSION} or later; upgrade the player first."
            )
        self._version_checked = True

    async def get_json(self, path: str, **kwargs: Any) -> Any:
        resp = await self._request("GET", path, **kwargs)
        return self._json(resp, "GET", path, self.host)

    async def get_text(self, path: str, **kwargs: Any) -> str:
        """GET a plain-text reply, such as a log file."""
        return (await self._request("GET", path, **kwargs)).text

    async def post_json(self, path: str, body: Any = None, **kwargs: Any) -> Any:
        resp = await self._request("POST", path, json=body, **kwargs)
        return self._json(resp, "POST", path, self.host) if resp.content else None

    async def post_bytes(
        self, path: str, data: bytes, content_type: str = "application/octet-stream", **kwargs: Any
    ) -> Any:
        headers = {"Content-Type": content_type, **kwargs.pop("headers", {})}
        resp = await self._request("POST", path, content=data, headers=headers, **kwargs)
        try:
            return resp.json()
        except ValueError:
            return resp.text

    async def delete(self, path: str, **kwargs: Any) -> Any:
        resp = await self._request("DELETE", path, **kwargs)
        try:
            return resp.json()
        except ValueError:
            return resp.text
