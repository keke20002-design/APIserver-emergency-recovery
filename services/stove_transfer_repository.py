from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from functools import lru_cache

from supabase import Client, create_client
from postgrest.exceptions import APIError

TABLE = "team_news"


@lru_cache(maxsize=1)
def _client() -> Client:
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
    return create_client(url, key)


async def _run(fn):
    return await asyncio.get_running_loop().run_in_executor(None, fn)


async def published_list(limit: int = 100) -> list[dict]:
    def query():
        return (
            _client().table(TABLE).select("*")
            .eq("type", "transfer")
            .eq("status", "approved")
            .order("published_date", desc=True)
            .order("collected_at", desc=True)
            .limit(limit).execute()
        )
    return [_decode(row) for row in ((await _run(query)).data or [])]


async def admin_list(limit: int = 200) -> list[dict]:
    result = await _run(
        lambda: _client().table(TABLE).select("*").eq("type", "transfer")
        .order("collected_at", desc=True).limit(limit).execute()
    )
    return [_decode(row) for row in (result.data or [])]


async def create(values: dict) -> dict:
    payload = _encode(values)
    existing_id = await _find_transfer_id(values)
    if existing_id is not None:
        result = await _run(
            lambda: _client().table(TABLE).update(payload)
            .eq("id", existing_id).execute()
        )
        if not result.data:
            raise RuntimeError("Failed to update existing stove transfer")
        return _decode(result.data[0])

    try:
        result = await _run(lambda: _client().table(TABLE).insert(payload).execute())
    except APIError as exc:
        # URL에는 선수별 내부 식별자를 붙이므로 홈페이지가 같은 여러 선수도
        # 각각 별도 행으로 저장된다. 남은 unique 충돌은 실제 데이터 충돌이다.
        raise exc
    if not result.data:
        raise RuntimeError("Failed to create stove transfer")
    return _decode(result.data[0])


async def update(transfer_id: str, values: dict) -> dict | None:
    changes = _encode(values)
    changes["approved_at"] = (
        datetime.now(timezone.utc).isoformat()
        if values.get("is_published") else None
    )
    result = await _run(
        lambda: _client().table(TABLE).update(changes).eq("id", transfer_id).execute()
    )
    return _decode(result.data[0]) if result.data else None


async def delete(transfer_id: str) -> bool:
    result = await _run(
        lambda: _client().table(TABLE).delete().eq("id", transfer_id).execute()
    )
    return bool(result.data)


def _encode(values: dict) -> dict:
    player = values["player_name"].strip()
    movement_type = values["movement_type"]
    from_team = values.get("from_team", "").strip()
    to_team = values.get("to_team", "").strip()
    team = to_team or from_team or "KBO"
    announced_on = str(values["announced_on"])
    metadata = {
        "player_name": player,
        "from_team": from_team,
        "to_team": to_team,
        "movement_type": movement_type,
        "contract_amount": values.get("contract_amount", "").strip(),
        "contract_term": values.get("contract_term", "").strip(),
        "source_title": values.get("source_title", "").strip(),
        "note": values.get("note", "").strip(),
        "official_url": values["official_url"].strip(),
    }
    return {
        "team": team,
        "type": "transfer",
        "title": f"[{movement_type}] {player} {from_team} → {to_team}".strip(),
        "published_date": announced_on,
        "start_date": announced_on,
        "end_date": None,
        "url": _storage_url(values),
        "summary": json.dumps(metadata, ensure_ascii=False),
        "status": "approved" if values.get("is_published") else "pending",
        "approved_at": datetime.now(timezone.utc).isoformat()
        if values.get("is_published") else None,
    }


async def _find_transfer_id(values: dict) -> int | str | None:
    """Find the same transfer by player, announcement date and movement type."""
    result = await _run(
        lambda: _client().table(TABLE).select("id,summary,published_date")
        .eq("type", "transfer")
        .eq("published_date", str(values["announced_on"]))
        .limit(500).execute()
    )
    player = values["player_name"].strip()
    movement_type = values["movement_type"]
    for row in result.data or []:
        try:
            metadata = json.loads(row.get("summary") or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if (
            metadata.get("player_name", "").strip() == player
            and metadata.get("movement_type") == movement_type
        ):
            return row.get("id")
    return None


def _storage_url(values: dict) -> str:
    """Keep the source clickable while satisfying team_news' legacy URL unique key."""
    public_url = values["official_url"].strip()
    identity = "|".join(
        (
            values["player_name"].strip(),
            str(values["announced_on"]),
            values["movement_type"],
        )
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    separator = "&" if "#" in public_url else "#"
    return f"{public_url}{separator}stove-transfer-{digest}"


def _decode(row: dict) -> dict:
    try:
        metadata = json.loads(row.get("summary") or "{}")
    except (TypeError, json.JSONDecodeError):
        metadata = {}
    return {
        "id": row.get("id"),
        "player_name": metadata.get("player_name") or row.get("title", ""),
        "from_team": metadata.get("from_team", ""),
        "to_team": metadata.get("to_team") or row.get("team", ""),
        "movement_type": metadata.get("movement_type", "기타"),
        "contract_amount": metadata.get("contract_amount", ""),
        "contract_term": metadata.get("contract_term", ""),
        "announced_on": row.get("published_date"),
        "official_url": metadata.get("official_url") or _legacy_public_url(row.get("url", "")),
        "source_title": metadata.get("source_title", ""),
        "note": metadata.get("note", ""),
        "is_published": row.get("status") == "approved",
        "created_at": row.get("collected_at"),
    }


def _legacy_public_url(value: str) -> str:
    if "#stove-transfer-" in value:
        return value.split("#stove-transfer-", 1)[0]
    if "&stove-transfer-" in value:
        return value.split("&stove-transfer-", 1)[0]
    return value
