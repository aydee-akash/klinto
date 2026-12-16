# Deploying Klinto

Klinto is deployed on Neon (London), Northflank (API, Europe - West, nf-compute-20: 0.2 vCPU, 512 MB; the API peaks around 325 MB in a live run) and Vercel (web): https://klinto-eta.vercel.app. The Railway steps and `deploy/railway/` config are kept as an alternative but have not been tried.

| Part | Where | Config |
|---|---|---|
| Database | Neon (Postgres) | none |
| API (FastAPI, WebSocket, live run) | Railway, or Northflank (section 2b) | `deploy/railway/api.toml`, or `Procfile` |
| Temporal worker (optional) | Railway | `deploy/railway/worker.toml` |
| Temporal server (optional) | Railway, image `temporalio/temporal` | below |
| Web (Next.js) | Vercel | none |

Cost: Neon, Vercel and the Temporal CLI are free. Railway is about $5 a month for an always-on API. Claude is billed per use.

## 1. Neon

1. Create a project and copy its connection string (it ends in `?sslmode=require`).
2. Do not create test or eval databases there. Tests wipe their database, so they stay local and in CI.

## 2. Railway: the API

1. Create a service from the GitHub repo and set its config path to `deploy/railway/api.toml`.
   - Before each deploy, Railway runs `python -m db.migrate`.
   - Then it starts uvicorn on `$PORT`.
   - The health check is `/api/scenarios`.
2. Variables:
   - `DATABASE_URL`: the Neon string.
   - `WEB_ORIGIN`: the Vercel URL (CORS for the WebSocket).
   - `ANTHROPIC_API_KEY`: optional.
   - `GEMINI_API_KEY`: for Ask Klinto.
   - `ASK_DATABASE_URL`: the Neon string with the read-only Ask login (step 4).
   - Any optional service from `.env.example`.
3. Keep one replica. The live run lives inside the API process. (Ask's rate limit is kept in memory, so it is per replica too.)
4. After the first deploy has run the migrations, open Neon's SQL editor and run `deploy/sql/ask_reader.sql` with a new password in place of `CHANGE_ME`. It creates `klinto_ask_reader`: it can read the app's tables, cannot write, and cannot see the `truth` schema. Put that login in `ASK_DATABASE_URL` and redeploy.

## 2b. Northflank: the API (instead of Railway)

Northflank builds the app on its own servers with a buildpack, so no Dockerfile or local Docker is needed. The buildpack reads `pyproject.toml`, `uv.lock` and `.python-version` (3.12), and starts the app with the `Procfile` at the repo root: it applies the migrations, then starts uvicorn.

1. In Northflank, create a project in an Asia region (near Neon's Singapore), then **Create service → Combined service** from the GitHub repo, branch `main`.
2. Build: choose **Buildpack**, build context `/`.
3. Networking: port `8080`, HTTP, public.
4. Environment: `PORT=8080` plus the same variables as Railway above (`DATABASE_URL`, `GEMINI_API_KEY`, `WEB_ORIGIN`, later `ASK_DATABASE_URL`).
5. Resources: one instance. The live run lives inside the API process.
6. Health check (optional): HTTP `GET /api/scenarios` on port 8080.
7. Check `https://<service>.code.run/api/scenarios`, then use that domain for Vercel's `API_URL` and `NEXT_PUBLIC_WS_URL` (`wss://…/api/ws/live`).

## 3. Railway: Temporal (optional)

1. Add a service from the Docker image `temporalio/temporal`.
   - Start command: `server start-dev --ip 0.0.0.0 --db-filename /data/temporal.db --headless`.
   - Mount a volume at `/data`.
   - Expose port 7233 on the private network only.
2. Add a second service from the repo with config path `deploy/railway/worker.toml`.
   - Give it the same `DATABASE_URL`.
   - Set `TEMPORAL_ADDRESS=<temporal service>.railway.internal:7233`.
3. Set the same `TEMPORAL_ADDRESS` on the API service.

## 4. Vercel: the web app

1. Import the repo with root directory `web`. The build copies the MapLibre worker into `public/` itself (`prebuild`).
2. Environment:
   - `API_URL=https://<api>.up.railway.app`: the `/api` rewrite.
   - `NEXT_PUBLIC_WS_URL=wss://<api>.up.railway.app/api/ws/live`: the live socket.
   - `NEXT_PUBLIC_MAP_STYLE`: optional, a MapTiler style URL.
3. Put the Vercel URL in the API's `WEB_ORIGIN`.

## 5. Check

- `https://<api>.up.railway.app/api/scenarios` lists the scenarios.
- The Vercel site loads, "Run the live demo" starts a run, and stores change colour.
- With Temporal on, `temporal workflow list --address <host>:7233` shows `case-<id>` workflows.

## CI

- `.github/workflows/ci.yml` runs ruff, pytest and the eval gate on every push.
- From the Actions tab, "Run workflow" with `llm` ticked also scores the Claude Investigator on the ci set. This needs the `ANTHROPIC_API_KEY` repository secret and costs money, so it never runs on its own.
