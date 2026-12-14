import base64
import json
import logging
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fake_fpp import FakeFpp
from fpp_mcp import auth
from fpp_mcp.client import FppClient, FppError

SECRET = "s3cret-Pa55 w0rd!"


def _one_sentence(msg: str) -> bool:
    return "\n" not in msg and msg.endswith(".") and "Traceback" not in msg


async def _status(host: str, **env: str):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fpp_mcp"],
        env={"FPP_HOST": host, "FPP_TIMEOUT": "3", "FPP_MCP_KEYCHAIN": "off", **env},
    )
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            return await session.call_tool("fpp_status", {})


async def test_no_password_on_auth_on_player(fake_fpp):
    fake_fpp.password = SECRET
    result = await _status(fake_fpp.address)
    text = result.content[0].text
    assert result.is_error and _one_sentence(text)
    assert fake_fpp.address in text and f"fpp-mcp set-password {fake_fpp.address}" in text


async def test_wrong_password_is_refused(fake_fpp):
    fake_fpp.password = SECRET
    result = await _status(fake_fpp.address, FPP_PASSWORD="not-it-123")
    text = result.content[0].text
    assert result.is_error and _one_sentence(text) and "refused the FPP password" in text
    assert "not-it-123" not in text and SECRET not in text


@pytest.mark.parametrize("user", [None, "fpp"])
async def test_right_password_works(fake_fpp, user):
    fake_fpp.password = SECRET
    env = {"FPP_PASSWORD": SECRET, **({"FPP_USER": user} if user else {})}
    result = await _status(fake_fpp.address, **env)
    assert not result.is_error
    assert json.loads(result.content[0].text)["state"] == "playing"
    assert SECRET not in result.content[0].text
    assert base64.b64encode(f"admin:{SECRET}".encode()).decode() not in result.content[0].text


async def test_password_set_on_auth_off_player_still_works(fake_fpp):
    result = await _status(fake_fpp.address, FPP_PASSWORD=SECRET)
    assert not result.is_error


async def test_password_in_no_log_record_or_error(fake_fpp, caplog):
    caplog.set_level(logging.DEBUG)
    fake_fpp.password = SECRET
    for known in (SECRET, "wrong-pw-987"):
        client = FppClient(fake_fpp.address, timeout=2, auth=("admin", known))
        try:
            await client.get_json("/api/fppd/status")
        except FppError as err:
            token = base64.b64encode(f"admin:{known}".encode()).decode()
            for text in (str(err), repr(err)):
                assert known not in text and token not in text
    assert caplog.records
    blob = "\n".join(r.getMessage() + repr(r.args) for r in caplog.records)
    for known in (SECRET, "wrong-pw-987"):
        token = base64.b64encode(f"admin:{known}".encode()).decode()
        assert known not in blob and token not in blob


def test_credentials_from_env_and_keychain(monkeypatch):
    monkeypatch.setattr(auth, "keychain_get", lambda host: "from-keychain" if host == "h" else None)
    monkeypatch.setattr(auth.sys, "platform", "darwin")
    assert auth.credentials_for("h", {}) == ("admin", "from-keychain")
    assert auth.credentials_for("other", {}) is None
    assert auth.credentials_for("h", {"FPP_PASSWORD": "e", "FPP_USER": "fpp"}, default_host="h") == ("fpp", "e")


def test_set_password_keeps_password_out_of_argv(monkeypatch):
    calls = []
    monkeypatch.delenv("FPP_MCP_KEYCHAIN")  # subprocess.run is replaced below, so no real Keychain access

    def fake_run(argv, **kw):
        calls.append((argv, kw.get("input")))

        class R:
            returncode, stderr, stdout = 0, "", ""

        return R()

    monkeypatch.setattr(auth.subprocess, "run", fake_run)
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt: SECRET)
    auth.set_password("192.0.2.10")
    argv, stdin = calls[0]
    assert not any(SECRET in a or SECRET.encode().hex() in a for a in argv)
    assert SECRET.encode().hex() in stdin


def test_set_password_refuses_unstorable_password(monkeypatch):
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt: "wörd")
    with pytest.raises(auth.KeychainError):
        auth.set_password("192.0.2.10")


async def test_password_is_never_sent_to_another_host(fake_fpp):
    other = FakeFpp()
    other.address = other.start()
    try:
        other.password = "other-pw-111"
        configured = await _status(fake_fpp.address, FPP_PASSWORD=SECRET)
        assert not configured.is_error
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "fpp_mcp"],
            env={"FPP_HOST": fake_fpp.address, "FPP_TIMEOUT": "3", "FPP_MCP_KEYCHAIN": "off",
                 "FPP_PASSWORD": SECRET},
        )
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                result = await session.call_tool("fpp_status", {"host": other.address})
        assert result.is_error and f"fpp-mcp set-password {other.address}" in result.content[0].text
        assert other.authorizations and all(a is None for a in other.authorizations)
    finally:
        other.stop()


def test_env_password_belongs_to_the_configured_host_only(monkeypatch):
    monkeypatch.setattr(auth, "keychain_get", lambda host: "kc-" + host if host == "b" else None)
    monkeypatch.setattr(auth.sys, "platform", "darwin")
    env = {"FPP_PASSWORD": "env-pw"}
    assert auth.credentials_for("a", env, default_host="a") == ("admin", "env-pw")
    assert auth.credentials_for("b", env, default_host="a") == ("admin", "kc-b")
    assert auth.credentials_for("c", env, default_host="a") is None


async def test_invalid_host_never_reaches_the_keychain(monkeypatch):
    from fpp_mcp.connect import make_client

    def boom(host):
        raise AssertionError("Keychain was consulted")

    monkeypatch.setattr(auth, "keychain_get", boom)
    monkeypatch.setattr(auth.sys, "platform", "darwin")
    with pytest.raises(FppError):
        make_client('x" -w "y')


def test_keychain_switch_off_never_runs_security(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("security was run")

    monkeypatch.setattr(auth.subprocess, "run", boom)
    monkeypatch.setattr(auth.sys, "platform", "darwin")
    assert auth.keychain_get("192.0.2.10") is None


def test_fpp_password_goes_to_no_host_when_fpp_host_is_unset(monkeypatch, tmp_path):
    from fpp_mcp.connect import make_client

    monkeypatch.setenv("FPP_PASSWORD", "env-pw")
    monkeypatch.delenv("FPP_HOST", raising=False)
    (tmp_path / "xlights_networks.xml").write_text(
        '<Networks><Controller Vendor="FPP" IP="10.9.8.7"/></Networks>')
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    client = make_client()
    assert client.host == "10.9.8.7" and client.auth is None  # the guessed host gets nothing
    monkeypatch.delenv("FPP_SHOW_DIR")
    assert make_client().auth is None  # nor does the default fpp.local
    monkeypatch.setenv("FPP_HOST", "10.9.8.7")
    assert make_client().auth == ("admin", "env-pw")
