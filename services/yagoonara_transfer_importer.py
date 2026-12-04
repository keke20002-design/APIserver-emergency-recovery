"""Import confirmed player moves from Yagoonara's annual transactions page."""

from __future__ import annotations

import json
import re
from datetime import date

import httpx

from services import stove_transfer_repository as repository

_BASE_URL = "https://www.yagoonara.com/trades/{year}"
_SOURCE_NAME = "야구나라 {year} 선수 이동"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
)

# The source contains roster status events too.  Only transaction types that
# represent an actual move, release, retirement, or contract are imported.
_MOVEMENT_TYPES = {
    "trade": "트레이드",
    "fa_contract": "FA",
    "free_agent": "방출",
    "release": "방출",
    "waiver": "방출",
    "voluntary_release": "방출",
    "retirement": "은퇴",
    "new_contract": "계약",
    "draft": "계약",
}

# Next.js serializes this array into its RSC payload with escaped quotes.
_TRADE_OBJECT = re.compile(
    r'\{\\"id\\":\d+,\\"trade_date\\":\\"\$D[^}]+?'
    r'\\"player_kbo_id\\":(?:null|\\"[^\\"]*\\")\}'
)


async def fetch_transfers(year: int) -> list[dict]:
    """Fetch and parse importable transactions from Yagoonara.

    The page has no stable public JSON endpoint. Its server-rendered Next.js
    payload contains the transaction records, so this parser deliberately
    depends only on the record shape rather than page presentation markup.
    """
    url = _BASE_URL.format(year=year)
    headers = {"User-Agent": _USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9"}
    async with httpx.AsyncClient(timeout=20.0, headers=headers, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()

    parsed: dict[int, dict] = {}
    for match in _TRADE_OBJECT.finditer(response.text):
        try:
            row = json.loads(match.group().replace(r'\"', '"'))
        except json.JSONDecodeError:
            continue
        code = row.get("trade_type_code")
        if code not in _MOVEMENT_TYPES or not row.get("player_name"):
            continue
        parsed[int(row["id"])] = row
    return list(parsed.values())


def _payload(row: dict, year: int) -> dict:
    source_id = int(row["id"])
    trade_date = str(row["trade_date"]).removeprefix("$D").split("T", 1)[0]
    # Validates the source date before it is written to the shared team_news table.
    date.fromisoformat(trade_date)
    return {
        "player_name": str(row["player_name"]).strip(),
        "from_team": str(row.get("from_team") or "").strip(),
        "to_team": str(row.get("to_team") or "").strip(),
        "movement_type": _MOVEMENT_TYPES[row["trade_type_code"]],
        "contract_amount": "",
        "contract_term": "",
        "announced_on": trade_date,
        # The page URL is made unique per source record so repeated imports can
        # update the same row without colliding with every other transaction.
        "official_url": f"{_BASE_URL.format(year=year)}#trade-{source_id}",
        "source_title": _SOURCE_NAME.format(year=year),
        "note": str(row.get("remarks") or "").strip(),
        "is_published": True,
    }


async def import_transfers(year: int) -> dict[str, int]:
    rows = await fetch_transfers(year)
    imported = 0
    skipped = 0
    for row in rows:
        try:
            await repository.create(_payload(row, year))
            imported += 1
        except (ValueError, KeyError):
            skipped += 1
    return {"found": len(rows), "imported": imported, "skipped": skipped}
