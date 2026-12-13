"""SHL's logic, without side effects: the table, the games, what is live and what the wall should show.

Ported from MMM-SHL-Tabell's shl-core.js, function by function. Games are plain dicts (as there), since a game
is mapped from the feed and then marked live, given its events and stamped as ended over several polls. Times
are milliseconds since the epoch, as the feed's and the JavaScript's were.
"""

import math
import re
from datetime import datetime
from zoneinfo import ZoneInfo

MINUTE = 60 * 1000
HOUR = 60 * MINUTE
DAY = 24 * HOUR
DEFAULT_REMINDER_LEAD = DAY
STARTED_GRACE = 30 * MINUTE
DEFAULT_FINAL_HOLD = 5 * MINUTE

MONTHS = ["jan.", "feb.", "mars", "apr.", "maj", "juni", "juli", "aug.", "sep.", "okt.", "nov.", "dec."]


# ── Matching ──────────────────────────────────────────────────────────────────────────────────────────────

def norm(value) -> str:
    """Lower-case, trim, collapse whitespace. The API ships names like "Frölunda " with a trailing space."""
    return re.sub(r"\s+", " ", "" if value is None else str(value)).strip().lower()


def team_keys(team) -> list[str]:
    """Every string a person might put in the settings to mean this team. The API is not consistent: Örebro is
    teamId "OHK" in the standings but names.code "ÖRE" in the game feeds, so both have to be accepted."""
    if not team:
        return []
    names = team.get("names") or {}
    keys = [team.get("teamId"), team.get("code"), names.get("code"), names.get("codeSite"), names.get("short"),
            names.get("shortSite"), names.get("long"), names.get("longSite")]
    return [k for k in map(norm, keys) if k]


def resolve_favourite(teams, favourite) -> dict:
    """{"teamId", "team"} on a match, teamId None when none is set, and "unmatched" (what was typed) when it
    matches no team: the caller warns and carries on."""
    wanted = norm(favourite)
    if not wanted:
        return {"teamId": None, "team": None}
    for team in teams or []:
        if wanted in team_keys(team):
            return {"teamId": team["teamId"], "team": team}
    return {"teamId": None, "team": None, "unmatched": str(favourite).strip()}


# ── Standings ─────────────────────────────────────────────────────────────────────────────────────────────

def num(value) -> float:
    """A number, or 0 (JavaScript's Number(), finite or not)."""
    if isinstance(value, bool):
        return int(value)
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(n):
        return 0
    return int(n) if n == int(n) else n


def text(value) -> str:
    return "" if value is None else str(value).strip()


def map_standings_row(row: dict) -> dict:
    """One league-standings row, flattened to the fields the table shows."""
    info = row.get("info") or {}
    team_info = info.get("teamInfo") or {}
    names = team_info.get("teamNames") or {}
    return {
        "rank": num(row.get("Rank")),
        "teamId": text(team_info.get("teamId") or info.get("teamId")),
        "names": {
            "code": text(names.get("code")),
            "codeSite": text(names.get("code_site") or names.get("codeSite")),
            "short": text(names.get("short") or info.get("code")),
            "shortSite": text(names.get("short_site") or names.get("shortSite")),
            "long": text(names.get("long")),
        },
        "display": text(names.get("short") or info.get("code") or team_info.get("teamId")),
        "logo": team_info.get("teamMedia") or None,
        "gp": num(row.get("GP")), "w": num(row.get("W")), "otw": num(row.get("OTW")), "otl": num(row.get("OTL")),
        "l": num(row.get("L")), "gf": num(row.get("G")), "ga": num(row.get("GA")), "diff": num(row.get("Diff")),
        "points": num(row.get("Points")),
    }


def map_standings(payload) -> list[dict]:
    rows = payload.get("leagueStandings") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    return sorted((map_standings_row(r) for r in rows if isinstance(r, dict)), key=lambda t: t["rank"])


# ── Games ─────────────────────────────────────────────────────────────────────────────────────────────────

def score_of(value):
    """A score, or None: the feed says "N/A" before puck drop."""
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return int(n) if math.isfinite(n) else None


def map_team_side(side) -> dict:
    side = side or {}
    names = side.get("names") or {}
    return {
        "teamId": text(side.get("code")),
        "code": text(names.get("code") or side.get("code")),
        "names": {"code": text(names.get("code")), "codeSite": text(names.get("codeSite")),
                  "short": text(names.get("short")), "shortSite": text(names.get("shortSite")),
                  "long": text(names.get("long"))},
        "display": text(names.get("short") or names.get("code")),
        "logo": side.get("icon") or None,
        "score": score_of(side.get("score")),
    }


def parse_time(value) -> int | None:
    """An ISO time ("2026-12-17T18:00:00.000Z") as milliseconds, or None."""
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def map_game(game: dict) -> dict:
    """One game from today-games or next-game-day."""
    return {
        "uuid": text(game.get("uuid")),
        "start": parse_time(game.get("startDateTime")),
        "state": text(game.get("state")).replace("_", "-").lower(),
        "overtime": bool(game.get("overtime")),
        "shootout": bool(game.get("shootout")),
        "venue": text((game.get("venueInfo") or {}).get("name")),
        "home": map_team_side(game.get("homeTeamInfo")),
        "away": map_team_side(game.get("awayTeamInfo")),
        "live": False,
        "period": None,
        "clock": None,
    }


def map_games(payload) -> list[dict]:
    games = payload if isinstance(payload, list) else (payload.get("games") if isinstance(payload, dict) else None)
    if not isinstance(games, list):
        return []
    return [map_game(g) for g in games if isinstance(g, dict) and g.get("uuid")]


def first_defined(obj: dict, keys: list[str]):
    for key in keys:
        value = obj.get(key)
        if value is not None and value != "":
            return value
    return None


def read_game_time(time) -> dict:
    """Period and clock from game-overview's `time`: empty before puck drop and undocumented during play, so any
    of the plausible keys will do, and nothing is shown when none is there. A missing clock costs a line of
    detail; an exception would cost the whole card."""
    if not isinstance(time, dict):
        return {"period": None, "clock": None}
    period = first_defined(time, ["period", "periodNumber", "currentPeriod", "periodId"])
    clock = first_defined(time, ["periodTime", "gameTime", "time", "displayTime", "clock"])
    return {"period": (text(period) or None) if period is not None else None,
            "clock": (text(clock) or None) if clock is not None else None}


def is_finished(state: str) -> bool:
    return state in ("post-game", "postgame", "finished", "ended")


def apply_live(games: list[dict], live_uuids, overviews, now: int) -> list[dict]:
    """Which games are being played right now. Not by the API's `state` alone: gameday says "Ongoing" about an
    hour before puck drop while today-games still says "pre-game". A game is live only when the league's own
    live list names it, its start has passed, and it has not finished."""
    live = set(live_uuids or [])
    overviews = overviews or {}
    for game in games:
        overview = overviews.get(game["uuid"])
        if overview:
            for side, key in (("home", "homeGoals"), ("away", "awayGoals")):
                goals = score_of(overview.get(key))
                if goals is not None:
                    game[side]["score"] = goals
            t = read_game_time(overview.get("time"))
            game["period"], game["clock"] = t["period"], t["clock"]
            if is_finished(text(overview.get("state")).replace("_", "-").lower()):
                game["state"] = "post-game"
        game["live"] = game["uuid"] in live and game["start"] is not None and now >= game["start"] \
            and not is_finished(game["state"])
    return games


def has_ended(game) -> bool:
    """Over, by either account: the feed says so, or we saw it stop being live (endedAt, from carry_over)."""
    return bool(game) and not game.get("live") and (bool(game.get("endedAt")) or is_finished(game.get("state", "")))


def carry_over(games: list[dict], previous: list[dict] | None, now: int) -> list[dict]:
    """What the previous poll knew. A game that was live and is not now gets endedAt, and keeps its last score
    and events (today-games may not have caught up). A game back in the live list loses the stamp."""
    before = {g["uuid"]: g for g in previous or []}
    for game in games or []:
        prev = before.get(game["uuid"])
        if not prev or game["live"]:
            continue
        if prev.get("live"):
            game["endedAt"] = now
        elif prev.get("endedAt"):
            game["endedAt"] = prev["endedAt"]
        for side in ("home", "away"):
            if game[side]["score"] is None and (prev.get(side) or {}).get("score") is not None:
                game[side]["score"] = prev[side]["score"]
        if not game.get("events") and prev.get("events"):
            game["events"] = prev["events"]
    return games


def plays_in(game: dict, wanted: str) -> bool:
    return wanted in team_keys(game["home"]) or wanted in team_keys(game["away"])


def find_favourite_game(games: list[dict], team_id) -> dict | None:
    if not team_id:
        return None
    wanted = norm(team_id)
    return next((g for g in games if plays_in(g, wanted)), None)


def is_relevant(game, now: int, lead=None, final_hold=None) -> bool:
    """Whether a game belongs on the wall: being played, starting within `lead` (a reminder with a countdown), or
    finished less than `final_hold` ago. A game past its start that the league never lists as live keeps its
    place for half an hour, then counts as over, so a lagging feed can't leave a fixture up all evening."""
    if not game:
        return False
    if game.get("live"):
        return True
    if game.get("endedAt"):
        hold = DEFAULT_FINAL_HOLD if final_hold is None else final_hold
        return now - game["endedAt"] <= hold
    if is_finished(game.get("state", "")) or game.get("start") is None:
        return False
    window = DEFAULT_REMINDER_LEAD if lead is None else lead
    if game["start"] > now:
        return game["start"] - now <= window
    return now - game["start"] <= STARTED_GRACE


def select_live_games(games, favourite_team_id, mode: str, now: int = 0, lead=None, final_hold=None) -> list[dict]:
    """The games for the panel above the table; an empty list means no panel at all.

    "favorite" (the quiet default): the favourite's game while it is played, a day before as a reminder, and
    for five minutes after; with no favourite, nothing, rather than silently behaving like "all".
    "all": every game in progress, else the fixtures within the reminder window. "off": nothing."""
    games = games if isinstance(games, list) else []
    if mode == "off":
        return []
    if mode == "all":
        live = [g for g in games if g.get("live")]
        return live or [g for g in games if is_relevant(g, now, lead, final_hold)]
    if not favourite_team_id:
        return []
    wanted = norm(favourite_team_id)
    theirs = [g for g in games if plays_in(g, wanted)]
    game = next((g for g in theirs if g.get("live")), None) \
        or next((g for g in theirs if is_relevant(g, now, lead, final_hold)), None)
    return [game] if game else []


# ── Events ────────────────────────────────────────────────────────────────────────────────────────────────

def clock_seconds(time) -> int:
    m = re.match(r"^(\d+):(\d+)$", text(time))
    return int(m[1]) * 60 + int(m[2]) if m else 0


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def map_events(payload, limit: int = 3) -> list[dict]:
    """Goals and penalties from play-by-play, newest first, each at its latest revision. Other events are
    dropped; an event missing details loses those details, never the panel."""
    if not isinstance(payload, list):
        return []
    latest: dict = {}
    for e in payload:
        if not isinstance(e, dict) or e.get("type") not in ("goal", "penalty"):
            continue
        key = e.get("eventUuid") or e.get("eventId") or f"{e.get('type')}-{e.get('period')}-{e.get('time')}"
        known = latest.get(key)
        if known is None or num(e.get("revision")) >= num(known.get("revision")):
            latest[key] = e
    ordered = sorted(latest.values(), key=lambda e: (num(e.get("period")), clock_seconds(e.get("time")),
                                                     num(e.get("eventId"))), reverse=True)
    events = []
    for e in ordered[:limit]:
        team = e.get("eventTeam") or {}
        detail = ""
        if e["type"] == "goal" and is_number(e.get("homeGoals")) and is_number(e.get("awayGoals")):
            detail = f"{e['homeGoals']}–{e['awayGoals']}"
        if e["type"] == "penalty":
            detail = text((e.get("variant") or {}).get("description"))
        events.append({"type": e["type"], "period": num(e.get("period")), "time": text(e.get("time")),
                       "team": text(team.get("teamCode") or team.get("teamId")),
                       "player": text((e.get("player") or {}).get("familyName")), "detail": detail})
    return events


# ── Zones ─────────────────────────────────────────────────────────────────────────────────────────────────

def zone_for(rank, zones) -> str | None:
    """The qualification zone of a rank, or None for mid-table (or when zones are off)."""
    if not zones:
        return None
    if zones.get("playoff") and rank <= zones["playoff"]:
        return "playoff"
    if zones.get("playin") and rank <= zones["playin"]:
        return "playin"
    if zones.get("relegation") and rank >= zones["relegation"]:
        return "relegation"
    return None


# ── Polling ───────────────────────────────────────────────────────────────────────────────────────────────

def next_poll_delay(games: list[dict], opts: dict | None = None, now: int = 0) -> int:
    """How long until the next look. Fast only while something happens: an undocumented API gets a light touch,
    so a day without hockey is half an hour, and a minute only around play."""
    o = opts or {}
    live_interval = o.get("liveInterval") or MINUTE
    idle_interval = o.get("idleInterval") or 30 * MINUTE
    gameday_interval = o.get("gamedayInterval") or 10 * MINUTE
    pre_game_lead = o.get("preGameLead") or 20 * MINUTE
    if any(g.get("live") for g in games):
        return live_interval
    # The next game day's games are there for the reminder, not because anything happens today
    today = [g for g in games if not g.get("upcomingDay")]
    upcoming = sorted(g["start"] - now for g in games
                      if g.get("start") is not None and g["start"] > now and not is_finished(g.get("state", "")))
    if upcoming and upcoming[0] <= pre_game_lead:
        return live_interval
    # Started, but not in the live list yet: look again shortly
    if any(g.get("start") is not None and g["start"] <= now and not is_finished(g.get("state", "")) for g in today):
        return live_interval
    return gameday_interval if today else idle_interval


# ── Formatting ────────────────────────────────────────────────────────────────────────────────────────────

def zone(time_zone: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(time_zone or "Europe/Stockholm")
    except (KeyError, ValueError):
        return ZoneInfo("Europe/Stockholm")


def local(ms: int, time_zone: str | None) -> datetime:
    return datetime.fromtimestamp(ms / 1000, zone(time_zone))


def format_time(ms, time_zone=None) -> str:
    return local(ms, time_zone).strftime("%H:%M") if ms else ""


def format_date_time(ms, time_zone=None) -> str:
    """"24 nov. 19:00", as sv-SE writes it."""
    if not ms:
        return ""
    t = local(ms, time_zone)
    return f"{t.day} {MONTHS[t.month - 1]} {t:%H:%M}"


def format_countdown(ms) -> str:
    """Time left to puck drop: "05:12:33", or "1 d 05:12:33" beyond a day. Rounded up, so it never says
    00:00:00 while time remains; at zero, "" (the caller says Nedsläpp)."""
    if not isinstance(ms, (int, float)) or not math.isfinite(ms) or ms <= 0:
        return ""
    total = math.ceil(ms / 1000)
    days, h, m, s = total // 86400, total % 86400 // 3600, total % 3600 // 60, total % 60
    clock = f"{h:02d}:{m:02d}:{s:02d}"
    return f"{days} d {clock}" if days > 0 else clock


def kickoff_label(start, now: int, time_zone=None) -> str:
    """"Ikväll 19:00", "Idag 15:15", "Imorgon 19:00", or "28 nov. 19:00"."""
    time = format_time(start, time_zone)
    if not time:
        return "Kommande"
    day = local(start, time_zone).date()
    if day == local(now, time_zone).date():
        return f"{'Ikväll' if int(time[:2]) >= 17 else 'Idag'} {time}"
    if day == local(now + DAY, time_zone).date():
        return f"Imorgon {time}"
    return format_date_time(start, time_zone)


def format_diff(diff) -> str:
    return f"+{diff}" if diff > 0 else str(diff)


def live_label(game: dict) -> str:
    """"P2 12:34", "P2", "LIVE": whatever the feed gave."""
    bits = []
    if game.get("period"):
        bits.append(f"P{game['period']}" if re.fullmatch(r"\d+", game["period"]) else game["period"])
    if game.get("clock"):
        bits.append(game["clock"])
    return " ".join(bits) or "LIVE"


def final_label(game: dict) -> str:
    if game.get("shootout"):
        return "Slutresultat efter straffar"
    if game.get("overtime"):
        return "Slutresultat efter förlängning"
    return "Slutresultat"
