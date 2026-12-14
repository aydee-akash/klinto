-- A read-only login for Ask Klinto, for the deployed database (Neon). Run it once, as the
-- database owner, after the migrations (Neon: paste it in the SQL editor). Not applied by
-- db.migrate, and never needed locally.
--
-- It can read every app table in `public`, nothing in `truth` (the injected answers only the evals
-- may read), and it cannot write anything. Then set ASK_DATABASE_URL on the API service to a URL
-- with this login; Ask uses it instead of the main connection.
--
-- Replace CHANGE_ME with a long random password before running.

create role klinto_ask_reader login password 'CHANGE_ME';

grant usage on schema public to klinto_ask_reader;
grant select on all tables in schema public to klinto_ask_reader;
-- Tables added by later migrations (run as this same owner) are readable too.
alter default privileges in schema public grant select on tables to klinto_ask_reader;

-- The ground truth stays out of reach, whatever was granted to PUBLIC.
revoke all on schema truth from klinto_ask_reader;
revoke all on all tables in schema truth from klinto_ask_reader;
alter role klinto_ask_reader set default_transaction_read_only = on;
