import os
from fastapi import APIRouter, Header, HTTPException, Query
from services.beauty_service import collect_beauty_videos, get_videos, QUERIES

router=APIRouter(prefix="/api/beauty",tags=["beauty"])
admin_router=APIRouter(prefix="/admin/beauty",tags=["beauty-admin"])

@router.get("/home")
async def home(appType:str="kr",locale:str="ko",country:str="KR",ageGroup:str="40s",interests:str="skincare"):
    videos=await get_videos(age_group=ageGroup,interests={x for x in interests.split(",") if x},country=country,locale=locale,limit=60)
    return {"app_type":appType,"videos":videos,"next_cursor":len(videos)}

@router.get("/videos")
async def videos(ageGroup:str="40s",interests:str="skincare",country:str="KR",locale:str="ko",category:str|None=None,cursor:int=0,limit:int=Query(20,ge=1,le=50)):
    items=await get_videos(age_group=ageGroup,interests=set(interests.split(",")),country=country,locale=locale,category=category,limit=limit,offset=cursor)
    return {"items":items,"next_cursor":cursor+len(items) if len(items)==limit else None}

@router.get("/trends")
async def trends(country:str="KR",locale:str="ko"): return {"items":await get_videos(country=country,locale=locale,limit=20)}

@router.get("/search")
async def search(q:str=Query(...,min_length=2),country:str="KR",locale:str="ko",cursor:int=0): return {"items":await get_videos(country=country,locale=locale,query=q,limit=20,offset=cursor)}

@router.get("/categories")
async def categories(): return {"items":[{"id":v,"countries":[k for k,qs in QUERIES.items() if any(tag==v for _,tag in qs)]} for v in sorted({tag for qs in QUERIES.values() for _,tag in qs})]}

@router.get("/config")
async def config(): return {"age_groups":["20s","30s","40s","50s","60+"],"countries":["KR","JP","US"],"locales":["ko","en","ja"],"weights":{"interest":40,"age":25,"freshness":20,"popularity":15}}

@admin_router.post("/collect")
async def collect(x_admin_key:str=Header(default="")):
    expected=os.getenv("BEAUTY_ADMIN_KEY") or os.getenv("BLOG_ADMIN_PW")
    if not expected or x_admin_key!=expected: raise HTTPException(403,"관리자 인증 실패")
    return await collect_beauty_videos()
