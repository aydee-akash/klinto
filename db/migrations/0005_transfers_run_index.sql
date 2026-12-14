-- The live map asks for trucks on the road right now, per run.
create index platform_transfers_run_dispatched on platform_transfers (run_id, dispatched_at);
