# Klinto

**An AI agent that finds out why a product ran out of stock on a quick commerce app, decides who is responsible, and fixes it.**

Brands selling on Blinkit, Zepto or Swiggy Instamart run out of stock in individual dark stores every day, often while still paying for ads on the empty shelf. Existing tools show *where* a product is out. Klinto works out *why*, and acts on it:

1. **Detect** stockouts across every dark store, and predict them hours ahead.
2. **Investigate** the cause, one of six: short shipment, purchase order problem, platform not moving stock, demand spike, listing problem, or rejected at the warehouse. Every claim links to the data row it came from.
3. **Assign responsibility** to the brand or the platform.
4. **Fix it** with the action that cause needs, from an urgent shipment to an evidence-backed email to the platform's account manager.
5. **Pause ads** on the empty stores, and resume them when stock returns.
6. **Learn** which causes, stores and products keep repeating.

Low-risk actions run on their own. Anything that costs money or speaks for the brand waits for one human click.

Klinto runs on a simulator of a quick commerce city in which stockout causes are injected on purpose, so every decision is scored against the known right answer.

**[Live demo](https://klinto-eta.vercel.app)**: press "Run the live demo" and watch the agents work a cricket-final stockout. The backend runs on a small free server, so the first run can take a few seconds to start.

## Contents

- [Results](#results)
- [Architecture](#architecture)
- [The agents](#the-agents)
- [Case lifecycle and approvals](#case-lifecycle-and-approvals)
- [The simulator](#the-simulator)
- [Evaluation](#evaluation)
- [The console](#the-console)
- [Tech stack](#tech-stack)
- [Run locally](#run-locally)
- [Project structure](#project-structure)
- [Limits](#limits)

## Results

From a scored eval run on 14 Dec 2026 (`evals/results/latest-full-rules.json`): 55 scenarios with 59 injected causes, covering all six causes, their variants and stacked pairs on two platforms, and 72 scored cases. The investigator in this run is the rule-based classifier.

| Measure | Score |
|---|---|
| Right cause named first | 100% |
| Every cause right, including stacked pairs | 96% |
| Right party held responsible | 100% |
| Wrong blame | 0 |
| Actions aimed at the wrong platform | 0 |

Each scenario is replayed against the same customer demand under three responses:

| Response | Sales lost | Ad spend on empty shelves | Median hours to recover | Wrong actions |
|---|---|---|---|---|
| **Klinto** | ₹1,72,904 | ₹1,750 | 17 | 0 |
| Alert only | ₹12,39,442 | ₹91,881 | 65 | 63 |
| Do nothing | ₹14,02,045 | ₹1,03,480 | 72 | – |

Against an alert-only tool, Klinto recovered **₹10,66,538** in sales and spent **₹90,131** less on ads for empty shelves.

- **Klinto:** actions that need approval are approved by a simulated operator one hour after they are proposed.
- **Alert only:** what dashboard tools give a brand today. A person reads each alert 24 hours later and applies a generic fix: one day of stock from the brand's warehouse and a "please restock" email.
- **Wrong action:** an action that does not fit the injected cause, such as emailing the platform when the brand was at fault.

## Architecture

```mermaid
flowchart LR
    SIM["<b>Simulator</b><br/>SimPy world: dark stores,<br/>platform hubs, brand warehouses,<br/>POs, ads, counterparts"]
    DB[("<b>PostgreSQL</b><br/>world facts and<br/>agent records")]
    TRUTH[("<b>truth schema</b><br/>injected causes,<br/>hidden from agents")]
    AG["<b>Agents</b><br/>Monitor, Investigator,<br/>Resolver, Communicator,<br/>Ads controller, Learner"]
    G{{"<b>Guardrails</b><br/>tool allowlists,<br/>risk tiers,<br/>human approval"}}
    API["<b>FastAPI</b><br/>REST + WebSocket"]
    WEB["<b>Next.js console</b><br/>map, cases, approvals,<br/>Ask Klinto"]
    EV["<b>Eval harness</b><br/>3 policies<br/>per scenario"]
    GATE["<b>CI gate</b><br/>fails below<br/>baseline"]

    SIM -- "hourly facts" --> DB
    SIM -- "injected causes" --> TRUTH
    DB -- "signals" --> AG
    AG -- "cases, evidence,<br/>proposals" --> DB
    AG --> G
    G -- "shipments, ad changes,<br/>emails, tickets" --> SIM
    DB --> API
    API <--> WEB
    DB --> EV
    TRUTH --> EV
    EV --> GATE
```

Only the eval harness can read the `truth` schema. The agents, the API and Ask Klinto never query it, and a test fails if Ask's code names it.

## The agents

Every simulated hour the orchestrator runs the agents in turn. Each agent can only call the tools on its own allowlist.

```mermaid
sequenceDiagram
    autonumber
    participant S as Simulator
    participant M as Monitor
    participant I as Investigator
    participant R as Resolver
    participant C as Communicator
    participant A as Ads controller
    participant H as Human

    S->>M: one hour of stock and sales
    M->>M: forecast, flag stockouts and predicted stockouts
    M->>I: one case per product and platform
    I->>I: compute signals, classify cause, check evidence rows
    I->>R: cause, confidence, responsible party
    A->>S: pause ads on empty stores (auto)
    R->>R: plan fix, OR-Tools splits scarce stock
    R->>C: draft email or ticket with data rows attached
    C-->>H: shipment and platform email wait for approval
    H->>R: approve (named person)
    R->>S: urgent shipment
    C->>S: email to account manager
    S-->>C: reply: agreed, or asks for more evidence
    A->>S: resume ads when stock returns
```

| Agent | Role |
|---|---|
| **Monitor** | Flags stockouts and predicted stockouts using a statsforecast forecast of city demand split by store share, and groups related alerts into one case. Read only. |
| **Investigator** | Plain code computes the signals (warehouse stock, last shipment, PO status, sales against forecast, listing flags, QC results). A rule classifier or Claude names the cause, confidence and responsible party. Every evidence row is checked to exist. |
| **Resolver** | Plans the fix for the cause. Stock allocation comes from an OR-Tools optimizer, never from the language model. |
| **Communicator** | Drafts emails to the platform account manager and logistics partner, and support tickets, attaching the data each counterpart needs. |
| **Ads controller** | Pauses ads per store and product while the product is out, and resumes them on recovery. |
| **Learner** | Writes a weekly report: recurring causes, fragile stores and products, and how quickly each counterpart responds. |

### How each cause is told apart and fixed

| Cause | Signal | Fix | Responsible |
|---|---|---|---|
| Brand shipped too little | Platform warehouse also empty, last shipment short | Urgent shipment, or move stock from another city | Brand |
| PO problem | PO raised but unfilled, or delivery slot missed | Chase the PO, rebook the slot, alert logistics | Brand |
| Platform not moving stock | Warehouse has stock, dark stores do not; reorder level too low | Email the account manager with evidence | Platform |
| Demand spike | Sales far above forecast (cricket match, festival, rain) | Raise the next order, update the forecast | Nobody |
| Listing problem | Delisted, not serviceable, or phantom stock | Raise a platform ticket with data attached | Platform |
| Rejected at warehouse | Failed QC, short shelf life, damaged packaging | Flag the batch, arrange a replacement | Brand |

## Case lifecycle and approvals

```mermaid
stateDiagram-v2
    [*] --> open: Monitor groups alerts
    open --> investigating: Investigator starts
    investigating --> awaiting_approval: fix needs a human
    investigating --> resolving: fix is low risk
    awaiting_approval --> resolving: approved
    resolving --> recovered: stock is back
    recovered --> [*]
```

Guardrails are enforced in code, not in prompts:

```mermaid
flowchart TD
    P["Agent proposes an action"] --> T{"Risk tier"}
    T -->|"auto: pause or resume ads, ticket,<br/>PO chaser, batch flag, forecast update"| X["Executed and logged"]
    T -->|"needs approval: urgent shipment,<br/>platform or logistics email"| Q["Waits as proposed"]
    Q --> N{"Named human approves?"}
    N -->|yes| X
    N -->|rejected| RJ["Rejected and logged"]
    N -->|"not yet"| SP["Superseded when a newer plan<br/>replaces it, or the case<br/>recovers first"]
```

- The database and the executor both refuse an approval without a person's name, and no agent can approve its own action.
- Every signal, tool call, decision and approver is written to the audit log with a timestamp.

## The simulator

There is no public API for quick commerce platform data, so Klinto runs on its own simulator: one city (Bengaluru), 15 products from an invented brand, and two invented platforms.

| | SwiftCart | Minuto |
|---|---|---|
| Dark stores | 20 | 10, in the same neighbourhoods |
| Store refills | 3 trucks a day, 2 hours on the road | 4 trucks a day, 3 hours on the road |
| Brand delivery slots | 2 hours long, booked 18 hours ahead | 1 hour long, booked 12 hours ahead |
| Account manager | Acts on reorder data | Wants reorder data and recent sales |

Demand follows an hourly profile per store and product, with noise and events. A scenario file injects one or two causes on chosen products, stores and hours. The simulated counterparts agree to a request only when it carries the right evidence.

## Evaluation

```mermaid
flowchart LR
    CAT["Scenario catalogue<br/>ci: 19 scenarios<br/>full: 55 scenarios"] --> RUN["Run each scenario<br/>under three policies"]
    RUN --> K["Klinto"]
    RUN --> AO["Alert only"]
    RUN --> DN["Do nothing"]
    K --> SC["Score against the<br/>injected truth"]
    AO --> SC
    DN --> SC
    SC --> RES["Results JSON:<br/>cause accuracy, responsibility,<br/>sales lost, ad spend, wrong actions"]
    RES --> CHK{"Any score below<br/>evals/baseline.json?"}
    CHK -->|no| PASS["CI passes"]
    CHK -->|yes| FAIL["CI fails"]
```

GitHub Actions runs the tests and the `ci` eval set on every push. Evals use their own database, separate from the tests.

## The console

- **Live map** of every dark store, coloured by stock status, with truck routes from the platform hub.
- **Cases** board and case drawer: cause, confidence, evidence, proposed fix, and the Approve control.
- **Ask Klinto:** plain-language questions about a run or a case, answered from read-only queries, with streamed replies. It runs in a read-only database transaction, treats inbound email text as untrusted, stays on the current run, and is rate limited.
- **Shuffle:** runs a random hidden problem, so you can watch the agents solve a case without knowing the answer.
- **Insights and Ads:** sales lost, recurring causes, fragile stores, paused campaigns and money saved.
- **Evals:** scores per cause against both baselines.

### The two-minute demo

1. Press **Run the live demo**. The city opens two hours before a cricket final; six stores are already at risk because the platform quietly lowered their reorder levels.
2. The match starts, snack and cola demand quadruples, and stores turn red.
3. Open **Cases**. The chips and nachos cases read "demand spike plus reorder level too low" and name the platform as responsible.
4. Ads on the empty stores are already paused. Approve the platform email and the urgent shipment.
5. The account manager replies, stock returns, and the case moves to Recovered.

## Tech stack

| Layer | Tools |
|---|---|
| Agents and simulator | Python 3.12, Anthropic SDK (Claude Sonnet 5.5 and Haiku 5.5), SimPy, NumPy |
| Forecasting and optimisation | statsforecast, Google OR-Tools |
| Data | PostgreSQL with plain SQL migrations |
| API | FastAPI, WebSockets |
| Frontend | Next.js, TypeScript, Tailwind CSS, MapLibre GL, deck.gl, Recharts |
| Ask Klinto | Google Gemini, or Claude, with read-only tools |
| Optional services | Temporal (durable case workflows), Langfuse (tracing), Resend (email), Clerk (sign-in) |
| Quality | pytest, ruff, GitHub Actions eval gate |

## Run locally

Requires [uv](https://docs.astral.sh/uv/), Node.js and PostgreSQL.

```bash
cp .env.example .env              # set DATABASE_URL, TEST_DATABASE_URL, EVAL_DATABASE_URL
uv sync
uv run python -m db.migrate
```

Start the API and the web app in two terminals, then open http://localhost:3000:

```bash
uv run uvicorn api.app:app --port 8000
cd web && npm install && npm run dev
```

Without API keys, the agents run on rules and templates. Optional keys, all listed in `.env.example`:

| Variable | Enables |
|---|---|
| `ANTHROPIC_API_KEY` | Claude for investigation, emails and counterpart replies |
| `GEMINI_API_KEY` | Ask Klinto on Gemini |
| `LANGFUSE_*`, `RESEND_*`, `TEMPORAL_ADDRESS`, `CLERK_JWKS_URL` | Tracing, email relay, durable workflows, sign-in |

Tests and evals:

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .

uv run python -m evals run --set ci                  # 19 scenarios, about 8 minutes
uv run python -m evals run --set full                # 55 scenarios, about 20 minutes
uv run python -m evals check evals/results/latest-ci-rules.json
```

Deployment (Neon, Northflank and Vercel) is covered in [docs/deploy.md](docs/deploy.md), and the full design in [docs/architecture.md](docs/architecture.md).

## Project structure

```
sim/      simulator: world model, demand, platform rules, cause injector, counterparts
agent/    orchestrator, agents, tools and guardrails, optimizer, forecasting
api/      FastAPI app, WebSocket updates, approvals, Ask Klinto
evals/    scenario catalogue, scoring, baselines, CI entry point
web/      Next.js landing page and console
db/       SQL migrations
deploy/   Railway configs and the read-only database role
docs/     architecture and deployment guides
```

## Limits

- The city, the platforms and the brand are simulated. Klinto competes on the agent's reasoning and actions, not on real data.
- The counterparts follow rules written for the simulator.
- The published scores use the rule-based investigator. The Claude investigator has not been scored yet.
- A demand spike lasting only a few hours gains little from new stock, because it lands after the spike; there, the saving is in paused ads.
