# Deployment preparation (not executed)

This document describes how to deploy Rehla Guide safely. Nothing here has
been run against a real staging or production environment. Treat every step as
a checklist that requires an owner and an approval before execution.

## 1. Architecture

- **Backend**: FastAPI (`backend/main.py`), served by Uvicorn, reachable only
  through TLS at the edge. It talks to PostgreSQL (Supabase), Supabase Auth /
  Storage, Groq, Chroma, OSRM, Nominatim, and Frankfurter.
- **Frontend**: static Vite build in `frontend/dist`, served by a web server or
  CDN. It does not hold Supabase keys; it calls the backend API.
- **State**: PostgreSQL is the source of truth for places, chats, ingestion
  review history, and LangGraph checkpoints. Chroma holds vector indexes and
  must use a persistent directory or server that is backed up separately.

## 2. Install and build

Backend (Python 3.11 is the verified local version):

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
python -m pip install -r backend/requirements-ingestion.txt   # optional Excel
python -m pip install -r backend/requirements-rate-limit.txt  # only for Redis
```

Frontend:

```bash
cd frontend
npm ci
npm run build
```

Deploy `frontend/dist` as static files. The API base URL is set at build time
with `VITE_API_URL`; leave it empty only when a reverse proxy forwards `/api`
to the backend.

## 3. Environment

Start from `backend/.env.example`. Required for the API to run:

| Variable | Notes |
|---|---|
| `DATABASE_URL` | Production/staging PostgreSQL DSN. Never commit it. |
| `SUPABASE_URL` | Project URL used to verify access tokens. |
| `SUPABASE_ANON_KEY` | Backend sign-in helper. |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only; never expose to the frontend. |
| `GROQ_API_KEY` | LLM provider key. |

Operational variables are documented in
[`local-development.md`](local-development.md): `CORS_ORIGINS`,
`RATE_LIMIT_BACKEND`, `REDIS_URL`, `RATE_LIMIT_FAIL_OPEN`, `OSRM_BASE_URL`,
`GEOCODE_COUNTRY_CODES`, and the ingestion Chroma variables.

Rules:

- Store secrets in the platform secret manager, not in the image or repository.
- Use a **separate** `REHLA_STAGING_DATABASE_URL` for importer apply mode. The
  importer refuses to fall back to `DATABASE_URL` and refuses a target with the
  same host/port/database.
- Leave `REHLA_ALLOW_PRODUCTION_CHROMA=0` until a production vector write is
  explicitly approved.
- Set `CORS_ORIGINS` to the exact frontend origin(s). Wildcards are not used.

## 4. Start the API

```bash
python -m uvicorn main:app --app-dir backend --host 0.0.0.0 --port 8000
```

Run it under a process supervisor (systemd, container orchestrator, or similar)
with a non-root user, restarts on failure, and a request timeout at the proxy.
If multiple workers are used, switch `RATE_LIMIT_BACKEND=redis`; the memory
backend is per-process and is not a shared limit.

Health and readiness:

- `GET /healthz` is liveness only and must not touch external services.
- `GET /readyz` checks PostgreSQL and returns `503` when the database is
  unavailable.

Point the load balancer at `/readyz`, not `/healthz`, before sending traffic.

## 5. TLS, proxy, and CORS

- Terminate HTTPS at the proxy/CDN and redirect HTTP to HTTPS.
- Forward the real client IP and ensure the rate limiter reads the header your
  proxy sets and strips client-supplied copies (see `rate_limiting.md`).
- Serve the frontend and API from the same site, or list the exact frontend
  origin in `CORS_ORIGINS`.
- Do not enable debug endpoints in production (`ENABLE_DEBUG_ENDPOINTS` unset
  or `false`).

## 6. Database and migrations

- Back up before any schema change: `pg_dump --format=custom`.
- Apply `000_preflight_checks.sql` first (read-only), then `002` and `003`
  only on a verified isolated staging database. See
  [`migration-plan.md`](migration-plan.md).
- `001_chat_thread_owner.sql` adds chat ownership and is idempotent.
- There is no automatic down migration. The only complete rollback is restoring
  the pre-migration backup.
- Keep connection pooling/PgBouncer in mind: the LangGraph checkpointer and
  application sessions both use PostgreSQL. Verify pool limits against the
  provider's connection cap.

## 7. Chroma persistence

- Set `CHROMA_PERSIST_DIR` to a durable volume (or run a Chroma server) and
  include it in backups.
- The ingestion sync uses `REHLA_INGESTION_CHROMA_COLLECTION`
  (`rehlaai_ingestion_dev` by default) and refuses production-looking names
  unless `REHLA_ALLOW_PRODUCTION_CHROMA=1` is explicitly set.
- Test a restore of both PostgreSQL and the Chroma directory. A PostgreSQL
  backup alone does not rebuild the vector index.

## 8. Logging and monitoring

- Emit structured application logs to the platform log sink; never log tokens,
  passwords, DSNs, or full request bodies containing credentials.
- The importer sanitizes staging connection metadata and suppresses SQLAlchemy
  exception text that can embed a DSN.
- Alert on: `/readyz` failures, 5xx rate, auth 401/403 spikes, rate-limit 503s,
  ingestion batch `failed`, and Chroma `sync_status = failed` or `partial`.
- Add uptime checks for `/healthz` and `/readyz` and a synthetic chat request
  against a dedicated non-production account.

## 9. Recovery

1. Restore PostgreSQL from the most recent verified backup.
2. Restore the Chroma persistence directory from the matching backup.
3. Re-run `/readyz`, then a read-only smoke test (list chats, retrieve a place).
4. Re-run ingestion sync only for batches whose `sync_status` is not `in_sync`;
   do not re-import the dataset.
5. If a migration was interrupted, inspect the schema before re-running; the
   SQL files are idempotent only after a completed run.

## 10. CI

`.github/workflows/ci.yml` runs backend tests against SQLite, a Python compile
check, and the frontend production build on pushes and pull requests. It does
not deploy and has not been executed in this environment. A real staging job
must inject secrets through the CI secret store and must never run importer
apply mode automatically.

## 11. Go-live gates

Do not deploy until all of these are true:

- A verified, physically isolated staging database exists and migrations 002
  and 003 have been applied there.
- Supabase Auth, Groq, OSRM, Nominatim, Frankfurter, PostgreSQL, and Chroma
  have been tested live from the deployment network.
- RLS and Data API exposure have been reviewed on the Supabase project.
- Backups and a restore drill have succeeded.
- The pre-push verdict in `PRE_PUSH_REPORT.md` is reviewed and the staging
  evidence above exists.
