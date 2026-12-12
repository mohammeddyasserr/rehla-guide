# RUN — Rehla Guide

Verified commands for a local Windows run and for the GitHub Actions checks.
The app is a FastAPI backend plus a React/Vite frontend. PostgreSQL (Supabase)
is required for the real app; the automated tests run on SQLite.

## 1. Prerequisites

| Tool | Version used in CI | Notes |
|---|---|---|
| Python | 3.11 | `backend/` is a source tree, not an installed package |
| Node.js | 22.12+ | vitest 5 requires Node 22.12+/24/26; Node 20 will fail |
| PostgreSQL | Supabase or local | only needed for the running app, not the test suite |
| Redis | optional | only for `RATE_LIMIT_BACKEND=redis` with multiple workers |

## 2. Environment files

From the repository root in PowerShell:

```powershell
Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env.local
```

Fill in `backend/.env`; these are the minimum values for the full app:

- `DATABASE_URL` — PostgreSQL/Supabase connection string.
- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` — Auth and
  Storage. The service-role key is server-only.
- `GROQ_API_KEY` — LLM planning. The deterministic fallback works without it.
- `DOCS` — public Supabase Storage bucket URL for place PDFs.

`CORS_ORIGINS` must be an explicit comma-separated list (default
`http://localhost:5173`). `*` is rejected at startup because the API enables
credentialed CORS. Leave `ENABLE_DEBUG_ENDPOINTS=false` normally; when `true`,
the debug routes still require an admin token and never return key values.

The frontend needs no Supabase key. `VITE_API_URL` can stay empty in
development; Vite proxies `/chats`, `/auth`, `/admin` and the health routes to
`http://localhost:8000`.

### Application roles

Every chat route needs a Supabase access token whose verified
`app_metadata.role` is `user`; admin/ingestion routes need `admin`. Grant the
role with the SQL shown in `README.md` ("Authentication and roles"). A
`user_metadata` role is ignored by design.

## 3. Backend

```powershell
cd D:\rehla-guide-github
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r backend\requirements-dev.txt

# Optional features:
python -m pip install -r backend\requirements-ingestion.txt   # XLSX/XLSM uploads
python -m pip install -r backend\requirements-rate-limit.txt  # Redis limiter
```

Run it:

```powershell
cd backend
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Check it:

```powershell
curl.exe http://127.0.0.1:8000/healthz   # {"status":"ok"} — process only
curl.exe http://127.0.0.1:8000/readyz    # {"status":"ready"} — database checked
```

`/readyz` returning 503 means the API is up but `DATABASE_URL` is unreachable.

## 4. Frontend

```powershell
cd D:\rehla-guide-github\frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`.

If `npm ci` fails on Windows with `EPERM ... esbuild.exe` (or
`rollup.win32-x64-msvc.node`), a `npm run dev` process is holding the file.
Stop that dev server before reinstalling, or run `npm ci`, the tests and the
build in a temporary copy of `frontend/`. Do not delete a live `node_modules`
while the dev server is running.

## 5. Database setup and migrations

The project has no migration tool. Apply the SQL files manually in order; all
of them are additive and idempotent.

For a **brand-new empty** database only:

```
staging_base_schema.sql          # tables/indexes for a fresh database
000_preflight_checks.sql         # read-only checks
001_chat_thread_owner.sql
002_places_normalization.sql
003_continuous_ingestion.sql
004_chat_message_payloads.sql
005_place_importance.sql
```

With `psql`:

```powershell
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/staging_base_schema.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/000_preflight_checks.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/001_chat_thread_owner.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/002_places_normalization.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/003_continuous_ingestion.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/004_chat_message_payloads.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/005_place_importance.sql
```

Never run the base schema against an existing/production database. Review
`backend/docs/migration-plan.md` before applying anything to staging.

Seed the checked-in data (from `backend/`):

```powershell
python scripts/seed_extra_places.py
python scripts/seed_place_importance.py
```

This adds the 9 extra thin-city places and the editorial importance values. It
does **not** create the 28 core places. Those come from the external
`rehlaai_rag_data_enhanced.json` dataset through the guarded importer:

```powershell
cd backend
python -m importers.run --source <path-to-rehlaai_rag_data_enhanced.json> --report ..\qa-artifacts\import-dry-run.json
```

Dry-run is the default and writes nothing. Apply mode requires
`REHLA_STAGING_DATABASE_URL`, `REHLA_STAGING_CONFIRMED=1`, `--apply --staging`,
and a non-default batch id; it refuses `DATABASE_URL`/production.

The RAG store (`backend/rag/chroma.sqlite3`) and BM25 index are generated and
git-ignored. A fresh clone therefore has an empty retrieval corpus until it is
restored/ingested; the app still runs, but guide answers fall back to "not
covered". The backend test suite does not need those files.

After editing place prices/hours, refresh the RAG practical chunks:

```powershell
cd backend
python -m scripts.sync_places_to_rag --check
python -m scripts.sync_places_to_rag --apply
```

Restart the API after `--apply` so its Chroma/BM25 handles use the new chunks.

## 6. Tests and CI-equivalent checks

Backend (SQLite, no network, no real keys):

```powershell
cd D:\rehla-guide-github\backend
$env:DATABASE_URL = 'sqlite://'
$env:PYTHONPATH = (Resolve-Path .).Path
$env:PYTHONIOENCODING = 'utf-8'
python -m compileall -q .
python -m pytest -c pytest.ini .
```

Expected: `489 passed, 3 skipped` (the 3 skips are embedding tests gated by
`REHLA_RUN_EMBEDDING_TESTS=1`).

Frontend:

```powershell
cd D:\rehla-guide-github\frontend
npm ci
npm test -- --run
npm run build
```

Expected: `6 passed` in 3 files and a 35-module production build. `npm ci`
also reports `0 vulnerabilities`.

These are the same commands as `.github/workflows/ci.yml`. The workflow runs
the backend on Python 3.11 and the frontend on Node 22.

## 7. Live probes and fuzzers (optional, require a running backend)

```powershell
python tests\fuzz_conversations.py --conversations 500   # in-process, deterministic
python tests\live_probe_fuzz.py --conversations 50       # against 127.0.0.1:8000
python tests\live_probe_fix_round.py                     # exact A/B/C replay
```

`/readyz` must be ready first. The generated `FUZZ_FAILURES.md`,
`LIVE_PROBE_TRANSCRIPTS.md`, `FIX_ROUND_TRANSCRIPTS.md` and `qa-artifacts/` are
git-ignored; regenerate them instead of committing them.

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `curl: (7) Failed to connect` on port 8000 | Backend is not running: `cd backend; python -m uvicorn main:app --host 127.0.0.1 --port 8000`. |
| `/readyz` → 503 | API is alive but `DATABASE_URL` is wrong/unreachable; check Supabase and network. |
| 401 on every chat | Missing/expired Supabase access token. |
| 403 after sign-in | Token is valid but `app_metadata.role` is not `user`/`admin`; set it server-side and refresh the session. |
| CORS error in the browser | Add the exact frontend origin to `CORS_ORIGINS`; `*` is intentionally rejected. |
| `'pytest' is not recognized` | Install the dev requirements: `python -m pip install -r backend\requirements-dev.txt`. |
| `'vitest' is not recognized` or Node engine error | Use Node 22.12+ and run `npm ci` again. |
| `npm ci` EPERM on `esbuild.exe` | Stop the running `npm run dev`, or install/build in a temp copy. |
| Import/upload endpoint returns 5xx | Check `DOCS`, Supabase Storage credentials, and `REHLA_INGESTION_CHROMA_*`; details are in the server log, not the API response. |

## 9. What is intentionally not automatic

- Database migrations are manual and must be reviewed; they are not run on
  startup.
- The importer applies only with explicit staging confirmation; the 28 core
  places are not recreated from the repo.
- Debug routes stay off unless `ENABLE_DEBUG_ENDPOINTS=true` **and** the caller
  is an admin.
- Generated QA evidence and local `.env*` files are never committed.
