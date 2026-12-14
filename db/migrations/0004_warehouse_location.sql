-- Where each warehouse sits, so the map can draw supply routes from the hub to the stores.
alter table warehouses add column lat double precision;
alter table warehouses add column lng double precision;
