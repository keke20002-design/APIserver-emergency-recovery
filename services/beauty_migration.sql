create table if not exists public.beauty_videos (
  video_id text primary key, title text not null, description text default '',
  thumbnail_url text not null, channel_name text not null,
  published_at timestamptz not null, duration_seconds integer not null default 0,
  duration text not null default '', view_count bigint not null default 0,
  language text, country text not null, interest_tags text[] not null default '{}',
  age_groups text[] not null default '{}', is_short boolean not null default false,
  collected_at timestamptz not null default now()
);
create index if not exists beauty_videos_country_published_idx on public.beauty_videos(country,published_at desc);
create index if not exists beauty_videos_interest_tags_idx on public.beauty_videos using gin(interest_tags);
alter table public.beauty_videos enable row level security;
-- Public clients never access Supabase directly; APIserver uses service_role.
