from services.apbc_schedule import _apply_previous_lineups


def test_previous_apbc_lineup_only_fills_later_unannounced_game():
    previous = [{"order": 1, "name": "김주원", "position": "유격수"}]
    games = [
        {
            "date": "2026-11-12",
            "time": "12:00",
            "status": "경기 종료",
            "away_team": "호주",
            "home_team": "대한민국",
            "away_lineup": [],
            "home_lineup": previous,
        },
        {
            "date": "2026-11-13",
            "time": "19:00",
            "status": "경기 전",
            "away_team": "대한민국",
            "home_team": "일본",
            "away_lineup": [],
            "home_lineup": [],
        },
    ]

    _apply_previous_lineups(games)

    assert games[1]["away_lineup"] == previous
    assert games[1]["away_lineup"] is not previous
    assert games[1]["away_lineup_is_previous"] is True
    assert games[1]["away_lineup_source_date"] == "2026-11-12"
    assert games[1]["away_lineup_source_opponent"] == "호주"
    assert games[1]["home_lineup"] == []


def test_announced_lineup_is_never_overwritten_by_previous_game():
    announced = [{"order": 1, "name": "새 타자", "position": "중견수"}]
    games = [
        {
            "date": "2026-11-12",
            "time": "12:00",
            "status": "경기 종료",
            "away_team": "호주",
            "home_team": "대한민국",
            "away_lineup": [],
            "home_lineup": [{"order": 1, "name": "이전 타자"}],
        },
        {
            "date": "2026-11-13",
            "time": "19:00",
            "status": "경기 전",
            "away_team": "대한민국",
            "home_team": "일본",
            "away_lineup": announced,
            "home_lineup": [],
        },
    ]

    _apply_previous_lineups(games)

    assert games[1]["away_lineup"] == announced
    assert "away_lineup_is_previous" not in games[1]
