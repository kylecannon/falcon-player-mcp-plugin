"""fpp_outputs against the fake FPP and an xlights_networks.xml.

The output file is FPP's config/co-universes.json, read with
GET /api/channel/output/universeOutputs (the settings key, www/config.php; a name
like "co-universes" is answered 200 "Invalid file"); universe `type` 4 is DDP.
"""

import json
import shutil
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.tools import local

FIXTURES = Path(__file__).parent / "fixtures"


def ddp(count, start=1):
    return {"channelOutputs": [{"type": "universes", "enabled": 1, "timeout": 1000, "universes": [
        {"active": 1, "address": "192.0.2.20", "description": "Megatree", "id": 1, "startChannel": start,
         "channelCount": count, "type": 4, "priority": 0, "universeCount": 1}]}]}


@pytest.fixture
def show(tmp_path, monkeypatch):
    shutil.copy(FIXTURES / "xlights_networks.xml", tmp_path / "xlights_networks.xml")
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    return tmp_path


async def test_7701_channel_ddp_output_matches_xlights(fake_fpp, show):
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", ddp(7701))
    text = await local.fpp_outputs(host=fake_fpp.address)
    assert len(text.encode()) < 2048
    out = json.loads(text)
    assert out["fpp_channels"] == 7701 and out["xlights_channels"] == 7701 and out["matches"] is True
    assert out["outputs"] == [["DDP raw", "192.0.2.20", 1, 7701]] and "difference" not in out
    assert out["xlights_controllers"] == [["Megatree Controller", "192.0.2.20", "DDP", 7701]]


async def test_mismatch_says_by_how_much(fake_fpp, show):
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", ddp(7000))
    out = json.loads(await local.fpp_outputs(host=fake_fpp.address))
    assert out["matches"] is False and out["difference"] == -701 and out["fpp_channels"] == 7000


async def test_inactive_outputs_are_ignored_and_ranges_summed(fake_fpp, show):
    doc = ddp(5000)
    doc["channelOutputs"][0]["universes"].append(
        {"active": 1, "address": "192.0.2.20", "startChannel": 5001, "channelCount": 2701, "type": 4})
    doc["channelOutputs"][0]["universes"].append(
        {"active": 0, "address": "x", "startChannel": 9000, "channelCount": 512, "type": 0})
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", doc)
    out = json.loads(await local.fpp_outputs(host=fake_fpp.address))
    assert out["fpp_channels"] == 7701 and out["fpp_last_channel"] == 7701 and out["matches"] is True


async def test_only_the_universe_outputs_key_is_requested(fake_fpp, show):
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", {**ddp(7701), "status": "OK"})
    await local.fpp_outputs(host=fake_fpp.address)
    assert [p for m, p in fake_fpp.requests if "channel/output" in p] == ["/api/channel/output/universeOutputs"]


async def test_flat_universe_types_repeat_per_universe(fake_fpp, show):
    doc = {"channelOutputs": [{"type": "universes", "enabled": 1, "universes": [
        {"active": 1, "address": "10.0.0.5", "startChannel": 1, "channelCount": 510, "universeCount": 10, "type": 1},
        {"active": 1, "address": "10.0.0.6", "startChannel": 5101, "channelCount": 600, "universeCount": 4, "type": 4},
        {"active": 1, "address": "10.0.0.7", "startChannel": 5701, "channelCount": 2000, "type": 3}]}]}
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", doc)
    out = json.loads(await local.fpp_outputs(host=fake_fpp.address))
    # type 1 repeats 510 ten times; DDP ignores universeCount; Art-Net unicast with no count is one.
    assert [r[3] for r in out["outputs"]] == [5100, 600, 2000] and out["fpp_channels"] == 7700


async def test_file_without_channel_outputs_is_no_file(fake_fpp, show):
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", {"status": "Invalid file universeOutputs"})
    with pytest.raises(ToolError, match="no universe output file"):
        await local.fpp_outputs(host=fake_fpp.address)


async def test_no_output_file_is_one_sentence(fake_fpp, show):
    with pytest.raises(ToolError, match="no universe output file"):
        await local.fpp_outputs(host=fake_fpp.address)


async def test_missing_version_is_not_reported_as_no_output_file(fake_fpp, show):
    fake_fpp.refuse = {"/api/fppd/version": 404, "/api/system/info": 404}
    with pytest.raises(ToolError, match="did not report a version"):
        await local.fpp_outputs(host=fake_fpp.address)


async def test_missing_xlights_networks(fake_fpp, tmp_path, monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", ddp(7701))
    with pytest.raises(ToolError, match="no xlights_networks.xml"):
        await local.fpp_outputs(host=fake_fpp.address)


async def test_outputs_with_ui_password(fake_fpp, show, monkeypatch):
    fake_fpp.password = "secret-pw-123"
    monkeypatch.setenv("FPP_PASSWORD", "secret-pw-123")
    monkeypatch.setenv("FPP_HOST", fake_fpp.address)
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", ddp(7701))
    assert json.loads(await local.fpp_outputs(host=fake_fpp.address))["matches"] is True
