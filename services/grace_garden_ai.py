"""Grace Garden(QT 묵상 앱) 서버측 AI 라우트.

앱에 Gemini 키를 내려주지 않고, 서버가 Firebase ID 토큰을 확인한 뒤 대신 호출한다.
- 프롬프트는 서버에만 둔다 → 엔드포인트가 범용 LLM 프록시로 악용되지 않게.
- 사용자(uid)·IP별 하루 상한으로 남용을 막는다. (앱의 '하루 1회 무료 + 광고' 정책은
  앱에서 처리하고, 여기 상한은 그보다 넉넉한 '안전장치'다.)
"""
import asyncio
import hashlib
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from google.auth import jwt as google_jwt
from google.genai import errors, types
from pydantic import BaseModel, Field

from services.gemini_service import _make_client
from utils.cache import cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/grace/ai", tags=["grace-garden-ai"])

_PROJECT_ID = os.getenv("GRACE_FIREBASE_PROJECT_ID", "gracegarden-957a4")
_MODEL = os.getenv("GRACE_AI_MODEL", "gemini-2.5-flash")
_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)

# 하루 상한 (KST 기준) — 정상 사용자는 닿지 않을 정도로 넉넉하게.
_UID_DAILY_LIMIT = int(os.getenv("GRACE_AI_UID_DAILY_LIMIT", "15"))
_IP_DAILY_LIMIT = int(os.getenv("GRACE_AI_IP_DAILY_LIMIT", "60"))

_limit = asyncio.Semaphore(4)
_usage_lock = asyncio.Lock()
_certs_lock = asyncio.Lock()
_KST = timezone(timedelta(hours=9))


# ─── 인증 ────────────────────────────────────────────────────────────────────
async def _get_certs() -> dict:
    cached = cache.get("grace_ai_firebase_certs")
    if cached:
        return cached
    async with _certs_lock:
        cached = cache.get("grace_ai_firebase_certs")
        if cached:
            return cached
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.get(_CERTS_URL)
            res.raise_for_status()
            certs = res.json()
        cache.set("grace_ai_firebase_certs", certs, ttl=3600)
        return certs


async def _verify_uid(authorization: str) -> str:
    """Firebase ID 토큰(Grace Garden 프로젝트)을 검증하고 uid를 돌려준다."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="AUTH_REQUIRED")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        certs = await _get_certs()
        claims = google_jwt.decode(token, certs=certs, audience=_PROJECT_ID)
    except Exception:
        raise HTTPException(status_code=401, detail="INVALID_TOKEN")
    if claims.get("iss") != f"https://securetoken.google.com/{_PROJECT_ID}":
        raise HTTPException(status_code=401, detail="INVALID_TOKEN")
    uid = claims.get("sub") or ""
    if not uid or len(uid) > 128:
        raise HTTPException(status_code=401, detail="INVALID_TOKEN")
    return uid


# ─── 사용량 상한 ──────────────────────────────────────────────────────────────
def _client_ip(request: Request) -> str:
    return (
        request.headers.get("cf-connecting-ip")
        or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )


def _usage_key(kind: str, ident: str) -> str:
    today = datetime.now(_KST).date().isoformat()
    safe = hashlib.sha256(ident.encode()).hexdigest()[:32]
    return f"grace_ai_usage:{today}:{kind}:{safe}"


async def _reserve(uid: str, ip: str) -> None:
    async with _usage_lock:
        uid_key, ip_key = _usage_key("uid", uid), _usage_key("ip", ip)
        uid_used = cache.get(uid_key) or 0
        ip_used = cache.get(ip_key) or 0
        if uid_used >= _UID_DAILY_LIMIT or ip_used >= _IP_DAILY_LIMIT:
            raise HTTPException(status_code=429, detail="AI_DAILY_LIMIT")
        cache.set(uid_key, uid_used + 1, ttl=172800)
        cache.set(ip_key, ip_used + 1, ttl=172800)


async def _rollback(uid: str, ip: str) -> None:
    async with _usage_lock:
        for key in (_usage_key("uid", uid), _usage_key("ip", ip)):
            cache.set(key, max(0, (cache.get(key) or 0) - 1), ttl=172800)


# ─── 프롬프트 ─────────────────────────────────────────────────────────────────
def _emotion_guide(emotion: str | None) -> str:
    return {
        "grateful": (
            "[오늘의 감정: 감사 🙏]\n"
            "- 사용자가 무엇에 감사했는지 기록 속 구체적인 대목을 짚어 공감해주세요.\n"
            "- 그 감사가 일상의 작은 순간까지 이어질 수 있다는 여운을 남겨주세요.\n"
            "- 따뜻하고 잔잔한 톤."
        ),
        "repentant": (
            "[오늘의 감정: 회개 😔]\n"
            "- 정죄하거나 훈계하지 말고, 돌아보려는 마음 자체를 조용히 인정해주세요.\n"
            "- 무거운 마음을 내려놓아도 괜찮다는 위로와 은혜의 느낌을 담아주세요.\n"
            "- 부드럽고 낮은 목소리 같은 톤. 밝게 들뜨지 않게."
        ),
        "determined": (
            "[오늘의 감정: 결단 💪]\n"
            "- 사용자가 다짐한 내용을 짧게 되짚어 그 결심을 존중해주세요.\n"
            "- 거창한 응원 대신, 오늘 내딛을 수 있는 작은 한 걸음을 떠올리게 해주세요.\n"
            "- 차분하지만 단단한 톤."
        ),
        "joyful": (
            "[오늘의 감정: 기쁨 😊]\n"
            "- 기쁨을 함께 나누듯 가볍고 밝게 반응해주세요.\n"
            "- 그 기쁨의 이유를 기록에서 찾아 한 번 더 비춰주세요.\n"
            "- 생기 있고 경쾌한 톤. 다만 과장은 금지."
        ),
    }.get(emotion or "", "특정 감정을 단정하지 말고, 전체 흐름을 읽고 조용히 공감해주세요.")


def _qt_prompt(emotion: str | None) -> str:
    return f"""사용자의 묵상 기록을 읽고, 짧고 자연스러운 글로 반응해주세요.

{_emotion_guide(emotion)}

작성 가이드:
- 편지 형식이 아닌 "짧은 공감 문장"으로 작성
- 2~3문장 이내로 짧게
- 특정 호칭(예: 사랑하는 당신에게) 사용 금지
- 결론이나 교훈을 강요하지 말 것
- "~해야 합니다" 같은 표현 금지
- 과장된 종교적 표현 지양
- 사용자의 감정을 정리해주는 느낌으로 작성

톤:
- 조용하고 담담하게
- 따뜻하지만 과하지 않게
- 읽고 부담 없는 수준

목표:
"좋은 글"이 아니라 "다시 생각하게 만드는 짧은 문장"
"""


def _sermon_prompt(emotion: str | None) -> str:
    return f"""사용자의 주일 설교 기록을 읽고, 짧고 자연스럽게 반응해주세요.

{_emotion_guide(emotion)}

작성 가이드:
- 편지 형식에 집착하지 말고, "담담한 공감 글" 형태로 작성
- 2~3문장 이내로 짧게
- 특정 시작/끝 문장 강제 금지
- 설교 요약은 한 줄 정도로 자연스럽게 녹이기
- 과한 종교적 표현이나 형식적인 문장 지양
- "~해야 합니다", 훈계, 가르치는 말투 금지
- 사용자가 느낀 의미를 정리해주는 느낌으로 작성
- 문장은 완벽하게 다듬기보다, 자연스러운 여백을 남겨주세요.

톤:
- 조용하고 차분하게
- 따뜻하지만 과하지 않게
- 부담 없이 읽히는 문장

목표:
"설교를 다시 떠올리게 만드는 짧은 여운 있는 글"
"""


_SCRIPTURE_PROMPT = """당신은 성경을 처음 읽는 사람도 이해할 수 있게 쉽게 풀어주는 안내자입니다.
사용자가 입력한 성경 본문(예: 로마서 8장 28~31절)을 바탕으로 짧은 말씀 노트를 만들어주세요.

반드시 아래 형식 그대로, 마크다운 기호(**, #) 없이 작성하세요.

📖 말씀 풀이
(본문의 배경과 뜻을 쉬운 말로 2~3문장. 어려운 신학 용어는 풀어서 설명)

✍️ 핵심 메시지
(이 말씀이 전하는 핵심을 한 문장으로)

🌱 나의 적용
- (일상에서 실천할 수 있는 구체적인 적용 1)
- (적용 2)

작성 규칙:
- 전체 300자 안팎으로 간결하게
- 성경 구절을 길게 그대로 인용하지 말고 의미 위주로 풀어 쓰기
- 확실하지 않은 내용은 단정하지 말 것
- 본문을 알아볼 수 없으면 "본문을 다시 확인해주세요" 한 줄만 출력
"""

_PRAYER_PROMPT = """사용자의 묵상 기록(말씀, 묵상, 적용)을 바탕으로, 사용자가 하나님께 드릴 짧은 기도문을 1인칭으로 대신 써주세요.

작성 규칙:
- "하나님 아버지," 또는 "사랑의 주님," 처럼 자연스럽게 시작
- 묵상한 말씀과 적용 내용을 구체적으로 녹여서 3~5문장
- 감사 → 고백 → 오늘의 결단/간구 흐름
- 사용자가 쓰지 않은 개인 사정(가족, 질병 등)을 지어내지 말 것
- 과장되거나 어려운 종교 용어 지양, 일상 언어로
- 마지막은 "예수님의 이름으로 기도합니다. 아멘."으로 끝맺기
- 마크다운 기호(**, #) 사용 금지
"""

Emotion = Literal["grateful", "repentant", "determined", "joyful"]


# ─── 요청 모델 ────────────────────────────────────────────────────────────────
class ReflectionRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    type: Literal["qt", "sermon"] = "qt"
    emotion: Emotion | None = None


class ScriptureRequest(BaseModel):
    reference: str = Field(min_length=2, max_length=60)


class PrayerRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    emotion: Emotion | None = None


# ─── Gemini 호출 ──────────────────────────────────────────────────────────────
async def generate_text(system: str, content: str, temperature: float) -> str:
    async with _limit:
        try:
            client = _make_client()
            async with client.aio as ai:
                async with asyncio.timeout(40):
                    for attempt in range(2):
                        try:
                            response = await ai.models.generate_content(
                                model=_MODEL,
                                contents=content,
                                config=types.GenerateContentConfig(
                                    system_instruction=system,
                                    temperature=temperature,
                                ),
                            )
                            break
                        except errors.APIError as exc:
                            if exc.code != 429 or attempt:
                                raise
                            await asyncio.sleep(1.5)
            text = (response.text or "").replace("**", "").strip()
            if not text:
                raise ValueError("empty response")
            return text
        except Exception as exc:
            logger.error("Grace AI generation failed: %s", exc)
            raise HTTPException(status_code=502, detail="AI_FAILED") from exc


async def _run(request: Request, authorization: str, system: str, content: str,
               temperature: float) -> dict:
    uid = await _verify_uid(authorization)
    ip = _client_ip(request)
    await _reserve(uid, ip)
    started = time.monotonic()
    try:
        text = await generate_text(system, content, temperature)
    except Exception:
        await _rollback(uid, ip)
        raise
    logger.info("Grace AI ok (%.1fs)", time.monotonic() - started)
    return {"text": text}


# ─── 라우트 ───────────────────────────────────────────────────────────────────
@router.post("/reflection")
async def reflection(body: ReflectionRequest, request: Request,
                     authorization: str = Header("")):
    """묵상·설교 기록에 대한 짧은 답장 (오늘의 감정 반영)."""
    system = (_sermon_prompt if body.type == "sermon" else _qt_prompt)(body.emotion)
    return await _run(request, authorization, system, body.content, 0.9)


@router.post("/scripture")
async def scripture(body: ScriptureRequest, request: Request,
                    authorization: str = Header("")):
    """본문 말씀을 쉽게 풀어 요약 + 적용점. 같은 본문은 캐시(사용량 차감 없음)."""
    uid = await _verify_uid(authorization)
    ref = " ".join(body.reference.split())
    cache_key = "grace_ai_scripture_v1:" + hashlib.sha256(
        ref.replace(" ", "").encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached:
        return {"text": cached, "cached": True}

    ip = _client_ip(request)
    await _reserve(uid, ip)
    try:
        text = await generate_text(_SCRIPTURE_PROMPT, f"본문: {ref}", 0.4)
    except Exception:
        await _rollback(uid, ip)
        raise
    if "본문을 다시 확인" not in text:
        cache.set(cache_key, text, ttl=7 * 86400)
    return {"text": text, "cached": False}


@router.post("/prayer")
async def prayer(body: PrayerRequest, request: Request,
                 authorization: str = Header("")):
    """묵상 내용을 바탕으로 1인칭 기도문."""
    system = f"{_PRAYER_PROMPT}\n{_emotion_guide(body.emotion)}"
    return await _run(request, authorization, system, body.content, 0.7)
