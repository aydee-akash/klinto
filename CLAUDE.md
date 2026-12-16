# CLAUDE.md: Klinto

Project context and build guide for **Klinto**, a quick commerce stockout investigator. Read this before writing any code.

## 1. What we are building

Klinto is an AI agent that works for a consumer brand (FMCG or D2C) selling on quick commerce apps such as Blinkit, Zepto and Swiggy Instamart. Whenever the brand's product goes out of stock (or is about to) in a dark store, Klinto:

1. Detects the stockout.
2. Investigates **why** it happened.
3. Decides **who is responsible** (brand or platform).
4. Takes the **right fix** for that cause.
5. Pauses ads on the out-of-stock product until stock returns.
6. Learns which causes keep repeating.

One line: existing tools tell a brand *where* it is out of stock; Klinto tells it *why*, *who is responsible*, and *fixes it*.

The goal is a portfolio-grade, full-stack agentic project for recruiters: real-world scale, measurable results, a strong 2-minute demo.

## 2. Why this problem

- Quick commerce in India handles millions of orders a day across thousands of dark stores. Stockouts happen daily, store by store.
- Brands replenish every 24 to 48 hours, and much of the process still runs on manual purchase orders.
- Every stockout is a lost sale, often while the brand is still paying for ads on that product.
- A stockout can come from the brand's supply or from the platform's inventory, and brands and platforms argue over who is responsible.

## 3. Existing solutions and how we differ

| Tool | What it does |
|---|---|
| GobbleCube | Dark-store-level visibility of availability, pricing and search rank for many brands; alerts |
| SellerApp, MetricsCart | Availability dashboards per pin code or dark store |
| Actowiz | Scraping-based stockout detection, pauses losing ad campaigns |
| Fynd, Unicommerce | Purchase order and order handling automation |

Their pattern: detect, then show a dashboard or send an alert. A human finds the cause and fixes it.

What we do differently:

1. **Cause, not just stockout.** Every case is classified into one of six causes with linked evidence.
2. **Cause-specific action** across several systems (brand warehouse, PO, platform email, ads), not just alerts or ads only.
3. **Responsibility.** An evidence pack shows whether the brand or the platform caused it.
4. **Closed loop.** Confirms stock came back, measures sales recovered, learns repeat causes.
5. **Published accuracy.** Scored against an "alert only" baseline.

Honest limits: competitors have real data from hundreds of brands; we run on a simulator. We compete on the agent's reasoning and actions, not data.

## 4. The six stockout causes

| Cause | How the agent tells | Fix |
|---|---|---|
| Brand shipped too little | Platform warehouse also empty; last shipment short | Draft urgent shipment, or move stock from a slower city |
| PO problem | PO raised but unfilled, or warehouse delivery slot missed | Chase PO, rebook slot, alert logistics partner |
| Platform not moving stock | Warehouse has stock, dark stores do not; reorder level per store too low | Email platform account manager with evidence asking to raise reorder level |
| Demand spike | Sales far above forecast (ads, festival, rain, cricket match) | Raise next order, update forecast for that area |
| Listing problem | Delisted, not serviceable in area, or phantom stock | Raise platform ticket with data attached |
| Rejected at warehouse | Failed quality check, short shelf life, damaged packaging | Flag batch issue to brand warehouse, arrange replacement |

In every case: pause ads for that SKU in affected stores, resume when stock returns.

## 5. Agent flow

1. **Detect.** Watch stock and sales for every SKU in every dark store. Flag stockouts and predicted stockouts ("will run out by 7 pm"). Group related alerts into one case (30 stores out of one SKU in one city = one case).
2. **Investigate.** Gather evidence, classify the cause, give a confidence score. Output a case file: cause, confidence, evidence (every claim linked to an exact data row), sales lost so far.
3. **Resolve.** Run the fix for that cause.
4. **Approve.** Low-risk actions run automatically (pause ads, reminders, tickets). Actions that cost money or speak for the brand need one human click (shipments, stock transfers, emails to the platform). Everything is logged.
5. **Learn.** Track recurring causes, fragile stores and SKUs, responsive platform contacts. Weekly insights report.

### Agents

- **Orchestrator**: owns case state, hands work between agents.
- **Monitor**: detects and groups stockouts, predicts upcoming ones.
- **Investigator**: classifies the cause with evidence.
- **Resolver**: plans and executes the fix, calls the optimizer for stock moves.
- **Communicator**: drafts and sends emails to platform account managers and logistics partners, handles replies.
- **Ads controller**: pauses and resumes ads per store and SKU.

Each agent gets only the tools it needs. The Monitor cannot send emails. No agent can approve its own action.

## 6. The simulator

There is no public API access to platform data, and scraping the apps would likely break their terms. The whole project runs on a simulator we build. Every cause is injected, so the true answer is always known.

Contents:

- One city, about 20 dark stores, each with its own hourly demand pattern.
- One simulated platform at first (a second later), with a warehouse and per-store reorder levels.
- The brand's own warehouse, batches, shipments and purchase orders, with warehouse delivery slots.
- An ads system with spend and sales per store and SKU.
- About 15 SKUs.
- A **cause injector** that creates stockouts with a known cause (short shipment, low reorder level, demand spike from a fake cricket match, missed slot, listing error, rejected batch). Can stack two causes.
- **LLM personas** for platform account managers and logistics partners who reply to emails, with hidden constraints.

## 7. Evaluation

Every run is scored against the injected ground truth.

| Metric | Meaning |
|---|---|
| Cause accuracy | Did it find the real cause? |
| Time to resolve | Minutes from stockout to fix |
| Sales recovered | Versus doing nothing, and versus an "alert only" baseline |
| Ad money saved | Spend avoided on out-of-stock products |
| Wrong actions | e.g. emailing the platform when the brand was at fault; target close to zero |

The eval suite runs in CI. A change that lowers scores fails the build. Only report numbers from real runs.

## 8. Product screens

1. **Live map**: dark stores colored by stock status.
2. **Case queue**: each case with cause and confidence.
3. **Case detail**: evidence, proposed fix, approve or edit.
4. **Ads panel**: paused campaigns and money saved.
5. **Insights**: recurring causes, weak stores.
6. **Eval dashboard**: scores per cause type, across versions.

## 9. The 2-minute demo

Map is green. A fake cricket final starts and demand spikes. Some stores turn red. The agent opens a case, identifies "demand spike plus low reorder level", pauses ads, drafts the platform email and an urgent shipment. Approve. Stores turn green. Screen shows sales recovered versus the "alert only" baseline.

## 10. First version scope

- 1 city, 1 simulated platform, about 20 dark stores, 15 SKUs, all 6 causes.
- Add a second platform only after the core loop works.
- Later extensions (not now): shelf-life planning, full PO-to-delivery handling, voice calls to logistics partners.

## 11. Language split

- **Python**: agent orchestrator, simulator, optimizer, forecasting, eval harness, API.
- **TypeScript**: Next.js frontend.

All-TypeScript is possible (own simulation loop, HiGHS or a JS LP solver, hand-written exponential smoothing) but needs more custom code. Default to the split.

## 12. Tech stack

| Layer | Choice |
|---|---|
| LLM | Claude Sonnet 5.5 for investigation and planning; Claude Haiku 5.5 for cheap high-volume steps |
| Agent framework | Own lightweight orchestrator in Python with the Anthropic SDK |
| Workflow engine | Temporal (self-hosted), for long-running cases; add in week two |
| Simulator | Python, SimPy, NumPy |
| Database | Postgres on Neon (plain tables, no TimescaleDB) |
| Optimizer | Google OR-Tools |
| Forecasting | statsforecast |
| Email | Resend (send and receive) |
| Ads | Simulated ads API inside the simulator |
| Backend API | FastAPI with WebSockets |
| Frontend | Next.js, Tailwind, shadcn/ui |
| Map | MapLibre GL with deck.gl, MapTiler free tiles |
| Charts | Recharts |
| Auth | Clerk |
| Tracing | Langfuse |
| Evals | Own Python harness, run in GitHub Actions |
| Hosting | Vercel (frontend), Railway (API, workers, Temporal), Neon (database) |

Minimum to get a working version: Claude, Python orchestrator, SimPy simulator, Postgres, FastAPI, Next.js with MapLibre, eval harness. Temporal, Resend, Langfuse and Clerk come in week two.

## 13. Providers: free or paid

| Service | Status |
|---|---|
| Claude API | Paid (may be covered by Max plan monthly API credits) |
| Railway | Free (30-day trial with $5, then $1/month); Hobby $5/month for always-on |
| Neon | Free |
| Supabase (alternative) | Free (pauses after a week of inactivity) |
| Resend | Free |
| Clerk | Free |
| Langfuse | Free |
| Temporal | Free (self-hosted); Cloud is paid |
| Vercel | Free |
| GitHub Actions | Free (public repo) |
| MapTiler | Free |
| SimPy, NumPy, OR-Tools, statsforecast | Free |
| FastAPI, Next.js, Tailwind, shadcn/ui | Free |
| MapLibre, deck.gl, Recharts | Free |

Only real costs: Claude usage, and about $5/month for Railway when the demo must stay online. Keep LLM cost down with Haiku for simple steps, prompt caching, and capped eval runs.

## 14. Suggested repo layout

```
/sim        simulator: world model, demand, platform rules, cause injector, personas
/agent      orchestrator, agents, tools, guardrails, evidence tracking
/api        FastAPI app, WebSocket updates, approvals
/evals      scenario catalog, scoring, baselines, CI entry point
/web        Next.js frontend
/docs       architecture notes, README assets
```

## 15. Build rules

- Build the simulator first. Every other part is tested against it.
- The LLM never does allocation math. It calls the optimizer as a tool.
- Every claim in a case file links to the exact data row it came from.
- Guardrails (approval tiers, allowed actions per agent) are enforced in code, not prompts.
- Log every signal, tool call, decision and approver with timestamps.
- Never invent metrics. README and demo numbers come from real eval runs only.
- Keep the first version tight; do not add platforms or features before the core loop scores well.

## 16. Dev commands and environment

- Python 3.12 via uv (system Python 3.14 is too new for OR-Tools and statsforecast). No Docker on this laptop.
- Local Postgres from Homebrew: `klinto_dev` (app) and `klinto_test` (wiped by every test run; never point it at the app database). URLs in `.env`.
- `uv run python -m db.migrate`: apply plain-SQL migrations in `db/migrations/` (add `--test` for the test database).
- `uv run python -m sim run sim/scenarios/<name>.yaml`: simulate a scenario and print stockouts per SKU.
- `uv run python -m agent watch sim/scenarios/<name>.yaml`: simulate hour by hour with the Monitor running; prints cases as they open and recover.
- `agent watch` flags: `--investigator auto|rules|llm` (auto uses Claude when `ANTHROPIC_API_KEY` is set, else rules), `--approve-after <hours>` (a simulated operator approves proposals), `--test-db`.
- Evals use their own database `klinto_eval` (`EVAL_DATABASE_URL`), so they never collide with pytest. `uv run python -m evals run --set smoke|ci|full [--investigator rules|llm] [--only <name>] [--policies klinto,alert_only,do_nothing]` writes `evals/results/latest-<set>-<method>.json`; `uv run python -m evals check <result>` compares it with `evals/baseline.json` (the CI gate). Update the baseline only from a real run.
- Approvals: needs-approval actions (shipments, platform and logistics emails) wait in `actions` as `proposed` until `POST /api/cases/{id}/approve` with a person's name; the database and the executor both refuse an approval without one. Counterparts (platform AM, logistics, support) live in `sim/counterparts.py` with hidden rules; they agree only when the request carries the right evidence.
- Learn: the Orchestrator writes a weekly insights report per run (`insights_reports`, `agent/learn.py`); `uv run python -m agent report --run <id>` rebuilds them; `GET /api/runs/{id}/report`. A repeat of the same SKU and cause within 7 simulated days links the earlier finding as evidence (`source_table='findings'`). Learning must not add action kinds or change tiers: the eval scorer judges actions.
- Optional services, each off unless its env vars are set (names in `.env.example`) and never allowed to stop a run: Langfuse (`agent/tracing.py`), Resend (`agent/email_relay.py`, `POST /api/inbound/resend`; the simulated counterparts still drive the sim), Clerk (`api/auth.py`, approvals only; the web app does not send tokens yet), Temporal (`agent/workflows.py`, `agent/temporal_hooks.py`; `temporal server start-dev --headless` and `uv run python -m agent worker`, use `127.0.0.1` not `localhost`). Tests clear these env vars (autouse fixture in `tests/conftest.py`); evals and tests never send real email.
- Hosting (`docs/deploy.md`): live at https://klinto-eta.vercel.app. Web on Vercel (root `web`, `API_URL` and `NEXT_PUBLIC_WS_URL`); API on Northflank free tier (`klinto-api`, Europe - West, nf-compute-20 0.2 vCPU / 512 MB, buildpack, started by the root `Procfile`, which migrates then runs uvicorn on 8080; env `DATABASE_URL`, `GEMINI_API_KEY`, `PORT`, `WEB_ORIGIN`); database on Neon London (project `bold-tree-96365302`, linked in `.neon`; `.env` keeps it as `NEON_DATABASE_URL`, direct, while `DATABASE_URL` stays local; `neon link`/`env pull` overwrite `DATABASE_URL`, so restore it after). The API peaks near 325 MB in a live run, so 256 MB plans crash. `deploy/railway/*.toml` is an untried alternative. `docs/architecture.md` is the overview.
- Second platform "Minuto" (invented, like SwiftCart): a scenario opts in with `platforms: [swiftcart, minuto]` (default SwiftCart only; injections take `platform`). Minuto has 10 stores (`MN-*`), hub MN-BLR-MH1, its own truck times, leaner reorder levels, PO schedule and slots, and an account manager who needs sales rows as well before raising reorder levels. Cases are per SKU per platform; actions carry `platform`; scoring counts acting on the wrong platform as a wrong action. SwiftCart-only runs must stay byte-identical (each platform has its own RNG streams): check the pre-existing ci scenarios before and after any sim change. `sim/scenarios/two_platforms.yaml` shows both.
- Demand spikes: a spike with no public event, beside a cause that already explains the case, stays a note below REPORT_AT unless it is at least `SPIKE_STRONG_Z` standard deviations above forecast (low-volume platforms swing widely).
- Forecast is top-down: statsforecast on each SKU's city total, split to stores by share. Per-store fits were too noisy (many false alarms).
- UI: run the API (`uv run uvicorn api.app:app --port 8000`) and the web app (`cd web && npm run dev`, port 3000). Next proxies `/api` to 8000; the live WebSocket connects to 8000 directly.
- Web is Next.js 16 with Cache Components: read `web/node_modules/next/dist/docs/` before using unfamiliar APIs; URL hooks (`usePathname`, `useParams`) must sit inside `<Suspense>`. The console changes its URL state with `window.history.replaceState` (Next syncs `useSearchParams` in a transition). Any per-frame `setState` (the map clock) must go in `startTransition`, or it starves those URL updates and buttons stop responding.
- MapLibre's worker is copied to `web/public/` by the `predev`/`prebuild` scripts (bundlers cannot see it). Map tiles: OpenFreeMap (no key); set `NEXT_PUBLIC_MAP_STYLE` for MapTiler.
- UI design, after the Melius site: light dotted paper (#EEEEEC), ink #161616, orange #FF6B2C (brand and main action, always with ink text: white fails contrast) and light blue #A9D8F5 (second action, tags). Newsreader serif for headlines and big numbers, Instrument Sans for everything else, JetBrains Mono only for data (SKUs, stores, times, run and PO numbers, shelf counts); three weights (400, 500, 600); no tabular figures. Numbers shown on the landing page are real rows from scored eval runs, cited in code comments. White cards, dark ink pills (logo, nav, brief bar), dark dotted boards (`dots-dark`) for the agents and the globe. `/` is the landing page (turning card ring, typewriter brief bar, supply-chain globe via MapLibre globe projection, a two-platforms section (`platforms-section.tsx`: SwiftCart and Minuto side by side, every fact from `sim/config.py` and `sim/counterparts.py`, with a "Run both platforms" button), agents node canvas on the orange-to-blue `band`, six-causes folder with orange tabs (each cause shows a real case from the last scored ci run: an hour strip shaded by stores out, the case-open bracket and the agents' steps pinned to their hours, written to `web/src/components/landing/cause-cases.ts` by `uv run python -m evals.landing_cases`; rerun it after a ci eval run), dark close). `/live?run=<id>` is the console, kept quiet: a white top bar (logo, nav with the open-cases badge on Cases, run controls), the paper map below it (OpenFreeMap positron restyled: white roads, light-blue water), one plain status line top-left, Agents / Log / Sales / Ask buttons bottom-left and zoom plus fullscreen bottom-right, every map overlay 16px in from the edges. Those buttons, and a click on a store, open one white side drawer (`?panel=agents|log|sales|ask|store`, 1px border, no shadow, 8px button corners) that sits beside the map (below it on phones) and never covers it; the map zooms with its size. Sales lost and ad spend live in Insights only. Views pour down from the nav (`?view=cases|insights|ads`), a case drawer (`?case=<id>`); with no run it goes back to `/`. Evals is the only other page. Status on paper (validated, surface #EEEEEC): fine #2F86D6, at risk #C9A400 (always outlined, below 3:1), out #DF4A22; "orders failing" is out drawn hollow. Status always comes with an icon and a word. Every animation respects reduced motion. Landing call-to-action buttons are glow buttons (`.glow-btn` in `globals.css`, from a user reference): black pill, lit gradient rim, silver text; `glow-warm` (full orange-to-pale-blue rim) for the main action, `glow-cool` (full rim, blue with orange corners) for the second; the rim turns on hover and focus. The Uiverse slide button keeps its MIT credit comment. The loader is our own paper plane (`plane-loader.tsx`).
- Shuffle (the live run controls, `POST /api/live` with `scenario: "shuffle"`): `evals.catalog.shuffled(seed)` builds a random problem (any of the 12 cause variants on a random product, stores and timing, a third of those on Minuto with SwiftCart alongside; one in four stacks two causes). The run is named `shuffle` so nothing the agents or Ask Klinto read names the cause; the answer stays in the live run's memory and `GET /api/live` gives it only after `POST /api/live/reveal` or when the run ends.
- Ask Klinto (`api/ask.py`, `POST /api/runs/{id}/ask` with `question`, optional `case_id` and `history`): Google Gemini (the user's choice; `GEMINI_API_KEY`, default model `gemini-3.5-flash-lite` falling back to `gemini-3.1-flash-lite` when busy, `GEMINI_MODEL` to change; `google-genai` SDK) answers questions about one run, or Claude Sonnet 5.5 when no Gemini key is set, through read-only tools that wrap `api.queries` (overview, cases, case detail, stores, agent log, insights, ads, sales). It cannot act and never reads `truth`. With no key at all it returns 503 with a plain "add GEMINI_API_KEY" message, which the UI shows. Only Ask uses Gemini; the agents stay on Claude or rules. For speed, the Gemini path sends a facts snapshot (overview, cases, approvals waiting, stores that keep running out, the open case) with the question so one call usually answers; minimal thinking; if the first model has not replied in 4 s the backup is asked too (first round only). Guardrails in code: Ask runs in a read-only Postgres transaction (`ask.read_only`), on its own read-only login without `truth` access when `ASK_DATABASE_URL` is set (`deploy/sql/ask_reader.sql`, run once on Neon), inbound email text reaches the model under `untrusted_outside_text`, the system prompt keeps it to this run, and `/ask` is rate limited (`api/ratelimit.py`: `ASK_PER_MINUTE` 10 per visitor, `ASK_TOTAL_PER_MINUTE` 60 in total; 429 with Retry-After) and needs a Clerk sign-in when Clerk is on. Answers stream: `POST /api/runs/{id}/ask/stream` sends JSON lines (`tool`, `text`, then `done` or `error`; Gemini streams text, Claude's arrives whole), the hedge races on the first chunk, and the UI uses it (`/ask` stays for whole answers). UI: the Ask drawer on `/live` and an "Ask about this case" box in the case drawer (`components/ask-box.tsx`). The thread is kept per tab (sessionStorage); a question saved without its answer (drawer closed or page reloaded mid-answer) goes back into the input instead of showing unanswered; "New chat" clears the thread; a request is cancelled on unmount and gives up after 60 s with a message.
- The case drawer leads with a sales-lost card (hourly stores-out bars), four stat tiles, approval, progress, then cause, actions, store tiles (trouble first), one chart picked by buttons, and alerts plus log folded away. It closes with a genie into its board card when the board is open (`lib/genie.ts`: blank strips with one outline, the text fades in place), else a slide.
- UI parts that need later agents (cause, approvals, paused ads, eval scores) show honest empty states, never placeholder numbers. Drag-to-approve and the Approve button call `POST /api/cases/{id}/approve`, which arrives with the Resolver (M4).
- Check every UI change: screenshots at 1440 and 375 px, no horizontal scroll, axe scan with no WCAG A/AA violations.
- `uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .` must pass.
- Ground truth lives in the `truth` schema. Agent code must never query it; only `evals` reads it.
