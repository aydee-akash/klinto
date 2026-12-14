-- Agent-side state: the brand's demand forecast, stockout alerts, cases, and the audit log.
-- Unlike world tables, cases change status as they move through the agent flow.

-- Hourly demand forecast per store and SKU, refit once a day (made_at = fit time).
create table forecasts (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  made_at timestamptz not null,
  ts timestamptz not null,
  units real not null check (units >= 0),
  unique (store_id, sku_id, made_at, ts)
);
create index forecasts_run_made on forecasts (run_id, made_at);
create index forecasts_sku_id on forecasts (sku_id);

-- One case per SKU problem in the city; alerts from many stores group into it.
create table cases (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  city text not null,
  status text not null default 'open' check (status in (
    'open', 'investigating', 'awaiting_approval', 'resolving', 'recovered', 'closed'
  )),
  opened_at timestamptz not null,
  updated_at timestamptz not null,
  recovered_at timestamptz
);
create index cases_run_status on cases (run_id, status);
create index cases_sku_id on cases (sku_id);

-- A store and SKU that is out, is losing orders, or is predicted to run out.
-- source_table/source_row_id point at the exact row that raised the alert.
create table alerts (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  case_id bigint not null references cases (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  ts timestamptz not null,
  kind text not null check (kind in ('unavailable', 'orders_cancelled', 'predicted')),
  stock_units integer not null check (stock_units >= 0),
  predicted_out_at timestamptz,
  source_table text not null,
  source_row_id bigint not null,
  check ((kind = 'predicted') = (predicted_out_at is not null))
);
create index alerts_case_id on alerts (case_id);
create index alerts_store_sku_ts on alerts (store_id, sku_id, ts);
create index alerts_sku_id on alerts (sku_id);
create index alerts_run_ts on alerts (run_id, ts);

-- Every signal, tool call, decision and approval, with the simulated time and the actor.
create table audit_log (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  sim_ts timestamptz not null,
  actor text not null,
  action text not null,
  case_id bigint references cases (id) on delete cascade,
  details jsonb not null default '{}',
  created_at timestamptz not null default now()
);
create index audit_log_run_ts on audit_log (run_id, sim_ts);
create index audit_log_case_id on audit_log (case_id);
