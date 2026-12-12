# Local development (Windows PowerShell)

These commands were used to verify the repository on Windows. They assume the
repository is at `D:\rehla-guide-github`; change the paths if yours differs.

## 1. Prerequisites

- Python 3.11 (the verified interpreter is `Python 3.11`).
- Node.js 20+ with npm.
- Optional external services: PostgreSQL/Supabase, Redis, Groq, OSRM,
  Nominatim, and a local Chroma persistence directory.

Node.js is not always on `PATH` in this environment. If `node --version` fails,
prefix commands with the installed Node directory:

```powershell
$env:PATH = 'C:\Program Files\nodejs;' + $env:PATH
node --version
npm --version
```

## 2. Backend virtual environment

```powershell
cd D:\rehla-guide-github
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r backend\requirements.txt
```

Optional developer/test dependencies:

```powershell
python -m pip install -r backend\requirements-dev.txt
```

Optional Redis rate-limit backend:

```powershell
python -m pip install -r backend\requirements-rate-limit.txt
```

## 3. Backend environment

Copy the example and fill in real values locally. Never commit `.env`:

```powershell
Copy-Item backend\.env.example backend\.env
```

Required for a full run:

| Variable | Notes |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string for chats and checkpoints. |
| `SUPABASE_URL` | Project URL, used for Auth/Storage. |
| `SUPABASE_ANON_KEY` | Public anon key used by the backend auth flow. |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only key; never expose it to the frontend. |
| `GROQ_API_KEY` | Groq API key for the LLM agents. |
| `DOCS` | Public Supabase Storage URL used for place PDFs. |

Optional and operational variables:

| Variable | Default | Notes |
|---|---|---|
| `SUPABASE_JWT_SECRET` | unset | Only for legacy HS256 projects. |
| `CORS_ORIGINS` | `http://localhost:5173` | Comma-separated frontend origins. |
| `ENABLE_DEBUG_ENDPOINTS` | `false` | Debug routes require this **and** an admin token. |
| `RATE_LIMIT_BACKEND` | `memory` | Use `redis` for multi-worker deployments. |
| `REDIS_URL` | unset | Required when `RATE_LIMIT_BACKEND=redis`. |
| `RATE_LIMIT_FAIL_OPEN` | `false` | Default is fail-closed (503) if Redis is down. |
| `RATE_LIMIT_CHAT_PER_MINUTE` | `60` | Per verified user. |
| `RATE_LIMIT_AUTH_PER_MINUTE` | `20` | Per client IP. |
| `OSRM_BASE_URL` | public OSRM | Road routing endpoint. |
| `GEOCODE_COUNTRY_CODES` | `eg` | Nominatim country filter. |
| `CHROMA_PERSIST_DIR` / collection variables | see `rag/` | Use a **development** collection only. |

`REHLA_STAGING_DATABASE_URL` and `REHLA_STAGING_CONFIRMED=1` are required by
the importer's apply mode. The importer never falls back to `DATABASE_URL`; it
rejects a staging target with the same host/port/database as `DATABASE_URL`.
Set `REHLA_STAGING_EXPECTED_HOST` and `REHLA_STAGING_EXPECTED_DATABASE` to pin
the intended server before connecting. Do not run apply mode until staging
identity and physical isolation have been independently verified. Migration
preflight, backup, apply, and rollback limits are documented in
`backend/docs/migration-plan.md`.

## 4. Start the backend

```powershell
cd D:\rehla-guide-github
$env:PYTHONPATH = 'D:\rehla-guide-github\backend'
.\.venv\Scripts\python.exe -m uvicorn main:app --app-dir backend --reload --port 8000
```

Health checks:

```powershell
Invoke-RestMethod http://localhost:8000/healthz
Invoke-RestMethod http://localhost:8000/readyz
```

`/healthz` is liveness only. `/readyz` checks database connectivity and returns
503 when the database is unavailable.

## 5. Start the frontend

```powershell
cd D:\rehla-guide-github\frontend
Copy-Item .env.example .env.local
$env:PATH = 'C:\Program Files\nodejs;' + $env:PATH
npm install
npm run dev
```

Open `http://localhost:5173`. Leave `VITE_API_URL` empty for the Vite proxy, or
set it to the backend base URL when running them separately.

Production build check:

```powershell
npm run build
```

## 6. Tests

Backend suite (the command used for verification; CI runs the same one):

```powershell
cd D:\rehla-guide-github\backend
$env:PYTHONPATH = 'D:\rehla-guide-github\backend'
..\.venv\Scripts\python.exe -m pytest -c pytest.ini .
```

Older standalone `unittest` modules still run individually, but the pytest
command above is the complete suite.

Frontend unit tests and production build:

```powershell
cd D:\rehla-guide-github\frontend
$env:PATH = 'C:\Program Files\nodejs;' + $env:PATH
npm test -- --run
npm run build
```

Compile check:

```powershell
cd D:\rehla-guide-github
$env:PYTHONPATH = 'D:\rehla-guide-github\backend'
.\.venv\Scripts\python.exe -m compileall -q backend
```

Live conversation probes (the backend must be running; see sections 4-5):

```powershell
cd D:\rehla-guide-github
python tests/fuzz_conversations.py --conversations 500
python tests/live_probe_fuzz.py --conversations 50
python tests/live_probe_fix_round.py
```

## 7. Dataset dry run (no writes)

```powershell
cd D:\rehla-guide-github
$env:PYTHONPATH = 'D:\rehla-guide-github\backend'
.\.venv\Scripts\python.exe -m importers.run `
  --source D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json `
  --report "$env:TEMP\rehla_dry_run.json"
```

Dry run performs no database, Chroma, or activation writes. Verify the source
SHA-256 in the generated report before considering an import.

## 8. Continuous dataset ingestion

Administrators can upload additional tourism datasets through
`/admin/ingestion` (or the "Dataset uploads" panel in the admin UI). Supported
formats are JSON, CSV, XLSX, and XLSM. Excel support is optional:

```powershell
python -m pip install -r backend\requirements-ingestion.txt
```

Workflow:

1. `POST /admin/ingestion/preview` parses and normalizes the file, detects
   duplicates, and records a detailed review batch. It never writes places or
   Chroma rows.
2. Review conflicts for prices, hours, coordinates, and descriptions. Conflicts
   default to keeping the existing value; manually verified fields stay
   protected unless an administrator explicitly chooses the uploaded value.
3. `POST /admin/ingestion/batches/{id}/approve` applies only the approved
   incremental changes. New places are created inactive, matching the original
   importer's safe default; publish them with `PATCH /admin/places/{id}` and
   `{"is_active": true}` after review.
4. Approved rows are mirrored into the isolated development collection
   (`rehlaai_ingestion_dev` by default). If that fails, PostgreSQL remains
   authoritative and `POST /admin/ingestion/batches/{id}/retry-sync` retries the
   idempotent stable IDs.

Mark fields as manually verified with:

```powershell
POST /admin/places/{id}/verify
{"fields": ["ticket_price", "opening_hours"]}
```

An empty `fields` list verifies the whole record. Dataset ingestion will flag
any later disagreement as a `manual_verification` conflict instead of silently
overwriting it.

The ingestion tables are created by
`backend/migrations/003_continuous_ingestion.sql`. That migration is additive
and **must not be executed** until an independently verified, isolated staging
database is available and the migration is explicitly approved. It does not
import or approve any dataset by itself.

Never point `REHLA_INGESTION_CHROMA_COLLECTION` at a production collection.
The sync guard refuses collection names without `dev`, `staging`, or `test`
unless `REHLA_ALLOW_PRODUCTION_CHROMA=1` is set after explicit approval.

## 9. Common problems

- **`node`/`npm` not recognized**: add `C:\Program Files\nodejs` to `PATH` as
  shown above.
- **`ModuleNotFoundError: agent`**: set `PYTHONPATH` to the backend directory
  before running Python.
- **`/readyz` returns 503**: the database is unreachable. Check `DATABASE_URL`
  and network access; do not point it at production.
- **`RATE_LIMIT_BACKEND=redis` startup fails**: install
  `backend/requirements-rate-limit.txt` and set a reachable `REDIS_URL`.
- **Auth 401/403**: verify the Supabase token and that `app_metadata.role` is
  `user` or `admin`; the role is never accepted from the request body.
- **RAG/Croma unavailable**: use a development collection and local persistence
  directory. Never point local runs at the production collection.
