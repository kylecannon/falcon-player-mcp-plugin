"""Schedule writes against the fake FPP.

FPP 10.4: POST /api/schedule stores the JSON array as sent (www/api/controllers/
schedule.php SaveSchedule) and POST /api/schedule/reload makes fppd read it
(ReloadSchedule; HTTP 503 and Status "Error" when fppd does not answer). The fake
keeps the schedule and expands it into the day-by-day range fppd would answer, so
the preview after a write is the preview of what was written.
"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp import safety
from fpp_mcp.tools import common
from fpp_mcp.tools.read import fpp_schedule_preview
from fpp_mcp.tools.registry import _registry, load_all
from fpp_mcp.tools.schedule import fpp_schedule_entry_add, fpp_schedule_entry_remove, fpp_schedule_set
from playlist_stock import NOW, idle, stock

EST = timezone(timedelta(hours=-5))
UPBEAT = {"enabled": 1, "playlist": "Upbeat Christmas", "day": 7, "startTime": "16:43:00", "startTimeOffset": 0,
          "endTime": "23:00:00", "endTimeOffset": 0, "repeat": 1, "startDate": "2026-12-01", "startDateOffset": 0,
          "endDate": "2026-12-31", "endDateOffset": 0, "stopType": 2}
FINALE = {"playlist": "Grand Finale", "start": "18:00", "end": "21:00", "start_date": "2026-12-12",
          "end_date": "2026-12-13"}


@pytest.fixture(autouse=True)
def show(monkeypatch, tmp_path):
    folder = tmp_path / "show"
    folder.mkdir()
    monkeypatch.setenv("FPP_SHOW_DIR", str(folder))
    monkeypatch.setattr(common, "local_now", lambda: NOW)
    safety.forget_backups()
    yield folder
    safety.forget_backups()


def expand(entries):
    """fppd's schedule/range for the seven days from NOW: one item per entry per date it covers."""
    first = int(NOW.timestamp())
    items = []
    for priority, e in enumerate(entries):
        if not e.get("enabled") or e.get("day") != 7:
            continue
        for n in range(-1, 9):
            d = (NOW + timedelta(days=n)).date()
            if not date.fromisoformat(e["startDate"]) <= d <= date.fromisoformat(e["endDate"]):
                continue
            at = lambda t: int(datetime.combine(d, datetime.strptime(t, "%H:%M:%S").time(), EST).timestamp())
            items.append({"priority": priority, "enabled": 1, "type": "playlist", "playlist": e["playlist"],
                          "startTime": at(e["startTime"]), "endTime": at(e["endTime"])})
    return {"schedule": {"enabled": 1, "rangeStart": first, "rangeEnd": first + 7 * 86400, "items": items}}


@pytest.fixture
def player(fake_fpp):
    stock(fake_fpp)
    idle(fake_fpp)
    store = {"entries": [dict(UPBEAT)], "reload": (200, {"Status": "OK", "Message": ""}), "save": None}
    fake_fpp.store = store

    def schedule(method, path, body):
        if method == "POST":
            if store["save"]:
                return store["save"]
            store["entries"] = json.loads(body)
        return store["entries"]

    fake_fpp.set_reply("GET", "/api/schedule", schedule)
    fake_fpp.set_reply("POST", "/api/schedule", schedule)
    fake_fpp.set_reply("POST", "/api/schedule/reload", lambda *_: store["reload"])
    fake_fpp.set_reply("GET", "/api/fppd/schedule/range", lambda *_: expand(store["entries"]))
    fake_fpp.set_reply("GET", "/api/playlists/playable",
                       ["Grand Finale", "Upbeat Christmas", "Test Show", "Carol of the Bells.fseq"])
    return fake_fpp


def posts(fake):
    return [(p, json.loads(b) if b else None) for m, p, b, _ in fake.bodies if m == "POST"]


def plan_of(preview):
    return {d.split()[0]: plays for d, plays in preview["plan"]}


async def test_a_dated_entry_changes_the_preview_for_those_dates_only(player):
    before = plan_of(json.loads(await fpp_schedule_preview(7, host=player.address)))
    assert before["2026-12-12"] == ["16:43-23:00 Upbeat Christmas"]
    out = json.loads(await fpp_schedule_entry_add(FINALE, host=player.address))
    after = plan_of(out["preview"])
    assert len(out["preview"]["plan"]) == len(before)
    changed = {d for d in before if before[d] != after[d]}
    assert changed == {"2026-12-12", "2026-12-13"}
    assert after["2026-12-12"] == ["16:43-18:00 Upbeat Christmas", "18:00-21:00 Grand Finale", "21:00-23:00 Upbeat Christmas"]
    assert after["2026-12-14"] == before["2026-12-14"]
    assert len(json.dumps(out).encode()) < 2000
    assert out["saved"] == 2 and out["changes"] == [
        "added at priority 1: Grand Finale 18:00:00-21:00:00 Every day, 2026-12-12..2026-12-13"]


async def test_the_write_is_a_save_then_a_reload_and_the_other_entries_are_sent_unchanged(player):
    await fpp_schedule_entry_add(FINALE, host=player.address)
    (save, body), (reload_path, reload_body) = posts(player)
    assert (save, reload_path) == ("/api/schedule", "/api/schedule/reload") and reload_body is None
    assert body[1] == UPBEAT and body[0]["playlist"] == "Grand Finale"
    assert body[0] == {"enabled": 1, "playlist": "Grand Finale", "day": 7, "startTime": "18:00:00",
                       "startTimeOffset": 0, "endTime": "21:00:00", "endTimeOffset": 0, "repeat": 0,
                       "startDate": "2026-12-12", "startDateOffset": 0, "endDate": "2026-12-13",
                       "endDateOffset": 0, "stopType": 0}
    ctype = [c for m, p, _, c in player.bodies if m == "POST" and p == "/api/schedule"]
    assert ctype == ["application/json"]
    assert player.store["entries"] == body


async def test_dry_run_changes_nothing_and_shows_the_exact_json(player, show):
    out = json.loads(await fpp_schedule_entry_add(FINALE, dry_run=True, host=player.address))
    assert out["dry_run"] is True and out["changed"].startswith("nothing")
    assert out["would_send"]["method"] == "POST" and out["would_send"]["path"] == "/api/schedule"
    assert out["would_send"]["body"][0]["playlist"] == "Grand Finale" and out["would_send"]["body"][1] == UPBEAT
    assert "/api/schedule/reload" in out["then"]
    assert posts(player) == [] and player.store["entries"] == [UPBEAT]
    assert not (show / safety.BACKUP_FOLDER).exists()
    for call in (fpp_schedule_set([FINALE], dry_run=True, host=player.address),
                 fpp_schedule_entry_remove(1, dry_run=True, host=player.address)):
        assert json.loads(await call)["dry_run"] is True
    assert posts(player) == [] and player.store["entries"] == [UPBEAT]


async def test_the_first_write_saves_a_copy_and_says_where(player, show):
    out = json.loads(await fpp_schedule_entry_add(FINALE, host=player.address))
    [saved] = list((show / safety.BACKUP_FOLDER).rglob("schedule entries *.json"))
    assert out["backup"] == str(saved) and json.loads(saved.read_text()) == [UPBEAT]
    again = json.loads(await fpp_schedule_entry_remove(1, host=player.address))
    assert again["backup"].startswith("saved earlier in this run")


async def test_remove_takes_out_one_row_by_its_number(player):
    await fpp_schedule_entry_add(FINALE, host=player.address)
    out = json.loads(await fpp_schedule_entry_remove(2, playlist="Upbeat Christmas", host=player.address))
    assert [e["playlist"] for e in player.store["entries"]] == ["Grand Finale"]
    assert out["saved"] == 1 and out["changes"][0].startswith("removed #2: Upbeat Christmas")
    plan = plan_of(out["preview"])
    assert plan["2026-12-12"] == ["18:00-21:00 Grand Finale"] and plan["2026-12-14"] == []


async def test_remove_refuses_the_wrong_row_or_a_number_that_is_not_there(player):
    with pytest.raises(ToolError, match="is for 'Upbeat Christmas', not 'Grand Finale'"):
        await fpp_schedule_entry_remove(1, playlist="Grand Finale", host=player.address)
    with pytest.raises(ToolError, match="1 entries"):
        await fpp_schedule_entry_remove(2, host=player.address)
    with pytest.raises(ToolError, match="lowest"):
        await fpp_schedule_entry_add(FINALE, position=3, host=player.address)
    assert posts(player) == []


async def test_set_replaces_the_schedule_and_an_empty_list_clears_it(player):
    out = json.loads(await fpp_schedule_set([FINALE, {**FINALE, "playlist": "Test Show", "start": "9:05"}],
                                            host=player.address))
    assert [e["playlist"] for e in player.store["entries"]] == ["Grand Finale", "Test Show"]
    assert player.store["entries"][1]["startTime"] == "09:05:00" and out["saved"] == 2
    await fpp_schedule_set([], host=player.address)
    assert player.store["entries"] == []


async def test_a_playlist_fpp_does_not_have_is_refused_with_close_names_and_nothing_is_sent(player):
    with pytest.raises(ToolError, match=r"not on FPP \(on FPP: 'Grand Finale'\)"):
        await fpp_schedule_entry_add({**FINALE, "playlist": "Grand Finalle"}, host=player.address)
    with pytest.raises(ToolError, match="no field 'colour'"):
        await fpp_schedule_entry_add({**FINALE, "colour": "red"}, host=player.address)
    with pytest.raises(ToolError, match="not a time"):
        await fpp_schedule_entry_add({**FINALE, "start": "25:00"}, host=player.address)
    with pytest.raises(ToolError, match="ends .* before it starts"):
        await fpp_schedule_entry_add({**FINALE, "end_date": "2026-12-01"}, host=player.address)
    with pytest.raises(ToolError, match="needs `end`"):
        await fpp_schedule_entry_add({"playlist": "Test Show", "start": "17:00"}, host=player.address)
    assert posts(player) == []


async def test_days_are_names_or_weekday_lists(player):
    await fpp_schedule_entry_add({**FINALE, "days": ["sat", "Sunday"], "stop": "hard", "repeat": True},
                                 host=player.address)
    e = player.store["entries"][0]
    assert e["day"] == 0x10000 | 0x4000 | 0x100 and e["stopType"] == 1 and e["repeat"] == 1
    with pytest.raises(ToolError, match="days 'someday'"):
        await fpp_schedule_entry_add({**FINALE, "days": "someday"}, host=player.address)


async def test_a_sequence_name_is_scheduled_as_a_sequence(player):
    await fpp_schedule_entry_add({**FINALE, "playlist": "Carol of the Bells.fseq"}, host=player.address)
    assert player.store["entries"][0]["sequence"] is True


async def test_a_schedule_that_changed_since_it_was_read_is_not_overwritten(player):
    calls = {"n": 0}
    original = player.overrides["GET__api_schedule.json"]

    def moving(method, path, body):
        calls["n"] += 1
        return [] if calls["n"] > 1 else original(method, path, body)

    player.set_reply("GET", "/api/schedule", moving)
    with pytest.raises(ToolError, match="changed since it was read"):
        await fpp_schedule_entry_add(FINALE, host=player.address)
    assert posts(player) == []


async def test_fpp_answering_a_save_with_status_error_is_an_error(player):
    player.store["save"] = {"Status": "Error", "Message": "Unable to write schedule.json"}
    with pytest.raises(ToolError, match="did not save the schedule: Unable to write schedule.json"):
        await fpp_schedule_entry_add(FINALE, host=player.address)
    assert [p for p, _ in posts(player)] == ["/api/schedule"]  # no reload after a failed save


async def test_a_reload_fppd_did_not_answer_says_the_schedule_was_saved(player):
    player.store["reload"] = (503, {"Status": "Error", "Message": "fppd did not answer"})
    with pytest.raises(ToolError, match=r"was saved \(backup: .*did not reload it"):
        await fpp_schedule_entry_add(FINALE, host=player.address)
    assert player.store["entries"][0]["playlist"] == "Grand Finale"


async def test_works_with_fpps_ui_password_on(player, monkeypatch):
    player.password = "secret"
    monkeypatch.setenv("FPP_PASSWORD", "secret")
    monkeypatch.setenv("FPP_HOST", player.address)
    out = json.loads(await fpp_schedule_entry_add(FINALE, host=player.address))
    assert out["saved"] == 2 and all(a for a in player.authorizations)


def test_the_schedule_writes_are_player_tools_marked_destructive_and_document_the_show_first_rule():
    load_all()
    tools = {fn.__name__: (opts, fn) for fn, opts in _registry["player"]}
    for name in ("fpp_schedule_set", "fpp_schedule_entry_add", "fpp_schedule_entry_remove"):
        opts, fn = tools[name]
        assert opts["annotations"].read_only_hint is False and opts["annotations"].destructive_hint is True
        assert "show the dry_run result to the user and wait for a yes" in fn.__doc__


async def test_what_fpp_already_holds_goes_back_exactly_as_it_is(player):
    odd = {**UPBEAT, "repeat": 5, "startDate": "Christmas", "startDateOffset": -10, "endDate": "2099-12-31",
           "somethingFppAdds": "kept"}  # a repeat interval, a holiday-named date and a field this tool does not know
    player.store["entries"] = [odd, dict(UPBEAT)]
    await fpp_schedule_entry_add(FINALE, host=player.address)
    assert player.store["entries"][1:] == [odd, UPBEAT]
    await fpp_schedule_set(player.store["entries"][1:], host=player.address)  # the stored rows given back to set
    assert player.store["entries"] == [odd, UPBEAT]
    await fpp_schedule_entry_remove(2, host=player.address)
    assert player.store["entries"] == [odd]
