# Klinto architecture

Klinto watches a simulated quick-commerce city. When a product runs out in a dark store, Klinto:
- finds out why,
- names who is responsible,
- proposes or carries out the fix,
- pauses the product's ads until stock is back.

Every run is scored against causes the simulator injected, so its accuracy is measured, not claimed.

```
            sim/ (SimPy world, cause injector, counterparts)
                 │ writes one hour of facts to Postgres
                 ▼
   ┌───────────────────── agent/orchestrator.py (once per simulated hour) ─────────────────────┐
   │ Monitor ─► Investigator ─► Resolver ─► Communicator          Ads controller   Learner     │
   │ alerts,    signals +       plans the   drafts emails,        pauses/resumes   weekly      │
   │ cases,     rules or        fix, calls  tickets               ads per store    report,     │
   │ forecasts  Claude          OR-Tools                                           repeats     │
   └────────────────────────────────────────┬───────────────────────────────────────────────────┘
                                            │ tools.py: allowlist per agent, tier per action, audit log
                                            ▼
                     World and counterparts (simulated brand ERP, platform, ads API, people)

   api/ (FastAPI + WebSocket) ── web/ (Next.js)      evals/ (scoring + CI gate)      Temporal (optional)
```

## Data

Postgres, plain SQL migrations in `db/migrations/`.

- **World facts:** the simulator writes them hour by hour. Every claim in a case file points at one of these rows.
  - stores, SKUs and warehouses
  - `store_hourly` and `warehouse_hourly`
  - `platform_transfers` and `reorder_levels`
  - purchase orders, `delivery_slots` and `po_events`
  - batches, shipments and `qc_inspections`
  - listings
  - `ad_hourly`
  - `external_events`
- **Agent records:**
  - `forecasts`, `alerts` and `cases`
  - `findings` and `evidence`
  - `actions` and `messages`
  - `insights_reports`
  - `audit_log`
- **Ground truth:** the `truth` schema (injected causes, true demand). Only `evals/` reads it; agent and API code never do.

## Platforms

- SwiftCart runs alone unless a scenario says `platforms: [swiftcart, minuto]`. SwiftCart-only runs draw the same random numbers as before Minuto existed.
- Minuto (`sim/config.py`, `PlatformSpec`) has 10 stores in SwiftCart's areas, its own hub `MN-BLR-MH1`, and its own rules: four leaner store refills a day, POs at 07:00 that expire in 36 hours, one-hour hub slots booked 12 hours ahead.
- Its account manager answers more slowly and wants store sales rows with every request (`sim/counterparts.py`). Logistics is shared.
- Migration `0010_platforms.sql` adds a `platforms` table and a `platform` column on stores, platform hubs, POs, cases and messages, plus `findings.responsible_platform`.
- Each case is one product on one platform. Signals read that platform's hub, POs and stores only. Emails and tickets go to that platform's people. The optimizer splits short brand stock fairly between the two hubs.
- The evals count an action aimed at the wrong platform as a wrong action (`wrong_platform_actions`).

## Agents (`agent/`)

| Agent | File | Can do |
|---|---|---|
| Monitor | `monitor.py`, `forecast.py` | Read only. Flags stockouts and predicted stockouts (statsforecast on city totals, split by store share) and groups alerts into one case per product. |
| Investigator | `investigator.py`, `signals.py` | Read only. Plain code computes the signals, then the rule classifier or Claude Sonnet 5.5 names the cause(s), confidence and who is responsible. Every evidence row is checked to exist. Repeats of a cause within 7 days link the earlier finding. |
| Resolver | `resolver.py`, `optimizer.py` | Urgent shipments, confirming POs, quality fixes. Stock splits come from OR-Tools, never from the model. |
| Communicator | `communicator.py` | Emails to the platform account manager and logistics, support tickets. Haiku 5.5 writes the prose; code fills the facts. |
| Ads controller | `ads.py` | Pauses ads where the product is out, resumes them when it is back. |
| Learner | `learn.py` | Weekly report: recurring causes, fragile stores and products, how each counterpart responds. |

Guardrails live in `agent/tools.py`, in code:
- Each agent has an allowlist of tools.
- Each action kind has a tier:
  - `auto`: ads, tickets, PO chasers, batch flags, forecast updates.
  - `needs_approval`: urgent shipments, platform and logistics emails.
- The approver must be a named person (`agent/approvals.py`). Agent names, and the Temporal workflow's own actor name, are refused.

## Optional services

All of these are off unless configured, and none can stop a run:
- **Langfuse** (`agent/tracing.py`): traces every Claude call.
- **Resend** (`agent/email_relay.py`, `api/inbound.py`): sends a demo copy of approved emails and receives replies.
- **Clerk** (`api/auth.py`): signed-in approvers.
- **Temporal** (`agent/workflows.py`, `agent/workflow_activities.py`, `agent/temporal_hooks.py`): a `CaseWorkflow` per case.
  - The hourly loop and approvals send it signals.
  - Wall-clock timers remind, then escalate, when an approval waits too long.
  - Queries return the case's stage.
  - The workflow records decisions and never makes them.

## API and UI

- `api/app.py` serves runs, cases, ads, insights, weekly reports, evals, approvals and a live WebSocket.
- `api/live.py` runs the simulator and agents in a thread for the UI.
- `web/` is the Next.js console: landing page, live map, cases, ads, insights and evals.

## Evals (`evals/`)

- The catalog covers each cause and its variants, plus stacked pairs.
- Each scenario is played three times against the same demand: Klinto, "alert only" (a person acts 24 hours later with a generic fix), and "do nothing".
- `score.py` measures:
  - cause, variant and responsibility accuracy
  - wrong actions
  - sales lost and ad spend on empty shelves
  - hours to recover
- CI runs the ci set and fails if any score falls below `evals/baseline.json`.
