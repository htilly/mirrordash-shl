"""SHL: the standings table, with the favourite's game live. Ported from MMM-SHL-Tabell.

Data: shl.se's own site API, the one their gameday widget uses. It is undocumented, so every answer is read
defensively and the mirror's fetch keeps the last good one: the wall shows a stale table, never a blank one.
"""

import json
import logging
import re
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException, Response  # on the mirror already: not in pyproject's dependencies

from mirrordash_shl import core

logger = logging.getLogger("mirrordash.modules.mirrordash_shl")

BASE = "https://www.shl.se/api"
HEADERS = {"x-s8y-instance-id": "shl1_shl"}  # every call wants it; no key, no account
SERIES = "qQ9-bb0bzEWUk"  # the SHL; another Sportality league has another

SEASON_MAX_AGE = 12 * 3600  # the season changes once a year
STANDINGS_MAX_AGE = 5 * 60  # the table only moves when a game ends
NEXT_DAY_MAX_AGE = 30 * 60  # tomorrow's games are only there for the reminder
GAME_MAX_AGE = 30  # score, clock and events of a game being played
LOGO_MAX_AGE = 30 * 86400  # crests change about never
EVENT_LIMIT = 10  # enough to fill the card when the game takes over from the table
# The original's intervals. Please don't lower them: the service owes us nothing.
POLL = {"liveInterval": 60_000, "gamedayInterval": 600_000, "idleInterval": 1_800_000, "preGameLead": 1_200_000}


def parse_body(raw) -> object:
    """The API answers an empty body (not []) on a day without games."""
    if raw is None:
        return None
    body = raw.decode("utf-8").strip()
    return json.loads(body) if body else []


def logo_name(url: str) -> str:
    """https://…/team-logos/fbk1_fbk.svg -> fbk1_fbk.svg; only letters, digits, - and _."""
    stem = re.sub(r"[^A-Za-z0-9_-]", "", url.rsplit("/", 1)[-1].removesuffix(".svg"))
    return f"{stem or 'logo'}.svg"


class ShlModule:
    __test__ = False  # not a test class, whatever pytest thinks of the name

    def __init__(self, config):
        # The mirror adds self.render_template, self.fetch and self.expose after __init__.
        self.config = config
        self.name = "mirrordash_shl"
        self.interval = POLL["idleInterval"] / 1000  # set again after every look; see next_poll_delay
        self.timezone = config.get("globals", {}).get("timezone", "Europe/Stockholm")
        self.preview = bool(config.get("preview"))
        self.api_path = config.get("api_path", "")
        self.mode = config["live_games"]
        self.zones = {"playoff": config["zone_playoff"], "playin": config["zone_playin"],
                      "relegation": config["zone_relegation"]} if config["show_zones"] else None
        try:
            self.dividers = {int(n) for n in re.findall(r"\d+", config["dividers"])}
        except (TypeError, ValueError):
            self.dividers = set()
        self.standings: list[dict] = []  # the last good table
        self.games: list[dict] = []  # the last look's games, for the next one's carry_over
        self.fetched_at: datetime | None = None  # when the table was last downloaded
        self.error: str | None = None
        self.warned_unmatched = False
        self.shared: dict = {}
        # The crests, fetched once and served from the module's own address, so the table keeps them offline
        self.logos: dict[str, bytes] = {}
        self.router = APIRouter()
        self.router.get("/logos/{name}")(self.serve_logo)

    # ── Fetching ──────────────────────────────────────────────────────────────────────────────────────────

    async def get(self, path: str, max_age: float):
        """(data, error, fetched_at) for one API path. data may be an older answer when error is set."""
        answer = await self.fetch(f"{BASE}{path}", headers=HEADERS, max_age=max_age)
        raw, error = answer
        try:
            data = parse_body(raw)
        except (ValueError, UnicodeDecodeError):
            data, error = None, error or "invalid"
        return data, error, getattr(answer, "fetched_at", None)

    async def season(self) -> str | None:
        """The current season's id; it changes every year, so it is looked up, and an old answer will do."""
        data, error, _ = await self.get(f"/sports-v2/latest-ssgt/{self.config['series_uuid'] or SERIES}",
                                        SEASON_MAX_AGE)
        uuid = data.get("uuid") if isinstance(data, dict) else None
        if not uuid:
            self.error = error or "invalid"
        return uuid

    async def load_standings(self, season: str) -> None:
        data, error, fetched_at = await self.get(f"/statistics-v2/league-standings?ssgtUuid={season}",
                                                 STANDINGS_MAX_AGE)
        self.error = error
        standings = core.map_standings(data)
        if standings:
            self.standings = standings
            self.fetched_at = fetched_at
        elif self.standings:
            logger.warning("Empty table from the API; keeping the last one")  # off-season, or a bad answer

    async def load_games(self, season: str, now: int) -> list[dict]:
        """Today's games with live score and clock, then the next game day's (upcomingDay), for the reminder."""
        # As often as the original would have looked, judged by what the last look found
        max_age = max(GAME_MAX_AGE, core.next_poll_delay(self.games, POLL, now) / 1000 - 5)
        data, error, _ = await self.get(f"/sports-v2/today-games?seasonSeriesGameType={season}", max_age)
        if error:  # a saved answer may be yesterday's: keep what the last good look had
            games = [g for g in self.games if not g.get("upcomingDay")]
        else:
            games = core.map_games(data)
        known = {g["uuid"] for g in games}
        data, _, _ = await self.get(f"/sports-v2/next-game-day?seasonSeriesGameType={season}", NEXT_DAY_MAX_AGE)
        for game in core.map_games(data):
            if game["uuid"] not in known:
                game["upcomingDay"] = True
                games.append(game)
        if not games:
            return games

        data, error, _ = await self.get("/sports-v2/upcoming-live-games", max_age)
        live = [g.get("gameUuid") for g in data if isinstance(g, dict)] if isinstance(data, list) and not error \
            else []
        overviews = {}
        for game in games:  # detail only for games the league itself says are live
            if game["uuid"] in live:
                overview, error, _ = await self.get(f"/gameday/game-overview/{game['uuid']}", GAME_MAX_AGE)
                if isinstance(overview, dict) and not error:
                    overviews[game["uuid"]] = overview
        return core.apply_live(games, live, overviews, now)

    async def load_events(self, games: list[dict], favourite: str | None) -> None:
        """Goals and penalties of the favourite's game while it is live; a failure keeps the ones we had."""
        if not (self.config["show_events"] and self.mode == "favorite"):
            return
        game = core.find_favourite_game(games, favourite)
        if not game or not game["live"]:
            return
        data, error, _ = await self.get(f"/gameday/play-by-play/{game['uuid']}", GAME_MAX_AGE)
        if error:
            before = next((g for g in self.games if g["uuid"] == game["uuid"]), {})
            game["events"] = before.get("events") or []
        else:
            game["events"] = core.map_events(data, EVENT_LIMIT)

    async def logo_src(self, url: str | None) -> str | None:
        """Where the card loads a crest from: the module's own address once it has the file, the CDN until then
        (and in the admin page's preview, which has no module address)."""
        if not url or not self.config["show_logos"]:
            return None
        if self.preview or not self.api_path:
            return url
        name = logo_name(url)
        if name not in self.logos:
            raw, _ = await self.fetch(url, max_age=LOGO_MAX_AGE)
            if not raw or b"<svg" not in raw[:4096].lower():  # anything but an SVG is not served
                return url
            self.logos[name] = raw
        return f"{self.api_path}/logos/{name}"

    async def serve_logo(self, name: str) -> Response:
        logo = self.logos.get(name)
        if logo is None:
            raise HTTPException(status_code=404)
        return Response(logo, media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})

    # ── Drawing ───────────────────────────────────────────────────────────────────────────────────────────

    def favourite(self) -> str | None:
        """The favourite's team id, if the setting matches a team; a typo costs the highlight, never the table."""
        resolved = core.resolve_favourite(self.standings, self.config["favorite_team"])
        if resolved.get("unmatched") and not self.warned_unmatched:
            self.warned_unmatched = True
            logger.warning(f'Favourite team "{resolved["unmatched"]}" matches no team in the SHL this season. '
                           f'Valid codes: {", ".join(t["teamId"] for t in self.standings)}.')
        return resolved["teamId"]

    async def render(self) -> str:
        now = int(time.time() * 1000)
        season = await self.season()
        if season:
            await self.load_standings(season)
            favourite = self.favourite()
            games = await self.load_games(season, now)
            await self.load_events(games, favourite)
            core.carry_over(games, self.games, now)
            self.games = games
        else:
            favourite = self.favourite()
        self.interval = core.next_poll_delay(self.games, POLL, now) / 1000

        if not self.standings:
            self.interval = min(self.interval, 120)  # a cold start without network: try again soon
            return self.render_template("widget.html", state="empty", error=bool(self.error),
                                        grey=self.config["look"] == "grey")

        panel_games = core.select_live_games(self.games, favourite, self.mode, now,
                                             self.config["reminder_hours"] * core.HOUR,
                                             self.config["final_hold_minutes"] * core.MINUTE)
        takeover = self.config["live_takeover"] and any(g["live"] or core.has_ended(g) for g in panel_games)
        if any(not g["live"] and not core.has_ended(g) for g in panel_games):
            self.interval = min(self.interval, 60)  # a countdown on the card: drawn again every minute
        await self.share(favourite, panel_games)

        return self.render_template(
            "widget.html",
            state="ok",
            grey=self.config["look"] == "grey",
            pulse=self.config["pulse"],
            hero=self.mode != "all",
            takeover=takeover,
            panel=[await self.panel_game(g, favourite, takeover, now) for g in panel_games],
            table=None if takeover else await self.table(favourite),
            all_stats=self.config["show_all_stats"],
            foot=self.foot_note(now),
        )

    async def side(self, side: dict, favourite: str | None) -> dict:
        return {"name": side["display"] or side["code"], "logo": await self.logo_src(side["logo"]),
                "fav": bool(favourite) and core.norm(favourite) in core.team_keys(side)}

    async def panel_game(self, game: dict, favourite: str | None, takeover: bool, now: int) -> dict:
        live, finished = game["live"], core.has_ended(game)
        if live:
            tag = core.live_label(game)
        elif finished:
            tag = core.final_label(game)
        elif self.mode == "all" and not game.get("upcomingDay"):
            tag = core.format_time(game["start"], self.timezone)
        else:
            tag = core.kickoff_label(game["start"], now, self.timezone)
        score = f"{game['home']['score'] or 0} – {game['away']['score'] or 0}" if live or finished else None
        events = (game.get("events") or []) if (live or finished) and self.config["show_events"] else []
        return {
            "live": live, "finished": finished, "tag": tag, "score": score,
            "start": game["start"] if not (live or finished) else None,
            "countdown": self.countdown(game["start"] - now) if game["start"] and not (live or finished) else None,
            "home": await self.side(game["home"], favourite), "away": await self.side(game["away"], favourite),
            "venue": game["venue"] if not finished else "",
            # With the whole card to itself the game gets every event there is
            "events": events if takeover else events[:3],
        }

    @staticmethod
    def countdown(ms: int) -> str:
        """The countdown as it stands when the card is drawn: "22 h 28 min". The card's script, where scripts
        are allowed, ticks it to the second instead ("22:28:21"), as the original did."""
        if ms <= 0:
            return "Nedsläpp"
        minutes = -(-ms // core.MINUTE)
        days, hours, mins = minutes // 1440, minutes % 1440 // 60, minutes % 60
        if days:
            return f"{days} d {hours} h"
        return f"{hours} h {mins} min" if hours else f"{mins} min"

    async def table(self, favourite: str | None) -> list[dict]:
        rows = []
        for team in self.standings[: self.config["max_rows"]]:
            diff = team["diff"]
            rows.append({
                **team,
                "fav": bool(favourite) and team["teamId"] == favourite,
                "divide": team["rank"] in self.dividers,
                "zone": core.zone_for(team["rank"], self.zones),
                "logo": await self.logo_src(team["logo"]),
                "diff_text": core.format_diff(diff),
                "diff_class": "up" if diff > 0 else "down" if diff < 0 else "even",
            })
        return rows

    def foot_note(self, now: int) -> dict | None:
        """"Senast uppdaterad 18:42", and a warning once the table is old enough that someone might act on a
        wrong number. Age alone decides: a fetch that quietly stops never records an error."""
        if not self.config["show_updated"] or not self.fetched_at:
            return None
        fetched = int(self.fetched_at.timestamp() * 1000)
        age_minutes = (now - fetched) / 60000
        when = core.format_date_time(fetched, self.timezone) if age_minutes >= 24 * 60 \
            else core.format_time(fetched, self.timezone)
        if age_minutes < self.config["stale_warning_minutes"]:
            return {"stale": False, "text": f"Senast uppdaterad {when}"}
        if self.error:
            return {"stale": True, "text": f"Når inte shl.se – tabellen är från {when}."}
        return {"stale": True, "text": f"Ingen ny data sedan {when}."}

    # ── Home Assistant ────────────────────────────────────────────────────────────────────────────────────

    async def share(self, favourite: str | None, panel_games: list[dict]) -> None:
        """The favourite's place, points and whether they are playing; sent only when they change."""
        if not hasattr(self, "expose") or not favourite:
            return
        team = next((t for t in self.standings if t["teamId"] == favourite), None)
        game = core.find_favourite_game(self.games, favourite)
        values = {
            "favourite_rank": team["rank"] if team else None,
            "favourite_points": team["points"] if team else None,
            "favourite_playing": bool(game and game["live"]),
        }
        for name, value in values.items():
            if value is not None and self.shared.get(name) != value:
                await self.expose(name, value)
                self.shared[name] = value
