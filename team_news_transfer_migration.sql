-- 기존 구단 공지 타입은 유지하고, 확정 선수 이동 타입만 추가한다.
alter table public.team_news
  drop constraint if exists team_news_type_check;

alter table public.team_news
  add constraint team_news_type_check
  check (type in ('notice', 'event', 'transfer'));

create index if not exists team_news_transfer_published_idx
  on public.team_news (type, status, published_date desc);
