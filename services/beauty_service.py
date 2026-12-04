"""Beautispoon YouTube collection and deterministic personalization (no generative AI)."""
from __future__ import annotations

import asyncio
import logging
import math
import os
from datetime import datetime, timedelta, timezone

import httpx
from supabase import create_client

from utils.cache import cache

logger = logging.getLogger(__name__)
SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
KST = timezone(timedelta(hours=9))
_collect_lock = asyncio.Lock()

QUERIES = {
    "KR": [
        ("스킨케어", "skincare"), ("주름 탄력 관리", "wrinkle"),
        ("기미 잡티 관리", "spots"), ("메이크업", "makeup"),
        ("중년 헤어 볼륨", "hair"), ("탈모 두피 관리", "scalp"),
        ("다이어트 운동", "fitness"), ("네일 패션", "nail"),
    ],
    "US": [("Korean skincare", "skincare"), ("K beauty makeup", "makeup"), ("anti aging beauty", "wrinkle")],
    "JP": [("韓国 スキンケア", "skincare"), ("韓国 メイク", "makeup"), ("エイジングケア", "wrinkle")],
}
AGE_TAGS = {"20s": ["acne", "makeup"], "30s": ["firmness", "pores"], "40s": ["wrinkle", "firmness"], "50s": ["spots", "hair"], "60+": ["wrinkle", "scalp"]}

def _db():
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise RuntimeError("Supabase service credentials are not configured")
    return create_client(url, key)

def _seconds(iso: str) -> int:
    import re
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    return 0 if not m else int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + int(m[3] or 0)

def _display_duration(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds < 3600 else f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"

def score(video: dict, age_group: str, interests: set[str], seen: set[str]) -> float:
    tags = set(video.get("interest_tags") or [])
    age_tags = set(video.get("age_groups") or [])
    published = video.get("published_at") or ""
    try:
        days = max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(published.replace("Z", "+00:00"))).days)
    except ValueError:
        days = 365
    freshness = max(0.0, 1 - days / 30) * 20
    popularity = min(15.0, math.log10(max(1, int(video.get("view_count") or 0))) / 7 * 15)
    result = (40 if tags & interests else 0) + (25 if age_group in age_tags or tags & set(AGE_TAGS.get(age_group, [])) else 0) + freshness + popularity
    return result - (35 if video.get("video_id") in seen else 0)

async def collect_beauty_videos() -> dict:
    """Twice-daily collector; one shared AsyncClient, videoId upsert, daily quota budget."""
    async with _collect_lock:
        api_key = os.getenv("YOUTUBE_API_KEY", "")
        budget = int(os.getenv("BEAUTY_YOUTUBE_DAILY_BUDGET", "3000"))
        day_key = f"beauty_quota:{datetime.now(KST).date().isoformat()}"
        used = cache.get(day_key) or 0
        if not api_key or used + 100 > budget:
            return {"collected": 0, "quota_used": used, "skipped": "missing_key_or_budget"}
        rows: dict[str, dict] = {}
        async with httpx.AsyncClient(timeout=15.0) as client:
            for country, queries in QUERIES.items():
                for query, tag in queries:
                    if used + 100 > budget:
                        break
                    key = f"beauty_search_v3:{country}:{query}"
                    items = cache.get(key)
                    if items is None:
                        response = await client.get(SEARCH_URL, params={"part":"snippet","q":query,"type":"video","maxResults":12,"order":"viewCount","regionCode":country,"relevanceLanguage":{"KR":"ko","JP":"ja","US":"en"}[country],"publishedAfter":(datetime.now(timezone.utc)-timedelta(days=45)).isoformat().replace("+00:00","Z"),"key":api_key})
                        response.raise_for_status(); items = response.json().get("items", [])
                        cache.set(key, items, ttl=86400); used += 100; cache.set(day_key, used, ttl=172800)
                    ids = [i.get("id",{}).get("videoId") for i in items if i.get("id",{}).get("videoId")]
                    if not ids: continue
                    detail = await client.get(VIDEOS_URL, params={"part":"snippet,contentDetails,statistics,status","id":",".join(ids),"key":api_key})
                    detail.raise_for_status()
                    for item in detail.json().get("items", []):
                        if item.get("status",{}).get("privacyStatus") != "public": continue
                        snippet=item.get("snippet",{}); seconds=_seconds(item.get("contentDetails",{}).get("duration","")); vid=item["id"]
                        existing=rows.get(vid,{}); tags=set(existing.get("interest_tags",[])); tags.add(tag)
                        rows[vid]={"video_id":vid,"title":snippet.get("title",""),"description":snippet.get("description","")[:2000],"thumbnail_url":snippet.get("thumbnails",{}).get("high",snippet.get("thumbnails",{}).get("default",{})).get("url",""),"channel_name":snippet.get("channelTitle",""),"published_at":snippet.get("publishedAt"),"duration_seconds":seconds,"duration":_display_duration(seconds),"view_count":int(item.get("statistics",{}).get("viewCount",0)),"language":snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage") or {"KR":"ko","JP":"ja","US":"en"}[country],"country":country,"interest_tags":sorted(tags),"age_groups":ageIds_for(tag),"is_short":seconds<=60,"collected_at":datetime.now(timezone.utc).isoformat()}
        if rows:
            await asyncio.to_thread(lambda: _db().table("beauty_videos").upsert(list(rows.values()), on_conflict="video_id").execute())
        cache.delete_prefix("beauty_home:")
        return {"collected":len(rows),"quota_used":used}

def ageIds_for(tag: str) -> list[str]:
    matches=[age for age,tags in AGE_TAGS.items() if tag in tags]
    return matches or ["20s","30s","40s","50s","60+"]

async def get_videos(*, age_group="40s", interests: set[str] | None=None, country="KR", locale="ko", category: str | None=None, query: str | None=None, limit=40, offset=0) -> list[dict]:
    interests=interests or {"skincare"}; key=f"beauty_home:v3:{age_group}:{','.join(sorted(interests))}:{country}:{locale}:{category}:{query}:{limit}:{offset}"
    if (cached:=cache.get(key)) is not None: return cached
    def run():
        q=_db().table("beauty_videos").select("*")
        if country: q=q.eq("country",country)
        if category: q=q.contains("interest_tags",[category])
        if query: q=q.ilike("title",f"%{query}%")
        return q.order("published_at",desc=True).range(offset,offset+199).execute().data or []
    try: rows=await asyncio.to_thread(run)
    except Exception as exc:
        logger.warning("Beauty DB query unavailable: %s",exc); return []
    ranked=sorted(rows,key=lambda v:score(v,age_group,interests,set()),reverse=True)
    # One video only once per response; client sections can consume this ordered pool.
    # PostgREST range() already applied offset. Slice only to the requested page size.
    result=list({v["video_id"]:v for v in ranked}.values())[:limit]
    cache.set(key,result,ttl=1800); return result
