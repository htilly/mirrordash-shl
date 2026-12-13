"""The module against a fake shl.se: what the card shows when hockey is on, off, and when the feed goes away.
Ported from MMM-SHL-Tabell's test/helper.test.js where the case still exists here."""
import asyncio
import copy
import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from jinja2 import Environment, FileSystemLoader

from mirrordash_shl import core, plugin
from mirrordash_shl.plugin import ShlModule
from tests.test_core import STANDINGS, TODAY_GAMES, START, MIN, HOURS, PBP

PACKAGE = Path(plugin.__file__).parent
SCHEMA = json.loads((PACKAGE / "config_schema.json").read_text())
DEFAULTS = {k: p["default"] for k, p in SCHEMA["properties"].items() if "type" in p}
TEMPLATE = Environment(loader=FileSystemLoader(PACKAGE / "templates"), autoescape=True).get_template("widget.html")
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="1"/></svg>'


class Answer(tuple):
    def __new__(cls, data, error, fetched_at=None):
        answer = super().__new__(cls, (data, error))
        answer.fetched_at = fetched_at
        return answer


class FakeShl:
    """shl.se as a dict of path -> JSON (or bytes); a missing path, or offline, is an error with the saved answer."""

    def __init__(self, today=None, live=(), overviews=None, pbp=None, standings=STANDINGS):
        self.answers = {
            "/sports-v2/latest-ssgt/": {"uuid": "season1"},
            "/statistics-v2/league-standings": standings,
            "/sports-v2/today-games": today if today is not None else b"",
            "/sports-v2/next-game-day": {"games": []},
            "/sports-v2/upcoming-live-games": [{"gameUuid": u} for u in live],
        }
        for uuid, overview in (overviews or {}).items():
            self.answers[f"/gameday/game-overview/{uuid}"] = overview
        for uuid, events in (pbp or {}).items():
            self.answers[f"/gameday/play-by-play/{uuid}"] = events
        self.offline = False
        self.saved: dict = {}
        self.calls: list[str] = []
        self.now = datetime(2026, 11, 24, 18, 30)

    async def fetch(self, url, headers=None, max_age=None):
        self.calls.append(url)
        if url.endswith(".svg"):
            return Answer(SVG, None, self.now)
        path = url.removeprefix(plugin.BASE)
        key = next((k for k in self.answers if path.startswith(k)), None)
        if self.offline or key is None:
            saved = self.saved.get(path)
            return Answer(saved[0] if saved else None, "offline", saved[1] if saved else None)
        raw = self.answers[key]
        raw = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
        self.saved[path] = (raw, self.now)
        return Answer(raw, None, self.now)


def make(shl: FakeShl, **settings):
    module = ShlModule({**DEFAULTS, "api_path": "/api/modules/mirrordash_shl", **settings})
    module.fetch = shl.fetch
    module.render_template = lambda name, **context: context
    return module


async def at(module, ms):
    with patch.object(plugin.time, "time", return_value=ms / 1000):
        return await module.render()


def html(context) -> str:
    return TEMPLATE.render(translations={"title": "SHL"}, show_header=False, heading="", **context).split("<style>")[0]


def today(*overrides):
    games = copy.deepcopy(TODAY_GAMES)
    for game, extra in zip(games, overrides):
        game.update(extra)
    return games


# ── The table ──

@pytest.mark.asyncio
async def test_the_table_with_the_favourite_lit_and_grey_by_default():
    context = await at(make(FakeShl(), favorite_team="FBK"), START - HOURS(30))
    assert context["state"] == "ok" and context["grey"] and not context["panel"]
    page = html(context)
    assert page.count('class="shl-row') == 3 and "shl-row--fav" in page and "shl--grey" in page
    assert "+43" in page and "Färjestad" in page and "Senast uppdaterad" in page
    assert "<th class=\"shl-col-num\">M</th>" not in page, "only +/- and points by default"


@pytest.mark.asyncio
async def test_every_column_and_colour_are_choices():
    page = html(await at(make(FakeShl(), show_all_stats=True, look="colour"), START - HOURS(30)))
    assert "ÖTV" in page and "67–24" in page and "shl--grey" not in page


@pytest.mark.asyncio
async def test_crests_are_served_from_the_modules_own_address():
    module = make(FakeShl())
    page = html(await at(module, START - HOURS(30)))
    assert 'src="/api/modules/mirrordash_shl/logos/fbk.svg"' in page
    response = await module.serve_logo("fbk.svg")
    assert response.body == SVG and response.media_type == "image/svg+xml"
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        await module.serve_logo("nope.svg")


@pytest.mark.asyncio
async def test_the_preview_uses_the_cdn_and_crests_can_be_off():
    assert 'src="https://example.invalid/fbk.svg"' in html(await at(make(FakeShl(), preview=True), START))
    assert "shl-logo" not in html(await at(make(FakeShl(), show_logos=False), START))


@pytest.mark.asyncio
async def test_zones_dividers_and_fewer_rows():
    page = html(await at(make(FakeShl(), show_zones=True, zone_playoff=1, zone_playin=2, dividers="1",
                              max_rows=2), START))
    assert page.count('class="shl-row') == 2 and "shl-row--playoff" in page and "shl-row--playin" in page
    assert page.count("shl-row--divide") == 1


# ── The game ──

@pytest.mark.asyncio
async def test_the_day_before_a_countdown_sits_above_the_table():
    context = await at(make(FakeShl(today=today()), favorite_team="FHC"), START - HOURS(3))
    game = context["panel"][0]
    assert (game["tag"], game["countdown"], game["start"]) == ("Ikväll 19:00", "3 h 0 min", START)
    assert context["table"] and not context["takeover"]
    page = html(context)
    assert f'data-start="{START}"' in page and "Behrn Arena" in page


@pytest.mark.asyncio
async def test_a_live_game_replaces_the_table_with_its_events():
    shl = FakeShl(today=today(), live=["yaymmo31d1"], pbp={"yaymmo31d1": PBP},
                  overviews={"yaymmo31d1": {"state": "Ongoing", "homeGoals": 1, "awayGoals": 1,
                                            "time": {"period": 2, "periodTime": "01:05"}}})
    module = make(shl, favorite_team="FHC")
    context = await at(module, START + MIN(40))
    assert context["takeover"] and context["table"] is None
    game = context["panel"][0]
    assert (game["live"], game["tag"], game["score"]) == (True, "P2 01:05", "1 – 1")
    assert [e["player"] for e in game["events"]] == ["Hasa", "Backström", "Stockselius"]
    assert module.interval == 60, "a minute while hockey is on"
    assert "shl-dot" in html(context) and "MÅL" in html(context)


@pytest.mark.asyncio
async def test_the_table_comes_back_five_minutes_after_the_final_whistle():
    shl = FakeShl(today=today(), live=["yaymmo31d1"],
                  overviews={"yaymmo31d1": {"homeGoals": 2, "awayGoals": 3, "time": {}}})
    module = make(shl, favorite_team="FHC")
    await at(module, START + MIN(140))
    shl.answers["/sports-v2/upcoming-live-games"] = []  # the league drops it; today-games has not caught up
    ended = await at(module, START + MIN(150))
    assert ended["takeover"] and ended["panel"][0]["finished"] and ended["panel"][0]["score"] == "2 – 3"
    assert ended["panel"][0]["tag"] == "Slutresultat"
    back = await at(module, START + MIN(156))
    assert not back["panel"] and back["table"]


@pytest.mark.asyncio
async def test_liveTakeover_off_keeps_the_table_under_a_live_game():
    shl = FakeShl(today=today(), live=["yaymmo31d1"])
    context = await at(make(shl, favorite_team="FHC", live_takeover=False), START + MIN(30))
    assert context["panel"] and context["table"] and not context["takeover"]


@pytest.mark.asyncio
async def test_every_game_mode_is_one_line_each():
    shl = FakeShl(today=today(), live=["mqhq8jocap", "yaymmo31d1"])
    context = await at(make(shl, live_games="all"), START + MIN(30))
    assert not context["hero"] and len(context["panel"]) == 2
    assert html(context).count('class="shl-game shl-game--live"') == 2


@pytest.mark.asyncio
async def test_events_only_for_the_favourites_live_game_and_only_when_on():
    shl = FakeShl(today=today(), live=["yaymmo31d1"], pbp={"yaymmo31d1": PBP})
    await at(make(shl, favorite_team="FHC", show_events=False), START + MIN(30))
    assert not any("play-by-play" in c for c in shl.calls)
    await at(make(shl, favorite_team="LHF"), START + MIN(30))
    assert not any("play-by-play" in c for c in shl.calls), "Luleå's game is not live"


@pytest.mark.asyncio
async def test_tomorrows_games_come_after_todays_flagged_without_duplicates():
    shl = FakeShl(today=today())
    tomorrow = copy.deepcopy(TODAY_GAMES[1])
    tomorrow.update(uuid="next", startDateTime="2026-11-25T18:00:00.000Z")
    shl.answers["/sports-v2/next-game-day"] = {"games": [copy.deepcopy(TODAY_GAMES[0]), tomorrow]}
    module = make(shl)
    await at(module, START - HOURS(5))
    assert [(g["uuid"], bool(g.get("upcomingDay"))) for g in module.games] == \
        [("mqhq8jocap", False), ("yaymmo31d1", False), ("next", True)]


# ── When the feed goes away ──

@pytest.mark.asyncio
async def test_a_failed_fetch_keeps_the_last_good_table_and_warns_once_old():
    shl = FakeShl()
    module = make(shl, favorite_team="FBK")
    await at(module, START)
    shl.offline = True
    shl.saved.clear()  # not even a saved answer
    still = await at(module, START + MIN(30))
    assert len(still["table"]) == 3 and not still["foot"]["stale"]
    old = await at(module, START + MIN(120))
    assert old["foot"]["stale"] and old["foot"]["text"].startswith("Når inte shl.se")
    assert 'data-lucide="triangle-alert"' in html(old)


@pytest.mark.asyncio
async def test_an_old_table_is_warned_about_without_an_error_and_dated_after_a_day():
    module = make(FakeShl())
    module.fetched_at = datetime.fromtimestamp((START - MIN(100)) / 1000)
    module.standings = core.map_standings(STANDINGS)
    assert module.foot_note(START)["text"].startswith("Ingen ny data sedan")
    module.fetched_at = datetime.fromtimestamp((START - HOURS(30)) / 1000)
    assert "nov." in module.foot_note(START)["text"]
    assert make(FakeShl(), show_updated=False).foot_note(START) is None


@pytest.mark.asyncio
async def test_a_cold_start_with_no_network_shows_a_message_not_an_error():
    shl = FakeShl()
    shl.offline = True
    module = make(shl)
    context = await at(module, START)
    assert context["state"] == "empty" and context["error"] and module.interval <= 120
    assert "Ingen SHL-tabell" in html(context)


@pytest.mark.asyncio
async def test_an_empty_table_from_the_api_keeps_the_last_one():
    shl = FakeShl()
    module = make(shl)
    await at(module, START)
    shl.answers["/statistics-v2/league-standings"] = {"leagueStandings": []}
    assert len((await at(module, START + HOURS(1)))["table"]) == 3


@pytest.mark.asyncio
async def test_a_day_without_games_is_an_empty_body_not_yesterdays_games():
    shl = FakeShl(today=today())
    module = make(shl)
    await at(module, START - HOURS(5))
    shl.answers["/sports-v2/today-games"] = b""
    await at(module, START + HOURS(20))
    assert module.games == []


@pytest.mark.asyncio
async def test_an_unknown_favourite_gives_a_plain_table():
    page = html(await at(make(FakeShl(), favorite_team="AIK"), START))
    assert "shl-row--fav" not in page and page.count('class="shl-row') == 3


# ── Home Assistant ──

@pytest.mark.asyncio
async def test_the_favourite_is_shared_when_it_changes():
    shl = FakeShl(today=today(), live=["yaymmo31d1"])
    module = make(shl, favorite_team="FHC")
    sent = []

    async def expose(name, value):
        sent.append((name, value))
    module.expose = expose
    await at(module, START + MIN(30))
    await at(module, START + MIN(31))
    assert sent == [("favourite_rank", 3), ("favourite_points", 30), ("favourite_playing", True)]


# ── The countdown without a script ──

def test_the_countdown_reads_as_time_left_not_a_clock():
    assert ShlModule.countdown(HOURS(22) + MIN(28) + 21000) == "22 h 29 min"
    assert ShlModule.countdown(MIN(12)) == "12 min"
    assert ShlModule.countdown(HOURS(26)) == "1 d 2 h"
    assert ShlModule.countdown(0) == "Nedsläpp"
