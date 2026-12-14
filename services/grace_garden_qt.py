"""Grace Garden(QT 묵상 앱) - 오늘의 QT 본문.

성서유니온 '매일성경' 오늘의 본문(장절 + 제목)을 가져와 날짜별로 캐시한다.
해설·본문 텍스트 등 저작물은 가져오지 않고 '어디를 읽을지'만 제공한다.
"""
import logging
import re
from datetime import date, datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, HTTPException, Query

from utils.cache import cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/grace/qt", tags=["grace-garden-qt"])

_SOURCE_URL = "https://sum.su.or.kr:8888/bible/today"
_DETAIL_URL = "https://sum.su.or.kr:8888/Ajax/Bible/BodyMatterDetail"
_KST = timezone(timedelta(hours=9))
_HEADERS = {
    # User-Agent가 없으면 404를 돌려준다.
    "User-Agent": "Mozilla/5.0 (compatible; GraceGarden/1.0)",
    "Content-Type": "application/json; charset=utf-8",
}


def format_reference(book: str, chapter: str) -> str:
    """'이사야(Isaiah)', '51:9 - 51:16' → '이사야 51:9-16'
    '이사야(Isaiah)', '51:17 - 52:12' → '이사야 51:17-52:12'"""
    book = re.sub(r"\s*\(.*?\)\s*", "", book or "").strip()
    chapter = re.sub(r"\s+", "", chapter or "")
    m = re.fullmatch(r"(\d+):(\d+)-(\d+):(\d+)", chapter)
    if m and m.group(1) == m.group(3):
        chapter = f"{m.group(1)}:{m.group(2)}-{m.group(4)}"
    return f"{book} {chapter}".strip()


async def fetch_passage(day: date) -> dict | None:
    payload = {"qt_ty": "QT1", "Base_de": day.isoformat()}
    async with httpx.AsyncClient(timeout=10, headers=_HEADERS) as client:
        res = await client.post(_DETAIL_URL, json=payload)
        res.raise_for_status()
        data = res.json() if res.content.strip() not in (b"", b"null") else None
    if not data or not data.get("Bible_name") or not data.get("Bible_chapter"):
        return None
    return {
        "date": day.isoformat(),
        # 매일성경 원문 표기 (화면 표시용): '이사야(Isaiah) 51:9 - 51:16'
        "display": f"{data['Bible_name'].strip()} {data['Bible_chapter'].strip()}",
        # 정리된 장절 (AI 말씀 풀이·묵상 작성용): '이사야 51:9-16'
        "reference": format_reference(data["Bible_name"], data["Bible_chapter"]),
        "title": (data.get("Qt_sj") or "").strip() or None,
        "source": "매일성경 (성서유니온선교회)",
        "sourceUrl": _SOURCE_URL,
    }


@router.get("/today")
async def qt_today(day: str | None = Query(None, alias="date", pattern=r"^\d{4}-\d{2}-\d{2}$")):
    """오늘(KST, 또는 date=YYYY-MM-DD)의 매일성경 본문."""
    target = date.fromisoformat(day) if day else datetime.now(_KST).date()
    key = f"grace_qt_today_v1:{target.isoformat()}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        result = await fetch_passage(target)
    except Exception as exc:
        logger.error("매일성경 본문 조회 실패 (%s): %s", target, exc)
        raise HTTPException(status_code=502, detail="SOURCE_UNAVAILABLE") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="NO_PASSAGE")
    cache.set(key, result, ttl=12 * 3600)
    return result
