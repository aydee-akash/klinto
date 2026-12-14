-- The simulated world. Every fact is an append-only row with an id, so a case file can link
-- each claim to the exact row it came from. Only sim_runs.sim_now changes after insert.
-- Every table carries run_id so several runs (evals, demo) can live in one database.

create table sim_runs (
  id bigint generated always as identity primary key,
  scenario text not null,
  seed integer not null,
  starts_at timestamptz not null,
  hours integer not null check (hours > 0),
  sim_now timestamptz not null,
  created_at timestamptz not null default now()
);

create table stores (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  code text not null,
  name text not null,
  area text not null,
  lat double precision not null,
  lng double precision not null,
  unique (run_id, code)
);

create table skus (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  code text not null,
  name text not null,
  category text not null,
  mrp numeric(10, 2) not null check (mrp > 0),
  shelf_life_days integer not null check (shelf_life_days > 0),
  case_size integer not null check (case_size > 0),
  unique (run_id, code)
);

create table warehouses (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  code text not null,
  name text not null,
  city text not null,
  owner text not null check (owner in ('platform', 'brand')),
  unique (run_id, code)
);

-- Listing status changes per store and SKU (default: listed).
create table listings (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  ts timestamptz not null,
  status text not null check (status in ('listed', 'delisted', 'not_serviceable'))
);
create index listings_store_sku_ts on listings (store_id, sku_id, ts);
create index listings_sku_id on listings (sku_id);
create index listings_run_id on listings (run_id);

-- Platform reorder settings per store and SKU, as they change.
create table reorder_levels (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  ts timestamptz not null,
  reorder_level integer not null check (reorder_level >= 0),
  target_level integer not null check (target_level >= 0),
  set_by text not null
);
create index reorder_levels_store_sku_ts on reorder_levels (store_id, sku_id, ts);
create index reorder_levels_sku_id on reorder_levels (sku_id);
create index reorder_levels_run_id on reorder_levels (run_id);

-- One row per dark store, SKU and hour. ts = start of the hour.
-- stock_units and available are at the end of the hour, as the platform reports them.
create table store_hourly (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  ts timestamptz not null,
  stock_units integer not null check (stock_units >= 0),
  available boolean not null,
  units_sold integer not null check (units_sold >= 0),
  units_cancelled integer not null check (units_cancelled >= 0),
  revenue numeric(12, 2) not null,
  unique (store_id, sku_id, ts)
);
create index store_hourly_sku_ts on store_hourly (sku_id, ts);
create index store_hourly_run_ts on store_hourly (run_id, ts);

-- Warehouse stock per SKU at the end of each hour (platform mother hub and brand DCs).
create table warehouse_hourly (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  warehouse_id bigint not null references warehouses (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  ts timestamptz not null,
  stock_units integer not null check (stock_units >= 0),
  unique (warehouse_id, sku_id, ts)
);
create index warehouse_hourly_sku_ts on warehouse_hourly (sku_id, ts);
create index warehouse_hourly_run_ts on warehouse_hourly (run_id, ts);

-- Platform mother hub to dark store transfers.
create table platform_transfers (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  warehouse_id bigint not null references warehouses (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  requested_qty integer not null check (requested_qty >= 0),
  sent_qty integer not null check (sent_qty >= 0),
  dispatched_at timestamptz not null,
  arrives_at timestamptz not null,
  note text
);
create index platform_transfers_store_sku_ts on platform_transfers (store_id, sku_id, dispatched_at);
create index platform_transfers_sku_ts on platform_transfers (sku_id, dispatched_at);
create index platform_transfers_warehouse_id on platform_transfers (warehouse_id);
create index platform_transfers_run_id on platform_transfers (run_id);

-- Purchase orders from the platform to the brand. Outcomes are in po_events.
create table purchase_orders (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  po_number text not null,
  warehouse_id bigint not null references warehouses (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  qty integer not null check (qty > 0),
  raised_at timestamptz not null,
  expires_at timestamptz not null,
  unique (run_id, po_number)
);
create index purchase_orders_sku_raised on purchase_orders (sku_id, raised_at);
create index purchase_orders_warehouse_id on purchase_orders (warehouse_id);

create table delivery_slots (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  po_id bigint not null references purchase_orders (id) on delete cascade,
  warehouse_id bigint not null references warehouses (id) on delete cascade,
  slot_start timestamptz not null,
  slot_end timestamptz not null,
  booked_at timestamptz not null
);
create index delivery_slots_po_id on delivery_slots (po_id);
create index delivery_slots_warehouse_id on delivery_slots (warehouse_id);
create index delivery_slots_run_id on delivery_slots (run_id);

-- Batches the brand shipped (manufacture and expiry dates drive shelf-life checks).
create table batches (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  warehouse_id bigint not null references warehouses (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  batch_code text not null,
  mfg_date date not null,
  expiry_date date not null,
  units integer not null check (units >= 0),
  unique (run_id, batch_code)
);
create index batches_sku_id on batches (sku_id);
create index batches_warehouse_id on batches (warehouse_id);

create table shipments (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  po_id bigint not null references purchase_orders (id) on delete cascade,
  from_warehouse_id bigint not null references warehouses (id) on delete cascade,
  to_warehouse_id bigint not null references warehouses (id) on delete cascade,
  batch_id bigint not null references batches (id) on delete cascade,
  slot_id bigint not null references delivery_slots (id) on delete cascade,
  qty_ordered integer not null check (qty_ordered > 0),
  qty_shipped integer not null check (qty_shipped > 0),
  dispatched_at timestamptz not null,
  expected_at timestamptz not null
);
create index shipments_po_id on shipments (po_id);
create index shipments_from_warehouse_id on shipments (from_warehouse_id);
create index shipments_to_warehouse_id on shipments (to_warehouse_id);
create index shipments_batch_id on shipments (batch_id);
create index shipments_slot_id on shipments (slot_id);
create index shipments_run_id on shipments (run_id);

create table po_events (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  po_id bigint not null references purchase_orders (id) on delete cascade,
  ts timestamptz not null,
  event text not null check (event in (
    'raised', 'confirmed', 'dispatched', 'dispatch_failed', 'slot_missed', 'slot_rebooked',
    'delivered', 'partially_delivered', 'expired'
  )),
  note text
);
create index po_events_po_ts on po_events (po_id, ts);
create index po_events_run_id on po_events (run_id);

-- Quality check when a shipment arrives at the platform warehouse.
create table qc_inspections (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  shipment_id bigint not null references shipments (id) on delete cascade,
  ts timestamptz not null,
  accepted_qty integer not null check (accepted_qty >= 0),
  rejected_qty integer not null check (rejected_qty >= 0),
  reason text check (reason in ('short_shelf_life', 'damaged', 'qc_failed'))
);
create index qc_inspections_shipment_id on qc_inspections (shipment_id);
create index qc_inspections_run_id on qc_inspections (run_id);

-- Public events that move demand (a cricket match, a festival, rain).
create table external_events (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  name text not null,
  kind text not null check (kind in ('cricket', 'festival', 'rain', 'other')),
  area text not null,
  starts_at timestamptz not null,
  ends_at timestamptz not null
);
create index external_events_run_starts on external_events (run_id, starts_at);

create table ad_campaigns (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  daily_budget numeric(10, 2) not null check (daily_budget >= 0),
  unique (store_id, sku_id)
);
create index ad_campaigns_sku_id on ad_campaigns (sku_id);
create index ad_campaigns_run_id on ad_campaigns (run_id);

-- Campaign status changes (campaigns start active).
create table ad_status_events (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  campaign_id bigint not null references ad_campaigns (id) on delete cascade,
  ts timestamptz not null,
  status text not null check (status in ('active', 'paused')),
  actor text not null
);
create index ad_status_events_campaign_ts on ad_status_events (campaign_id, ts);
create index ad_status_events_run_id on ad_status_events (run_id);

create table ad_hourly (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  campaign_id bigint not null references ad_campaigns (id) on delete cascade,
  ts timestamptz not null,
  spend numeric(10, 2) not null check (spend >= 0),
  clicks integer not null check (clicks >= 0),
  attributed_units integer not null check (attributed_units >= 0),
  unique (campaign_id, ts)
);
create index ad_hourly_run_ts on ad_hourly (run_id, ts);

-- Ground truth. Hidden from agents (only the simulator writes and only evals read).
create table truth.injections (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  cause text not null,
  variant text,
  responsible text not null check (responsible in ('brand', 'platform', 'none')),
  sku_ids bigint[] not null,
  store_ids bigint[] not null,
  starts_at timestamptz not null,
  ends_at timestamptz not null,
  params jsonb not null default '{}'
);
create index injections_run_id on truth.injections (run_id);

-- True demand, including demand lost to stockouts.
create table truth.demand_hourly (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  store_id bigint not null references stores (id) on delete cascade,
  sku_id bigint not null references skus (id) on delete cascade,
  ts timestamptz not null,
  demand integer not null check (demand >= 0),
  sold integer not null check (sold >= 0),
  lost integer not null check (lost >= 0),
  unique (store_id, sku_id, ts)
);
create index demand_hourly_sku_ts on truth.demand_hourly (sku_id, ts);
create index demand_hourly_run_ts on truth.demand_hourly (run_id, ts);
