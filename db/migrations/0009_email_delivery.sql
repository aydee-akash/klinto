-- Real email alongside the simulated counterparts (Resend).
--
-- source:      'sim' for messages exchanged with the simulated personas (all of them until now);
--              'email' for a real reply that arrived through the Resend inbound webhook. Real
--              replies are recorded and shown; they never drive the simulation.
-- external_id: the provider's id. On an outbound row, the id of the real copy sent through
--              Resend; on an inbound 'email' row, Resend's received-email id (one row per email,
--              so a retried webhook is stored once).
-- sender:      the From address of a real inbound reply.

alter table messages
  add column source text not null default 'sim' check (source in ('sim', 'email')),
  add column external_id text,
  add column sender text;

create unique index messages_inbound_external_id on messages (external_id)
  where direction = 'in' and external_id is not null;
