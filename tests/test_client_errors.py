import socket
import time

import pytest

from fpp_mcp.client import FppClient, FppError


def _one_sentence(msg: str) -> bool:
    return "\n" not in msg and msg.endswith(".") and msg.count(". ") == 0 and "Traceback" not in msg


async def test_timeout_is_one_sentence_within_timeout(fake_fpp):
    fake_fpp.hang_seconds = 5
    client = FppClient(fake_fpp.address, timeout=0.5)
    start = time.monotonic()
    with pytest.raises(FppError) as exc:
        await client.get_json("/api/fppd/status")
    assert time.monotonic() - start < 2
    msg = str(exc.value)
    assert _one_sentence(msg) and "did not answer" in msg and "FPP_TIMEOUT" in msg


async def test_unreachable_host_is_one_sentence():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = FppClient(f"127.0.0.1:{port}", timeout=1)
    with pytest.raises(FppError) as exc:
        await client.get_json("/api/fppd/status")
    msg = str(exc.value)
    assert _one_sentence(msg) and "Could not reach FPP" in msg


async def test_http_error_names_status_and_next_step(fake_fpp):
    client = FppClient(fake_fpp.address, timeout=2)
    with pytest.raises(FppError) as exc:
        await client.get_json("/api/nothing/here")
    msg = str(exc.value)
    assert "HTTP 404" in msg and _one_sentence(msg)


BAD_HOSTS = [
    "evil@x", "x/../", "http://a/b?", "10.0.0.9:22/a#", "a b", "x:99999", "", "a:1:2", "[::1]",
    "0177.0.0.1", "192.0.02.10", "x:\u0668\u0660", "xn--zz", "XN--zz", "xn--zz.local:80", "xn--",
]


@pytest.mark.parametrize("host", BAD_HOSTS)
def test_client_rejects_bad_hosts(host):
    with pytest.raises(FppError) as exc:
        FppClient(host)
    assert _one_sentence(str(exc.value))


@pytest.mark.parametrize("path", ["/etc/passwd", "/api/../x", "/api/a?b=1", "/api/a#x", "http://x/api/a"])
async def test_client_rejects_non_api_paths(path, fake_fpp):
    with pytest.raises(FppError):
        await FppClient(fake_fpp.address).get_json(path)
    assert fake_fpp.requests == []


async def test_redirects_are_not_followed(fake_fpp):
    fake_fpp.redirect_to = "http://127.0.0.1:9/api/x"
    with pytest.raises(FppError):
        await FppClient(fake_fpp.address, timeout=2).get_json("/api/fppd/status")


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "soon"])
def test_unusable_timeout_falls_back_to_default(value):
    from fpp_mcp.config import DEFAULT_TIMEOUT, Settings

    assert Settings.from_env({"FPP_TIMEOUT": value}).timeout == DEFAULT_TIMEOUT


# -- fixes from the whole-repo review

@pytest.mark.parametrize("status", [404, 502, 503, 504])
async def test_version_check_falls_back_to_system_info_when_the_fppd_route_fails(fake_fpp, status):
    fake_fpp.refuse = {"/api/fppd/version": status}
    client = FppClient(fake_fpp.address)
    assert (await client.get_json("/api/system/info"))
    assert ("GET", "/api/system/info") in fake_fpp.requests


async def test_version_check_does_not_fall_back_on_a_refused_password(fake_fpp):
    fake_fpp.password = "pw"
    client = FppClient(fake_fpp.address)
    with pytest.raises(FppError, match="UI password"):
        await client.get_json("/api/system/info")
    assert fake_fpp.requests == [("GET", "/api/fppd/version")]


async def test_the_client_ignores_proxy_settings_in_the_environment(fake_fpp, monkeypatch):
    from fake_fpp import FakeFpp

    proxy = FakeFpp()
    proxy_address = proxy.start()
    try:
        for var in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(var, f"http://{proxy_address}")
        for var in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(var, raising=False)
        client = FppClient(fake_fpp.address, auth=("admin", "pw"))
        fake_fpp.password = "pw"
        assert await client.get_json("/api/fppd/version")
        assert proxy.requests == [] and proxy.authorizations == []
        assert fake_fpp.requests
    finally:
        proxy.stop()
