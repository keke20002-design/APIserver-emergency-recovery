# K-Food Trends

Independent Korean Pantry module for weekly, human-reviewed trend content.

## One-time setup

1. Run `migration.sql` in the Supabase SQL Editor.
2. Configure the variables documented in `.env.example`.
3. Restart the FastAPI process. APScheduler runs the job every Monday at 09:00 Asia/Seoul.

The server reuses the existing Naver Search, Gemini (`gemini-2.5-flash`), Supabase,
logging, scheduler, and `BLOG_ADMIN_ID` / `BLOG_ADMIN_PW` authentication setup.

## Routes

- `GET /api/kfood-trends?period=weekly|monthly|all`
- `GET /api/kfood-trends/{id}`
- `GET /admin/kfood-trends` (review UI)
- `POST /admin/kfood-trends/collect?admin_id=...&admin_pw=...`

Collection uses twelve Naver searches by default (20 results each, maximum 240).
Most are date-sorted and four broader queries are relevance-sorted to reduce
press-release bias. Only dated articles from the last 14 days are accepted.
The pipe-delimited
`KFOOD_TREND_SEARCH_QUERIES` setting overrides them. Each run stores Naver request
count, Gemini request count, and Gemini prompt/output/total token usage in
`kfood_trend_runs.metrics`.

Before Gemini selection, the server loads 180 days of Draft, Published and
Rejected metadata. Candidates need two independent publishers, are checked by
canonical name/aliases (180 days) and trend group (60 days), and receive a
server-computed score. Scores 70+ create Drafts, 50-69 are logged as review
candidates, and lower scores are excluded before Japanese generation.

Run the idempotent `migration_trend_quality_v2.sql` before deploying this version. It adds only
nullable/defaulted trend metadata and preserves every existing id and Published row.
