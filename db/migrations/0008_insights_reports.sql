-- Learner output: one insights report per run and simulated week (Monday 00:00 to Monday 00:00,
-- Asia/Kolkata). body holds the numbers, each read from the app tables; markdown is the short
-- summary written from them by code. Rebuilding a week replaces its row.

create table insights_reports (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  week_start timestamptz not null,
  created_at timestamptz not null default now(),
  body jsonb not null,
  markdown text not null,
  unique (run_id, week_start)
);
