-- Resolver, Communicator and Ads controller output: the actions taken on a case, their approval,
-- and the emails exchanged with the platform and the logistics partner.

create table actions (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  case_id bigint not null references cases (id) on delete cascade,
  finding_id bigint references findings (id) on delete set null,
  sim_ts timestamptz not null,               -- when it was proposed
  agent text not null,                        -- who proposed it
  kind text not null,
  tier text not null check (tier in ('auto', 'needs_approval')),
  status text not null default 'proposed' check (status in (
    'proposed', 'approved', 'rejected', 'executed', 'failed', 'superseded'
  )),
  title text not null,
  params jsonb not null default '{}',
  approved_by text,
  approved_at timestamptz,                    -- simulated time of the click
  executed_at timestamptz,
  result jsonb,
  check ((status in ('approved', 'executed') and tier = 'needs_approval') <= (approved_by is not null))
);
create index actions_case_id on actions (case_id, id);
create index actions_run_status on actions (run_id, status);
create index actions_finding_id on actions (finding_id);

create table messages (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  case_id bigint not null references cases (id) on delete cascade,
  action_id bigint references actions (id) on delete set null,
  sim_ts timestamptz not null,
  direction text not null check (direction in ('out', 'in')),
  counterpart text not null check (counterpart in ('platform_am', 'logistics')),
  subject text not null,
  body text not null,
  model text,
  outcome text check (outcome in ('agreed', 'needs_more', 'declined'))
);
create index messages_case_id on messages (case_id, sim_ts);
create index messages_action_id on messages (action_id);
create index messages_run_id on messages (run_id);
