"""The FPP plugin's files: pluginInfo.json against FPP's schema, and the things that must agree across them."""

import json
import os
import re
import tomllib
from pathlib import Path

import jsonschema
import pytest

from fpp_mcp.tools.registry import WRITES_ALLOWED, WRITES_HEADER

ROOT = Path(__file__).parent.parent
INFO = json.loads((ROOT / "pluginInfo.json").read_text())
API = (ROOT / "api.php").read_text()


@pytest.mark.skipif("FPP_PLUGIN_SCHEMA" not in os.environ, reason="FPP_PLUGIN_SCHEMA names no copy of FPP's schema")
def test_plugin_info_follows_fpps_schema():
    # pluginInfo.schema.json from FalconChristmas/fpp-plugin-Template, which has its own licence.
    schema = json.loads(Path(os.environ["FPP_PLUGIN_SCHEMA"]).read_text())
    jsonschema.Draft202012Validator(schema).validate(INFO)


def test_privacy_says_what_the_plugin_can_do():
    privacy = INFO["privacy"]
    assert "TEMPLATE" not in json.dumps(privacy)
    assert privacy["remoteAccess"] == "none" and privacy["sends"] == []
    assert len(privacy["summary"]) <= 200
    assert all(len(c["what"]) <= 150 for c in privacy["systemChanges"])
    for power in ("start and stop shows", "playlists", "schedule", "reboot"):
        assert power in privacy["other"]


def test_packages_are_private_and_pinned_as_in_pyproject():
    assert "dependencies" not in INFO  # FPP would install them into the system Python
    pins = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    [packages] = re.findall(r'^PACKAGES="(.+)"$', (ROOT / "scripts/fpp_install.sh").read_text(), re.M)
    assert packages.split() == pins


def test_api_php_and_the_server_agree():
    assert f"'{WRITES_HEADER}: ' . ($mayWrite ? '{WRITES_ALLOWED}'" in API
    assert not WRITES_HEADER.upper().startswith("MCP-")  # those are passed on from the client
    [port] = re.findall(r"http://127\.0\.0\.1:(\d+)/mcp", API)
    assert f"--host 127.0.0.1 --port {port}" in (ROOT / "scripts/postStart.sh").read_text()


def test_api_php_declares_only_functions_with_its_own_prefix():
    """FPP loads it on every API request, into one namespace with FPP and every other plugin."""
    names = re.findall(r"^function (\w+)", API, re.M)
    assert names[0] == "getEndpointsfppmcp"
    assert all(n.startswith("fppmcp") for n in names[1:])


def test_the_token_is_one_password_setting():
    settings = json.loads((ROOT / "settings.json").read_text())
    token = settings["settings"]["McpToken"]
    assert token["type"] == "password"
    assert settings["settingGroups"]["fppMcp"]["settings"] == ["McpToken"]
    assert "'McpToken', 'fpp-mcp'" in API and INFO["repoName"] == "fpp-mcp"
    for text, good in (("", True), ("a" * 16, True), ("a" * 15, False), ('a"' * 10, False), ("a" * 65, False)):
        assert bool(re.search(token["regex"], text)) is good


def test_the_servers_check_on_other_websites_still_sees_the_origin():
    assert "$server['HTTP_ORIGIN']" in API and "'Origin: '" in API


def test_the_addresses_are_real_ones():
    assert INFO["srcURL"] == INFO["homeURL"] + ".git" and INFO["bugURL"] == INFO["homeURL"] + "/issues"
    assert "not-published" not in json.dumps(INFO)
