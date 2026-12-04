from __future__ import annotations

import os
import secrets
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from postgrest.exceptions import APIError
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator

from services import stove_transfer_repository as repository
from services.stove_transfer_admin_page import HTML
from services.yagoonara_transfer_importer import import_transfers
from utils.cache import cache

router = APIRouter(prefix="/admin/stove-transfers", tags=["stove-transfer-admin"])


def require_admin(admin_id: str = "", admin_pw: str = "") -> None:
    expected_id = os.getenv("BLOG_ADMIN_ID", "")
    expected_pw = os.getenv("BLOG_ADMIN_PW", "")
    if not expected_id or not expected_pw or not (
        secrets.compare_digest(admin_id, expected_id)
        and secrets.compare_digest(admin_pw, expected_pw)
    ):
        raise HTTPException(401, "관리자 인증에 실패했습니다")


class TransferInput(BaseModel):
    player_name: str = Field(min_length=1, max_length=80)
    from_team: str = Field(default="", max_length=40)
    to_team: str = Field(default="", max_length=40)
    movement_type: Literal["FA", "트레이드", "재계약", "외국인", "방출", "기타"]
    contract_amount: str = Field(default="", max_length=100)
    contract_term: str = Field(default="", max_length=100)
    announced_on: date
    official_url: str = Field(min_length=8, max_length=2000)
    source_title: str = Field(default="", max_length=300)
    note: str = Field(default="", max_length=1000)
    is_published: bool = True

    @field_validator("official_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if value and not value.startswith(("https://", "http://")):
            raise ValueError("공식 URL은 http 또는 https 주소여야 합니다")
        return value


@router.get("", response_class=HTMLResponse)
async def admin_page():
    return HTMLResponse(HTML)


@router.get("/items", dependencies=[Depends(require_admin)])
async def list_items(limit: int = Query(200, ge=1, le=500)):
    return {"status": "success", "data": await repository.admin_list(limit)}


@router.post("/items", dependencies=[Depends(require_admin)])
async def create_item(payload: TransferInput):
    try:
        row = await repository.create(payload.model_dump(mode="json"))
    except APIError as exc:
        if getattr(exc, "code", "") == "23514":
            raise HTTPException(
                503,
                "team_news transfer 타입이 아직 활성화되지 않았습니다. Supabase 마이그레이션을 실행해주세요.",
            ) from exc
        if getattr(exc, "code", "") == "23505":
            raise HTTPException(409, "같은 선수·발표일·이동 유형의 이적 정보가 이미 등록되어 있습니다.") from exc
        raise
    cache.delete_prefix("stove_board:")
    return {"status": "success", "data": row}


@router.post("/import/yagoonara/{year}", dependencies=[Depends(require_admin)])
async def import_yagoonara(year: int):
    if year < 2000 or year > date.today().year + 1:
        raise HTTPException(422, "invalid import year")
    result = await import_transfers(year)
    cache.delete_prefix("stove_board:")
    return {"status": "success", "data": result}


@router.put("/items/{transfer_id}", dependencies=[Depends(require_admin)])
async def update_item(transfer_id: int, payload: TransferInput):
    row = await repository.update(transfer_id, payload.model_dump(mode="json"))
    if row is None:
        raise HTTPException(404, "transfer not found")
    cache.delete_prefix("stove_board:")
    return {"status": "success", "data": row}


@router.delete("/items/{transfer_id}", dependencies=[Depends(require_admin)])
async def delete_item(transfer_id: int):
    if not await repository.delete(transfer_id):
        raise HTTPException(404, "transfer not found")
    cache.delete_prefix("stove_board:")
    return {"status": "success"}
