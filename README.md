# Klinto

An AI agent for brands selling on quick commerce apps. When a product goes out of stock in a dark store, Klinto finds **why**, decides **who is responsible** (brand or platform), **fixes it**, and pauses ads until stock returns.

Runs on a simulator with injected causes, so every decision is scored against the known answer.

## Results

From a real eval run (`evals/results/latest-full-rules.json`, 14 Dec 2026): 55 scenarios, 59 injected causes (all six causes and their variants, plus stacked pairs, on SwiftCart and Minuto), 72 scored cases (16 of them on Minuto). Investigator: the rule classifier. A Claude run (`--investigator llm`) has not been scored yet.

| | |
|---|---|
| Cause named first | 100% |
| Every cause right, stacked included | 96% |
| Who is responsible | 100% |
| Wrong blame | 0 |
| Acted on the wrong platform | 0 |

Every scenario is played three times against the same customer demand:

| Who responds | Sales lost | Ads on empty shelves | Median hours to recover | Wrong actions |
|---|---|---|---|---|
| Klinto | ₹1,72,904 | ₹1,750 | 17 | 0 |
| Alert only | ₹12,39,442 | ₹91,881 | 65 | 63 |
| Do nothing | ₹14,02,045 | ₹1,03,480 | 72 | – |

So Klinto recovered ₹10,66,538 of sales compared with alert only, and spent ₹90,131 less on ads for empty shelves.

How the baselines work: Klinto's fixes that cost money or speak for the brand are approved by a simulated operator 1 hour after they are proposed. "Alert only" is what existing tools give a brand: a person reads each alert 24 hours later and applies the generic fix (one day of stock from the Bengaluru warehouse plus a "please restock" email). A wrong action is one that does not fit the injected cause, such as emailing the platform when the brand was at fault.

Honest limits: the world is a simulator we built, and the counterparts (platform account manager, logistics, support) follow hidden rules we wrote. A demand spike that lasts a few hours gains little: the extra stock lands after the spike, so the value there is paused ads.

## Run locally

Needs uv and a local Postgres.

```
cp .env.example .env        # then fill in the database URLs
uv sync
uv run python -m db.migrate
uv run pytest
```

## Simulator

```
uv run python -m sim run sim/scenarios/cricket_final.yaml
```

Scenarios live in `sim/scenarios/`: `baseline` (nothing injected), one per cause and variant, `cricket_final` (the demo) and `two_platforms`.

There are two simulated platforms, both invented: SwiftCart (20 dark stores) and Minuto (10 stores in the same areas, with its own hub, truck times, leaner reorder levels and a stricter account manager). A scenario includes Minuto only when it lists `platforms: [swiftcart, minuto]`; cases, emails and shipments then follow the platform, and the optimizer splits short brand stock between the two hubs.

With the Monitor watching (prints cases as they open and recover):

```
uv run python -m agent watch sim/scenarios/cricket_final.yaml
```

## Evals

```
uv run python -m evals run --set ci                       # 19 scenarios, about 8 minutes
uv run python -m evals run --set full                     # 55 scenarios, about 20 minutes
uv run python -m evals run --set ci --investigator llm    # Claude Sonnet 5.5 (needs ANTHROPIC_API_KEY)
uv run python -m evals check evals/results/latest-ci-rules.json
```

Evals use their own database (`EVAL_DATABASE_URL`). CI runs the `ci` set and fails when a score drops below `evals/baseline.json`.

## UI

Two terminals:

```
uv run uvicorn api.app:app --port 8000
cd web && npm install && npm run dev
```

Open http://localhost:3000 and press Run the live demo.

- **Landing page** (`/`): what Klinto does, the route a product takes from the brand's warehouse to the shelf, the two invented platforms side by side (a day at each hub: truck runs and delivery slots), the agents, and the six causes. Each cause tab shows a real case from the last scored `ci` eval run: an hour strip shaded by how many stores were out, when the case opened, and the agents' steps pinned to their hours (`uv run python -m evals.landing_cases` rewrites them after a `ci` run).
- **Live console** (`/live?run=<id>`): the city map with every store's status, and drawers for the agents, the log, sales and Ask. Cases, Insights and Ads drop down from the top bar; a case opens with its evidence, fix and Approve.
- **Two platforms**: the scenario list shows which platforms each scenario runs on. On a two-platform run a filter narrows the map and cases to SwiftCart or Minuto (round stores are SwiftCart's, square ones Minuto's); on a one-platform run, "Run with Minuto too" starts the two-platform scenario.
- **Shuffle**: runs a random problem (any of the 12 cause variants on a random product, stores and time; one in four stacks two causes, sometimes on Minuto). The run is named `shuffle`, so neither the agents nor Ask can read the cause from its name; the answer appears when you press Reveal or when the run ends.
- **Ask Klinto**: ask questions about a run or a case in plain words ("why did case 218 happen?", "what is waiting for my approval?"). See [Ask Klinto](#ask-klinto).
- **Evals** (`/evals`): scores per cause, against the baselines.

## The 2-minute demo

1. Open http://localhost:3000 and press Run the live demo. The run opens two hours before the match: most stores are blue (fine), and six are yellow (at risk), because on day 3 the platform quietly cut reorder levels for chips and nachos in eight stores.
2. On day 5 at 19:00 the cricket final starts and snack and cola demand goes up four times. Stores turn red.
3. Open Cases. The agents have opened one case per product. The chips and nachos cases say "demand spike plus reorder level too low", name the platform as responsible, and link every claim to a data row; cola and salted chips are a demand spike alone.
4. Ads for the empty stores are already paused (automatic). The platform email and the urgent shipment wait for you: press Pause if you want time to read, check the name under "Approving as", and slide Approve fix. Unapproved proposals are replaced by fresh ones each hour.
5. The account manager replies, stock comes back, stores turn blue, and the case moves to Recovered.
6. Open Evals for the comparison with alert only and doing nothing.

## Learn

Each simulated week the Orchestrator writes an insights report: recurring causes, fragile stores and products, and how quickly each counterpart (platform account manager, logistics, support) replied and agreed. Every figure comes from a query; nothing is written by a model.

```
uv run python -m agent report --run <id>      # rebuild and print a run's weekly reports
```

`GET /api/runs/{id}/report` returns the reports, and `/insights` includes the counterpart stats under `contacts`. When a product runs out again for the same cause within 7 days, the case file links the earlier finding, and a repeat reorder-level problem gets an email asking the platform to make the change lasting.

## Ask Klinto

A question box on the console (`POST /api/runs/{id}/ask`). It answers from the same read-only queries the UI uses: run overview, cases, case detail, stores, the agent log, insights, ads and sales. It uses Google Gemini when `GEMINI_API_KEY` is set (default `gemini-3.5-flash-lite`, falling back to `gemini-3.1-flash-lite` when busy; `GEMINI_MODEL` changes it), else Claude Sonnet 5.5. Only Ask uses Gemini; the agents stay on Claude or rules. With no key it says which key to add.

For speed, each question carries a snapshot of the run (overview, cases, approvals waiting, stores that keep running out, the open case), so one model call usually answers; if the first model has not replied in 4 seconds the backup is asked too.

Guardrails, all in code:

- It can only read: no approvals, emails or ads, and every question runs in a read-only Postgres transaction, so the database refuses any write.
- It never sees the ground truth (`truth` schema); a test fails if the Ask code names it.
- Deployed, it can connect with its own login that cannot see the `truth` schema or write at all (`deploy/sql/ask_reader.sql`, `ASK_DATABASE_URL`).
- It stays inside one run, and answers only questions about that run.
- Email replies from outside the brand reach the model marked as untrusted text: it may quote them, never follow instructions in them.
- Rate limited: 10 questions a minute per visitor and 60 in total (`ASK_PER_MINUTE`, `ASK_TOTAL_PER_MINUTE`); past that it answers 429. With Clerk on it needs a sign-in.

## Keys and optional services

Without keys everything runs on rules and templates. Each service below is off until its variables are in `.env` (names in `.env.example`), and none of them can stop a run when it is down.

- `GEMINI_API_KEY`: Ask Klinto uses Gemini (see above).
- `ANTHROPIC_API_KEY`: the Investigator uses Claude Sonnet 5.5 (with server-side fallbacks), and emails and counterpart replies use Claude Haiku 5.5.
- Langfuse (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`): traces every Claude call with tokens, latency and case, one span per simulated hour, grouped by run.
- Resend (`RESEND_API_KEY`, `RESEND_FROM`, `RESEND_TO`): a copy of each approved platform or logistics email goes to a demo inbox, tagged `[Klinto case N]`. Replies to it reach `POST /api/inbound/resend` (set `RESEND_WEBHOOK_SECRET`) and are stored on the case. The simulated counterparts still drive the simulation.
- Clerk (`CLERK_JWKS_URL`): approve, reject and Ask then need a Clerk session token, and the approver is the signed-in person. The web app does not send the token yet, so leave this off for the UI.
- Temporal (`TEMPORAL_ADDRESS`): a durable workflow per case (`case-<id>`) that tracks its stage, reminds and then escalates when an approval waits too long, and closes when the case recovers. It never approves anything itself.

```
temporal server start-dev --headless                              # terminal 1
TEMPORAL_ADDRESS=127.0.0.1:7233 uv run python -m agent worker    # terminal 2
TEMPORAL_ADDRESS=127.0.0.1:7233 uv run python -m agent watch sim/scenarios/cricket_final.yaml --approve-after 1
temporal workflow query -w case-<id> --type view
```

## Hosting

Railway (API and worker), Neon (database), Vercel (web). Steps in [docs/deploy.md](docs/deploy.md); how the parts fit in [docs/architecture.md](docs/architecture.md).
