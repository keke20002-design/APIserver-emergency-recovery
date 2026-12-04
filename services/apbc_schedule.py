"""APBC tournament schedule and live game data from Naver Sports.

This module is deliberately separate from the KBO regular/postseason service so
the temporary international tournament cannot change the existing league flow.
"""

import asyncio
import logging
import re
from datetime import date

import httpx

from services.kbo_schedule import (
    NAVER_SPORTS_PREVIEW_URL,
    NAVER_SPORTS_RELAY_URL,
    NAVER_SPORTS_SCHEDULE_URL,
    _fetch_result_pitchers,
    _parse_hitter_lineup,
    _parse_preview_lineup,
    _parse_schedule,
    _parse_team_standing,
)

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://m.sports.naver.com/kbaseball/schedule/apbc",
}


def _side_for_team(game: dict, team: str) -> str | None:
    if game.get("home_team") == team:
        return "home"
    if game.get("away_team") == team:
        return "away"
    return None


def _apply_previous_lineups(games: list[dict]) -> None:
    """Fill unannounced lineups from the team's latest completed APBC game."""
    ordered = sorted(games, key=lambda g: (g.get("date", ""), g.get("time", "")))
    latest: dict[str, tuple[list[dict], str, str]] = {}

    for game in ordered:
        for side in ("away", "home"):
            team = game.get(f"{side}_team", "")
            lineup = game.get(f"{side}_lineup") or []
            if not lineup and team in latest:
                previous, previous_date, opponent = latest[team]
                game[f"{side}_lineup"] = [dict(player) for player in previous]
                game[f"{side}_lineup_is_previous"] = True
                game[f"{side}_lineup_source_date"] = previous_date
                game[f"{side}_lineup_source_opponent"] = opponent

        if game.get("status") != "경기 종료":
            continue
        for side in ("away", "home"):
            team = game.get(f"{side}_team", "")
            lineup = game.get(f"{side}_lineup") or []
            if not team or not lineup:
                continue
            other = "home" if side == "away" else "away"
            latest[team] = (
                [dict(player) for player in lineup],
                game.get("date", ""),
                game.get(f"{other}_team", ""),
            )


async def _fetch_apbc_preview(client: httpx.AsyncClient, game_id: str) -> dict:
    """Parse APBC preview without KBO-only season matchup calculations."""
    response = await client.get(
        NAVER_SPORTS_PREVIEW_URL.format(game_id=game_id), timeout=15.0
    )
    response.raise_for_status()
    preview = (response.json().get("result") or {}).get("previewData") or {}

    def raw_lineup(value) -> list[dict]:
        return value.get("fullLineUp", []) if isinstance(value, dict) else value or []

    def starter(raw: list[dict]) -> dict | None:
        player = next((p for p in raw if str(p.get("position", "")) == "1"), None)
        if not player:
            return None
        throwing = player.get("hitType") or player.get("batsThrows") or ""
        hand = "좌완" if "좌" in throwing else "우완" if "우" in throwing else ""
        return {
            "name": player.get("playerName") or player.get("name") or "",
            "backnum": player.get("backnum", ""),
            "pitcher_hand": hand,
            "era": None,
            "wins": None,
            "losses": None,
            "pitches": [],
        }

    home_raw = raw_lineup(preview.get("homeTeamLineUp"))
    away_raw = raw_lineup(preview.get("awayTeamLineUp"))

    return {
        "home_starter": starter(home_raw),
        "away_starter": starter(away_raw),
        "home_standing": _parse_team_standing(preview.get("homeStandings")),
        "away_standing": _parse_team_standing(preview.get("awayStandings")),
        "watch_points": [],
        "home_lineup": _parse_preview_lineup(home_raw),
        "away_lineup": _parse_preview_lineup(away_raw),
    }


async def _fetch_apbc_relay(client: httpx.AsyncClient, game_id: str) -> dict:
    """Fetch only the live fields used by the APBC screen from the large relay."""
    response = await client.get(
        NAVER_SPORTS_RELAY_URL.format(game_id=game_id), timeout=4.0
    )
    response.raise_for_status()
    relay = (response.json().get("result") or {}).get("textRelayData") or {}
    state = relay.get("currentGameState") or {}

    def as_int(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    home_raw = (relay.get("homeLineup") or {}).get("batter") or []
    away_raw = (relay.get("awayLineup") or {}).get("batter") or []
    current_batter_code = str(state.get("batter", ""))
    current_batter = next(
        (
            batter.get("name")
            for batter in home_raw + away_raw
            if str(batter.get("pcode", "")) == current_batter_code
        ),
        None,
    )
    current_pitcher_code = str(state.get("pitcher", ""))

    def pitcher(side: str) -> str | None:
        pitchers = (relay.get(f"{side}Lineup") or {}).get("pitcher") or []
        matched = next(
            (
                item.get("name")
                for item in pitchers
                if str(item.get("pcode", "")) == current_pitcher_code
            ),
            None,
        )
        return matched or (pitchers[-1].get("name") if pitchers else None)

    inning = as_int(relay.get("inn"))
    home_or_away = as_int(relay.get("homeOrAway"))
    return {
        "home_current_pitcher": pitcher("home"),
        "away_current_pitcher": pitcher("away"),
        "current_inning": inning,
        "inning_half": "말" if home_or_away == 1 else "초" if home_or_away == 0 else None,
        "out": as_int(state.get("out")),
        "ball": as_int(state.get("ball")),
        "strike": as_int(state.get("strike")),
        "base1": str(state.get("base1", "0")) != "0",
        "base2": str(state.get("base2", "0")) != "0",
        "base3": str(state.get("base3", "0")) != "0",
        "current_batter": current_batter,
        "home_lineup": _parse_hitter_lineup(home_raw),
        "away_lineup": _parse_hitter_lineup(away_raw),
    }


async def fetch_apbc_schedule(
    target_date: date | None = None,
    season: int | None = None,
) -> list[dict]:
    """Return the APBC tournament, optionally filtered to one calendar date."""
    year = season or (target_date.year if target_date else date.today().year)
    params = {
        "fields": "basic,schedule,baseball,manualRelayUrl",
        "upperCategoryId": "kbaseball",
        "categoryIds": "apbc",
        "fromDate": f"{year}-11-01",
        "toDate": f"{year}-11-30",
        "size": "100",
    }

    async with httpx.AsyncClient(http2=True, timeout=10.0, headers=_HEADERS) as client:
        response = await client.get(NAVER_SPORTS_SCHEDULE_URL, params=params)
        response.raise_for_status()
        payload = response.json()
        games = _parse_schedule(payload, f"{year}-11-01")
        raw_by_id = {
            item.get("gameId"): item
            for item in (payload.get("result") or {}).get("games", [])
        }

        # The generic parser intentionally defaults unknown categories to KBO.
        # APBC's dedicated endpoint owns the explicit tournament classification.
        for game in games:
            raw = raw_by_id.get(game.get("game_id"), {})
            game["competition_type"] = "international"
            game["competition_id"] = "apbc"
            game["competition_name"] = f"APBC {year}"
            game["is_postseason"] = False
            game["home_lineup_is_previous"] = False
            game["away_lineup_is_previous"] = False
            # The small schedule response remains available when Naver's very
            # large relay endpoint is temporarily slow.
            inning_text = raw.get("currentInning") or raw.get("statusInfo") or ""
            inning_match = re.search(r"(\d+)회(초|말)", str(inning_text))
            if inning_match:
                game["current_inning"] = int(inning_match.group(1))
                game["inning_half"] = inning_match.group(2)
            game["home_current_pitcher"] = raw.get("homeCurrentPitcherName") or None
            game["away_current_pitcher"] = raw.get("awayCurrentPitcherName") or None

        preview_results = await asyncio.gather(
            *[_fetch_apbc_preview(client, game["game_id"]) for game in games],
            return_exceptions=True,
        )
        previews = {
            game["game_id"]: value if isinstance(value, dict) else {}
            for game, value in zip(games, preview_results)
        }

        live_games = [g for g in games if g.get("status") == "경기 중"]
        relay_results = await asyncio.gather(
            *[_fetch_apbc_relay(client, game["game_id"]) for game in live_games],
            return_exceptions=True,
        )
        relays = {
            game["game_id"]: value if isinstance(value, dict) else {}
            for game, value in zip(live_games, relay_results)
        }

        finished_games = [g for g in games if g.get("status") == "경기 종료"]
        record_results = await asyncio.gather(
            *[_fetch_result_pitchers(client, game["game_id"]) for game in finished_games],
            return_exceptions=True,
        )
        records = {
            game["game_id"]: value if isinstance(value, dict) else {}
            for game, value in zip(finished_games, record_results)
        }

    for game in games:
        preview = previews.get(game["game_id"], {})
        relay = relays.get(game["game_id"], {})
        record = records.get(game["game_id"], {})

        for side in ("home", "away"):
            starter = preview.get(f"{side}_starter")
            starter_name = game.get(f"{side}_starter_name")
            game[f"{side}_starter"] = starter or (
                {"name": starter_name} if starter_name else None
            )
            game[f"{side}_standing"] = preview.get(f"{side}_standing")

        game["watch_points"] = preview.get("watch_points", [])
        for key in (
            "home_current_pitcher", "away_current_pitcher", "current_inning",
            "inning_half", "out", "ball", "strike", "base1", "base2",
            "base3", "current_batter",
        ):
            if relay.get(key) is not None:
                game[key] = relay.get(key)
        for key in ("winning_pitcher", "losing_pitcher", "save_pitcher"):
            game[key] = record.get(key)

        for side in ("home", "away"):
            lineup = (
                relay.get(f"{side}_lineup")
                or record.get(f"{side}_lineup")
                or preview.get(f"{side}_lineup")
                or []
            )
            game[f"{side}_lineup"] = lineup

    _apply_previous_lineups(games)
    games.sort(key=lambda g: (g.get("date", ""), g.get("time", "")))
    if target_date is not None:
        target = target_date.isoformat()
        games = [game for game in games if game.get("date") == target]
    logger.info("Fetched %d APBC games for %s", len(games), target_date or year)
    return games

