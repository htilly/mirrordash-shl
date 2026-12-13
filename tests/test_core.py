"""Ported from MMM-SHL-Tabell's test/core.test.js. Shapes are copied from live answers on 2026-11-24."""
import copy
import re

from mirrordash_shl import core

STANDINGS = {"leagueStandings": [
    {"Rank": 1, "GP": 18, "W": 14, "OTW": 2, "L": 1, "OTL": 1, "G": 67, "GA": 24, "Diff": 43, "Points": 47,
     "info": {"code": "Färjestad", "teamId": "FBK", "teamInfo": {
         "teamId": "FBK", "teamMedia": "https://example.invalid/fbk.svg",
         "teamNames": {"code": "FBK", "short": "Färjestad", "long": "Färjestad BK"}}}},
    {"Rank": 2, "GP": 18, "W": 12, "OTW": 1, "L": 4, "OTL": 1, "G": 55, "GA": 38, "Diff": 17, "Points": 41,
     # The API disagrees with itself: teamId OHK, names.code ÖRE
     "info": {"code": "Örebro", "teamId": "OHK", "teamInfo": {
         "teamId": "OHK", "teamNames": {"code": "ÖRE", "short": "Örebro", "long": "Örebro Hockey"}}}},
    {"Rank": 3, "GP": 18, "W": 10, "OTW": 0, "L": 8, "OTL": 0, "G": 44, "GA": 44, "Diff": 0, "Points": 30,
     # The trailing space, as the feed ships it
     "info": {"code": "Frölunda", "teamId": "FHC", "teamInfo": {
         "teamId": "FHC", "teamNames": {"code": "FHC", "short": "Frölunda ", "long": "Frölunda HC"}}}},
]}

TODAY_GAMES = [
    {"uuid": "mqhq8jocap", "startDateTime": "2026-11-24T18:00:00.000Z", "state": "pre-game", "overtime": False,
     "shootout": False,
     "homeTeamInfo": {"code": "LHF", "score": "N/A", "names": {"code": "LHF", "short": "Luleå", "long": "Luleå Hockey"}},
     "awayTeamInfo": {"code": "MIF", "score": "N/A", "names": {"code": "MIF", "short": "Malmö", "long": "Malmö Redhawks"}},
     "venueInfo": {"name": "Coop Norrbotten Arena"}},
    {"uuid": "yaymmo31d1", "startDateTime": "2026-11-24T18:00:00.000Z", "state": "pre-game", "overtime": False,
     "shootout": False,
     "homeTeamInfo": {"code": "OHK", "score": "N/A", "names": {"code": "ÖRE", "short": "Örebro", "long": "Örebro Hockey"}},
     "awayTeamInfo": {"code": "FHC", "score": "N/A", "names": {"code": "FHC", "short": "Frölunda ", "long": "Frölunda HC"}},
     "venueInfo": {"name": "Behrn Arena"}},
]

START = core.parse_time("2026-11-24T18:00:00.000Z")
TZ = "Europe/Stockholm"


def MIN(n):
    return n * core.MINUTE


def HOURS(n):
    return n * core.HOUR


def games():
    return core.map_games(copy.deepcopy(TODAY_GAMES))


def live(uuids, overviews=None, now=START + MIN(30)):
    return core.apply_live(games(), uuids, overviews or {}, now)


# ── Standings ──

def test_map_standings_flattens_rows_and_sorts_by_rank():
    rows = core.map_standings(STANDINGS)
    assert len(rows) == 3
    assert (rows[0]["teamId"], rows[0]["points"], rows[0]["diff"], rows[0]["display"]) == ("FBK", 47, 43, "Färjestad")
    assert rows[2]["display"] == "Frölunda", "trailing whitespace is trimmed"


def test_map_standings_survives_an_empty_or_malformed_payload():
    assert core.map_standings(None) == [] and core.map_standings({}) == []
    assert core.map_standings({"leagueStandings": "nope"}) == []


# ── The favourite ──

def test_favourite_matches_on_code_regardless_of_case():
    teams = core.map_standings(STANDINGS)
    for wanted in ("FBK", "fbk", " Fbk "):
        assert core.resolve_favourite(teams, wanted)["teamId"] == "FBK", wanted


def test_favourite_matches_on_short_and_long_name():
    teams = core.map_standings(STANDINGS)
    assert core.resolve_favourite(teams, "Färjestad")["teamId"] == "FBK"
    assert core.resolve_favourite(teams, "färjestad bk")["teamId"] == "FBK"
    assert core.resolve_favourite(teams, "Frölunda")["teamId"] == "FHC"


def test_favourite_matches_orebro_by_either_code():
    teams = core.map_standings(STANDINGS)
    assert core.resolve_favourite(teams, "OHK")["teamId"] == "OHK"
    assert core.resolve_favourite(teams, "ÖRE")["teamId"] == "OHK"


def test_no_favourite_is_not_an_error():
    teams = core.map_standings(STANDINGS)
    for wanted in ("", "   ", None):
        r = core.resolve_favourite(teams, wanted)
        assert r["teamId"] is None and "unmatched" not in r, "an empty value is a choice, not a mistake"


def test_an_unrecognised_favourite_reports_itself():
    r = core.resolve_favourite(core.map_standings(STANDINGS), "AIK")
    assert (r["teamId"], r["unmatched"]) == (None, "AIK")


# ── Games ──

def test_map_games_reads_scores_and_start_times():
    g = games()
    assert len(g) == 2 and g[0]["home"]["display"] == "Luleå" and g[0]["start"] == START
    assert g[0]["home"]["score"] is None, '"N/A" is not a score'


def test_a_game_is_live_only_once_started_and_listed():
    before = core.apply_live(games(), ["mqhq8jocap"], {}, START - HOURS(1))
    assert before[0]["live"] is False, "listed as upcoming, but the puck has not dropped"
    during = live(["mqhq8jocap"], now=START + MIN(20))
    assert during[0]["live"] is True and during[1]["live"] is False


def test_a_finished_game_is_never_live_even_if_listed():
    out = live(["mqhq8jocap"], {"mqhq8jocap": {"state": "post_game", "homeGoals": 4, "awayGoals": 1, "time": {}}},
               START + HOURS(3))
    assert (out[0]["live"], out[0]["state"], out[0]["home"]["score"]) == (False, "post-game", 4)


def test_live_scores_come_from_the_overview():
    out = live(["mqhq8jocap"], {"mqhq8jocap": {"state": "Ongoing", "homeGoals": 2, "awayGoals": 1,
                                               "time": {"period": 2, "periodTime": "12:34"}}})
    assert (out[0]["home"]["score"], out[0]["away"]["score"]) == (2, 1)
    assert core.live_label(out[0]) == "P2 12:34"


def test_an_empty_or_unfamiliar_time_degrades_to_a_bare_live():
    for t in ({}, None, {"somethingNew": 7}):
        assert core.read_game_time(t) == {"period": None, "clock": None}
    assert core.live_label({"period": None, "clock": None}) == "LIVE"
    assert core.live_label({"period": "3", "clock": None}) == "P3"
    assert core.live_label({"period": "Förlängning", "clock": "02:11"}) == "Förlängning 02:11"


# ── The panel ──

def test_off_never_shows_a_panel():
    assert core.select_live_games(live(["mqhq8jocap"]), "FHC", "off") == []


def test_favorite_shows_only_the_favourites_game():
    picked = core.select_live_games(live(["mqhq8jocap"]), "FHC", "favorite", START + MIN(30))
    assert [g["uuid"] for g in picked] == ["yaymmo31d1"], "Frölunda's game, not the one in progress"


def test_favorite_shows_nothing_when_the_favourite_is_not_playing():
    assert core.select_live_games(core.apply_live(games(), [], {}, START), "FBK", "favorite") == []


def test_favorite_without_a_favourite_shows_nothing_rather_than_everything():
    assert core.select_live_games(live(["mqhq8jocap"]), None, "favorite") == []
    assert core.select_live_games(live(["mqhq8jocap"]), "", "favorite") == []


def test_all_prefers_games_in_progress_else_tonights_fixtures():
    assert [g["uuid"] for g in core.select_live_games(live(["mqhq8jocap"]), None, "all")] == ["mqhq8jocap"]
    upcoming = core.apply_live(games(), [], {}, START - MIN(60))
    assert len(core.select_live_games(upcoming, None, "all", START - MIN(60))) == 2


def test_no_games_means_no_panel_in_every_mode():
    for mode in ("favorite", "all", "off"):
        assert core.select_live_games([], "FBK", mode) == [] and core.select_live_games(None, "FBK", mode) == []


def test_the_next_game_appears_a_day_before_not_earlier():
    g = games()
    assert len(core.select_live_games(g, "FHC", "favorite", START - HOURS(25))) == 0, "25 h out"
    assert len(core.select_live_games(g, "FHC", "favorite", START - HOURS(23))) == 1, "23 h out"
    assert len(core.select_live_games(g, "FHC", "favorite", START - HOURS(30), HOURS(36))) == 1, "custom lead"


def test_a_finished_game_leaves_the_panel_at_once():
    done = core.apply_live(games(), [], {"yaymmo31d1": {"state": "post_game", "homeGoals": 1, "awayGoals": 4,
                                                        "time": {}}}, START + MIN(150))
    assert core.select_live_games(done, "FHC", "favorite", START + MIN(150)) == []


def test_a_game_past_its_start_but_never_live_drops_out_after_grace():
    g = core.apply_live(games(), [], {}, START + MIN(10))
    assert len(core.select_live_games(g, "FHC", "favorite", START + MIN(10))) == 1, "puck drop running late"
    assert len(core.select_live_games(g, "FHC", "favorite", START + MIN(90))) == 0, "state lagging after the game"


def test_a_live_game_wins_over_the_same_teams_game_tomorrow():
    today = live(["yaymmo31d1"])
    tomorrow = {**core.map_game(copy.deepcopy(TODAY_GAMES[1])), "uuid": "next", "start": START + HOURS(23),
                "upcomingDay": True}
    picked = core.select_live_games(today + [tomorrow], "FHC", "favorite", START + MIN(30))
    assert [g["uuid"] for g in picked] == ["yaymmo31d1"]


def test_format_countdown_counts_to_the_second_with_days_beyond_24_h():
    assert core.format_countdown(HOURS(5) + MIN(12) + 33000) == "05:12:33"
    assert core.format_countdown(500) == "00:00:01", "never 00:00:00 while time remains"
    assert core.format_countdown(HOURS(26)) == "1 d 02:00:00"
    assert core.format_countdown(0) == "" and core.format_countdown(-5000) == ""


def test_kickoff_label_says_tonight_today_or_tomorrow_in_stockholm():
    # START is 19:00 in Stockholm on 24 Nov
    assert core.kickoff_label(START, START - HOURS(3), TZ) == "Ikväll 19:00"
    assert core.kickoff_label(START - HOURS(4), START - HOURS(6), TZ) == "Idag 15:00"
    assert core.kickoff_label(START, START - HOURS(20), TZ) == "Imorgon 19:00"
    assert re.fullmatch(r"24 nov\.? 19:00", core.kickoff_label(START, START - HOURS(72), TZ))


# ── Polling ──

OPTS = {"liveInterval": MIN(1), "gamedayInterval": MIN(10), "idleInterval": MIN(30), "preGameLead": MIN(20)}


def test_polling_is_slow_without_hockey():
    assert core.next_poll_delay([], OPTS, START) == MIN(30)


def test_polling_speeds_up_near_puck_drop_and_during_play():
    assert core.next_poll_delay(core.apply_live(games(), [], {}, START - MIN(120)), OPTS, START - MIN(120)) == MIN(10)
    assert core.next_poll_delay(core.apply_live(games(), [], {}, START - MIN(10)), OPTS, START - MIN(10)) == MIN(1)
    assert core.next_poll_delay(live(["mqhq8jocap"]), OPTS, START + MIN(30)) == MIN(1)


def test_tomorrows_games_alone_do_not_make_a_game_day():
    tomorrow = [{**g, "upcomingDay": True} for g in games()]
    assert core.next_poll_delay(tomorrow, OPTS, START - HOURS(22)) == MIN(30)


def test_polling_slows_down_once_every_game_has_finished():
    done = core.apply_live(games(), [], {
        "mqhq8jocap": {"state": "post_game", "homeGoals": 3, "awayGoals": 2, "time": {}},
        "yaymmo31d1": {"state": "post_game", "homeGoals": 1, "awayGoals": 4, "time": {}}}, START + MIN(200))
    assert core.next_poll_delay(done, OPTS, START + MIN(200)) == MIN(10)


# ── Formatting ──

def test_format_diff_signs_positives():
    assert (core.format_diff(43), core.format_diff(0), core.format_diff(-7)) == ("+43", "0", "-7")


def test_format_time_renders_stockholm_time():
    assert core.format_time(START, TZ) == "19:00" and core.format_time(None, TZ) == ""


# ── Zones ──

def test_zone_for_maps_ranks_to_zones():
    zones = {"playoff": 6, "playin": 10, "relegation": 14}
    assert [core.zone_for(r, zones) for r in (1, 6, 7, 10, 11, 13, 14)] == \
        ["playoff", "playoff", "playin", "playin", None, None, "relegation"]


def test_zone_for_is_none_when_zones_are_off():
    assert core.zone_for(1, None) is None and core.zone_for(14, None) is None


def test_game_sides_carry_a_crest_when_the_feed_has_one():
    assert games()[0]["home"]["logo"] is None, "this fixture has no icon"
    with_icon = core.map_game({
        "uuid": "x", "startDateTime": "2026-11-24T18:00:00.000Z", "state": "pre-game",
        "homeTeamInfo": {"code": "FBK", "icon": "https://example.invalid/fbk.svg", "names": {"code": "FBK", "short": "Färjestad"}},
        "awayTeamInfo": {"code": "LHF", "names": {"code": "LHF", "short": "Luleå"}}})
    assert with_icon["home"]["logo"] == "https://example.invalid/fbk.svg" and with_icon["away"]["logo"] is None


# ── Events ──

PBP = [
    {"type": "shot", "eventUuid": "s", "period": 1, "time": "16:17"},
    {"type": "penalty", "eventUuid": "p", "eventId": 33, "revision": 2, "period": 1, "time": "12:29",
     "eventTeam": {"teamId": "OHK", "teamCode": "ÖRE"}, "player": {"familyName": "Backström"},
     "variant": {"description": "2 min"}},
    {"type": "goal", "eventUuid": "g", "eventId": 27, "revision": 1, "period": 1, "time": "09:42",
     "eventTeam": {"teamCode": "ÖRE"}, "player": {"familyName": "Fel"}, "homeGoals": 1, "awayGoals": 0},
    {"type": "goal", "eventUuid": "g", "eventId": 27, "revision": 3, "period": 1, "time": "09:42",
     "eventTeam": {"teamCode": "ÖRE"}, "player": {"familyName": "Stockselius"}, "homeGoals": 1, "awayGoals": 0},
    {"type": "goal", "eventUuid": "h", "eventId": 50, "revision": 1, "period": 2, "time": "01:05",
     "eventTeam": {"teamCode": "FHC"}, "player": {"familyName": "Hasa"}, "homeGoals": 1, "awayGoals": 1},
    {"type": "period", "period": 1},
]


def test_events_keep_goals_and_penalties_newest_first_latest_revision():
    assert core.map_events(PBP) == [
        {"type": "goal", "period": 2, "time": "01:05", "team": "FHC", "player": "Hasa", "detail": "1–1"},
        {"type": "penalty", "period": 1, "time": "12:29", "team": "ÖRE", "player": "Backström", "detail": "2 min"},
        {"type": "goal", "period": 1, "time": "09:42", "team": "ÖRE", "player": "Stockselius", "detail": "1–0"},
    ]
    assert len(core.map_events(PBP, 1)) == 1


def test_malformed_events_never_throw():
    for bad in (None, {}, "x", [None, {}, 3]):
        assert core.map_events(bad) == []
    assert core.map_events([{"type": "penalty"}]) == [
        {"type": "penalty", "period": 0, "time": "", "team": "", "player": "", "detail": ""}]


# ── The end of a game ──

def test_a_game_leaving_the_live_list_is_stamped_and_keeps_score_and_events():
    prev = core.apply_live(games(), ["yaymmo31d1"], {"yaymmo31d1": {"homeGoals": 2, "awayGoals": 3, "time": {}}},
                           START + MIN(140))
    prev[1]["events"] = [{"type": "goal"}]
    now = START + MIN(150)
    # The live list has dropped it; today-games still says pre-game and has no score
    g = core.carry_over(core.apply_live(games(), [], {}, now), prev, now)[1]
    assert g["endedAt"] == now and core.has_ended(g)
    assert (g["home"]["score"], g["away"]["score"]) == (2, 3) and g["events"] == [{"type": "goal"}]
    later = core.carry_over(games(), core.carry_over(core.apply_live(games(), [], {}, now), prev, now), now + MIN(1))
    assert later[1]["endedAt"] == now, "the stamp survives the next poll, and does not move"


def test_a_game_back_in_the_live_list_loses_its_stamp():
    prev = games()
    prev[1]["endedAt"] = START + MIN(60)
    g = core.carry_over(core.apply_live(games(), ["yaymmo31d1"], {}, START + MIN(61)), prev, START + MIN(61))[1]
    assert "endedAt" not in g and not core.has_ended(g)


def test_a_finished_game_stays_up_five_minutes_then_the_table_is_back():
    g = {**core.map_game(copy.deepcopy(TODAY_GAMES[1])), "endedAt": START + MIN(150)}
    assert len(core.select_live_games([g], "FHC", "favorite", START + MIN(154))) == 1, "4 min after"
    assert len(core.select_live_games([g], "FHC", "favorite", START + MIN(156))) == 0, "6 min after"
    assert len(core.select_live_games([g], "FHC", "favorite", START + MIN(156), None, MIN(10))) == 1, "custom hold"
