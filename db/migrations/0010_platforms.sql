-- A second simulated platform (Minuto) next to SwiftCart.
--
-- platforms: one row per platform in a run (run-scoped like stores and warehouses), with its
-- mother hub, its account manager and support desk, and the operating rules agents may read
-- (refill hours, PO hour, slot hours). Hidden rules (demand, persona behaviour) are not here.
--
-- A platform code column ties the world's rows to a platform: stores, the platform's hub in
-- warehouses (null for brand DCs), purchase orders. On the agent side, cases are per SKU per
-- platform, findings name the responsible platform, and messages say which platform's account
-- manager or support desk they went to. Every column defaults to 'swiftcart', so existing runs
-- and the existing code keep working unchanged.

create table platforms (
  id bigint generated always as identity primary key,
  run_id bigint not null references sim_runs (id) on delete cascade,
  code text not null,
  name text not null,
  city text not null,
  hub_warehouse_id bigint references warehouses (id) on delete cascade,
  am_name text,
  support_name text,
  rules jsonb not null default '{}',
  unique (run_id, code)
);
create index platforms_hub_warehouse_id on platforms (hub_warehouse_id);

alter table stores add column platform text not null default 'swiftcart';
create index stores_run_platform on stores (run_id, platform);

alter table warehouses add column platform text;
update warehouses set platform = 'swiftcart' where owner = 'platform';
alter table warehouses add constraint warehouses_platform_owner
  check (platform is null or owner = 'platform');

alter table purchase_orders add column platform text not null default 'swiftcart';

alter table cases add column platform text not null default 'swiftcart';
create index cases_run_platform_sku on cases (run_id, platform, sku_id);

-- Set when the finding holds a platform responsible (responsible = 'platform' or 'shared').
alter table findings add column responsible_platform text;
update findings set responsible_platform = 'swiftcart'
  where responsible in ('platform', 'shared');

-- Which platform's account manager or support desk; null for the (shared) logistics partner.
alter table messages add column platform text;
update messages set platform = 'swiftcart' where counterpart = 'platform_am';

-- Ground truth: which platform an injection targeted ('all' = every platform in the run).
alter table truth.injections add column platform text not null default 'swiftcart';

-- Existing runs had SwiftCart alone.
insert into platforms (run_id, code, name, city, hub_warehouse_id, am_name, support_name)
select w.run_id, 'swiftcart', 'SwiftCart', w.city, w.id, 'Priya', 'SwiftCart Seller Support'
from warehouses w
where w.owner = 'platform'
on conflict (run_id, code) do nothing;
