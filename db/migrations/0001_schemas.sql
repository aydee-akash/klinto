-- Schemas.
-- public: the simulated world (stock, sales, POs, ads...). Agents read it through tools.
-- truth:  injected causes (ground truth). Only the simulator writes it and only evals read it.
--         Agent tools never query this schema; a restricted role enforces that from M3.
create schema if not exists truth;

comment on schema truth is 'Ground truth for injected stockout causes. Hidden from agents.';
