-- Investigator output: one finding per investigation of a case (a case may be re-investigated
-- when new evidence arrives), and the evidence rows each finding rests on.

create table findings (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  case_id bigint not null references cases (id) on delete cascade,
  sim_ts timestamptz not null,
  method text not null check (method in ('rules', 'llm')),
  model text,
  primary_cause text not null,
  variant text,
  responsible text not null check (responsible in ('brand', 'platform', 'shared', 'none')),
  confidence real not null check (confidence between 0 and 1),
  causes jsonb not null default '[]',  -- [{cause, variant, confidence}] incl. stacked causes
  summary text not null,
  signals jsonb not null default '{}',
  usage jsonb,
  created_at timestamptz not null default now()
);
create index findings_case_id on findings (case_id, sim_ts);
create index findings_run_id on findings (run_id);

-- Every claim in a finding points at the exact world row it came from.
create table evidence (
  id bigint generated always as identity primary key,
  finding_id bigint not null references findings (id) on delete cascade,
  cause text,
  source_table text not null,
  source_row_id bigint not null,
  claim text not null
);
create index evidence_finding_id on evidence (finding_id);
