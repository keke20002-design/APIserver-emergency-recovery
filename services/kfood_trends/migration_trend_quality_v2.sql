-- K-Food trend quality metadata. Idempotent; preserves all ids and content.
alter table public.kfood_trends add column if not exists canonical_name text;
alter table public.kfood_trends add column if not exists aliases jsonb not null default '[]'::jsonb;
alter table public.kfood_trends add column if not exists trend_group text;
alter table public.kfood_trends add column if not exists trend_score integer;
alter table public.kfood_trends add column if not exists score_breakdown jsonb not null default '{}'::jsonb;
alter table public.kfood_trends add column if not exists independent_source_count integer not null default 0;
alter table public.kfood_trends add column if not exists latest_evidence_at timestamptz;
alter table public.kfood_trends add column if not exists duplicate_result text;
alter table public.kfood_trends add column if not exists rejection_reason text;

update public.kfood_trends
set canonical_name = coalesce(nullif(canonical_name, ''), title_ko)
where canonical_name is null or canonical_name = '';

create index if not exists kfood_trends_canonical_created_idx
  on public.kfood_trends(canonical_name, created_at desc);
create index if not exists kfood_trends_group_created_idx
  on public.kfood_trends(trend_group, created_at desc);
