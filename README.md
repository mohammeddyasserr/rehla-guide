# RehlaAI — Egypt AI Tourism Guide 🇪🇬

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white)
![Groq](https://img.shields.io/badge/LLM-Groq-F55036?logo=groq&logoColor=white)

Full-stack AI tourism guide for Egypt, with a React frontend and FastAPI backend.

For the end-to-end setup, test commands, database migration order and
troubleshooting, see [`RUN.md`](RUN.md). For the longer Windows walkthrough
(environment variables, tests, dry-run importer, health checks), see
[`backend/docs/local-development.md`](backend/docs/local-development.md).

## Run locally

### Backend

```bash
python -m pip install -r backend/requirements.txt
python -m uvicorn main:app --app-dir backend --reload --port 8000
```

The API is available at `http://localhost:8000`.

Configure these in `backend/.env` using `backend/.env.example` as a template:

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY` | API key for LLM-backed planning. |
| `DATABASE_URL` | PostgreSQL connection string for the Supabase database. Stores chat records and LangGraph checkpoints. |
| `SUPABASE_URL` | Supabase project URL (`https://<project-ref>.supabase.co`), used by backend Auth and Storage operations. This is not a Postgres connection string. Required for auth token verification. |
| `SUPABASE_ANON_KEY` | Public Supabase key used by the backend to sign users in. |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only key used for account creation and privileged Storage operations. Never expose it to the frontend. |
| `SUPABASE_JWT_SECRET` | Optional. Needed only for projects using legacy HS256-signed tokens. Newer asymmetric signing keys are fetched from `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`. |
| `DOCS` | Public URL of the Supabase Storage bucket used for place documents. Required for document listing and uploads. |
| `CORS_ORIGINS` | Optional comma-separated list of allowed frontend origins. Defaults to `http://localhost:5173`. |
| `ENABLE_DEBUG_ENDPOINTS` | Optional. Debug routes stay disabled unless this is `true` **and** the caller is an admin. |
| `RATE_LIMIT_BACKEND` | `memory` (default) or `redis`. Use Redis for multi-worker deployments. |
| `REDIS_URL` | Required when `RATE_LIMIT_BACKEND=redis`; install `backend/requirements-rate-limit.txt`. |
| `RATE_LIMIT_FAIL_OPEN` | Default `false`: return 503 if Redis is unreachable. |
| `RATE_LIMIT_CHAT_PER_MINUTE` | Chat requests per verified user per minute (default 60). |
| `RATE_LIMIT_AUTH_PER_MINUTE` | Signup/login attempts per client IP per minute (default 20). |
| `REHLA_INGESTION_CHROMA_COLLECTION` | Isolated collection for approved dataset sync (default `rehlaai_ingestion_dev`). |
| `REHLA_INGESTION_CHROMA_DIR` | Optional persistent directory for the ingestion Chroma store. |
| `REHLA_ALLOW_PRODUCTION_CHROMA` | Must stay `0` unless a production vector write is explicitly approved. |
| `REHLA_STAGING_DATABASE_URL` | Importer apply-mode target; never `DATABASE_URL`. |
| `REHLA_STAGING_CONFIRMED` | Must be `1` only after staging isolation is verified. |

Keep all Supabase keys and `SUPABASE_JWT_SECRET` in the backend environment. The frontend talks to the backend API and does not need Supabase credentials.

### Authentication and roles

Every chat endpoint requires `Authorization: Bearer <Supabase access token>` (the `access_token` of the signed-in user's Supabase session).

- The token is verified against Supabase Auth: signature, expiry, issuer (`<SUPABASE_URL>/auth/v1`), audience (`authenticated`), a user id in `sub`, and Supabase's `role` claim `authenticated`. Missing or invalid tokens get **401**.
- Access also requires the **application role `user`**, read only from the verified `app_metadata.role` claim. Accounts without it get **403**. `user_metadata` (editable by the user), request fields, and Supabase's built-in `role` claim (always `authenticated` for signed-in users) are never used as the application role.

Required Supabase configuration: `app_metadata` can only be written with the service role / admin API, so assign the role server-side. In the Supabase SQL editor:

```sql
-- Grant the chat role to an existing account
UPDATE auth.users
SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || '{"role": "user"}'::jsonb
WHERE id = '<user-uuid>';

-- Optional: give every new sign-up the "user" role
CREATE OR REPLACE FUNCTION public.assign_default_app_role()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  NEW.raw_app_meta_data := COALESCE(NEW.raw_app_meta_data, '{}'::jsonb) || '{"role": "user"}'::jsonb;
  RETURN NEW;
END;
$$;

CREATE TRIGGER assign_default_app_role
BEFORE INSERT ON auth.users
FOR EACH ROW EXECUTE FUNCTION public.assign_default_app_role();
```

The role is embedded in the access token when it is issued, so role changes apply after the user's session refreshes (at most one access-token lifetime).

### Chat API

All endpoints need a valid token and the `user` application role. Chats belong to the user who created them; another user's chat, or a chat that doesn't exist, returns **404**.

- `POST /chats` starts a chat or continues one when `chat_id` is provided. Request body: `{"message": "...", "chat_id": null}`. A new chat is owned by the authenticated user and gets a server-generated `chat_id` (returned in the response). When continuing, ownership is checked before the assistant runs.
- `GET /chats` lists the authenticated user's chats, most recently updated first: `chat_id`, `created_at`, `updated_at`, `last_message_role`, and `last_message_preview` (first 200 characters). Optional `limit`: default 20, max 100.
- `GET /chats/{chat_id}/messages` returns the chat's persisted user and assistant messages in chronological order. The optional `limit` returns the most recent messages; default 100, max 500.

The owner is always taken from the verified token, never from the request.

### Admin place API

Both endpoints require an access token whose verified `app_metadata.role` is `admin`. Create a place with `POST /admin/places` using a JSON request body. Upload one or more PDFs separately with `POST /admin/places/{place_id}/documents` using multipart form data and repeated `files` fields. The upload endpoint stores each PDF in Supabase Storage, indexes it, and appends its filename to the place's `documents` field. Omit closed weekdays from `opening_hours`.

Example `place_data` value:

```json
{
  "name": "Cairo Tower",
  "description": "Observation tower overlooking Cairo.",
  "city": "Cairo",
  "address": "Zamalek, Cairo",
  "category": {"main": "Entertainment", "subcategories": ["Landmark", "Observation Deck"]},
  "latitude": 30.0454,
  "longitude": 31.2247,
  "ticket_price": {"egyptian_adult": {"amount": 100, "currency": "EGP"}},
  "opening_hours": {"monday": {"open": "09:00", "close": "17:00"}},
  "is_active": true,
  "average_visit": 60
}
```

Place creation does not upload documents. For a document upload, the place's filenames are committed only after every supplied PDF has uploaded and indexed. On failure, the API rolls back the database transaction and attempts to remove completed uploads and index entries.

Mark fields as manually verified with `POST /admin/places/{place_id}/verify` and a body such as `{"fields": ["ticket_price", "opening_hours"]}`. An empty field list verifies the whole record. Dataset ingestion will flag later disagreements as conflicts instead of overwriting them.

### Keeping RAG prices and hours in sync

Editing a place through the admin API updates PostgreSQL only. The RAG `practical` chunk came from a static snapshot, so a stale price would keep answering questions even though the planner already used the new value. Regenerate it from the live row:

```powershell
cd backend
..\.venv\Scripts\python.exe -m scripts.sync_places_to_rag --check   # read-only drift report
..\.venv\Scripts\python.exe -m scripts.sync_places_to_rag --apply   # rewrite chunks + BM25
```

The sync rewrites only `{external_id}::practical::0` from `ticket_price` and `opening_hours`, carrying curated notes (confidence, sources, warnings) over. Overview/facts/accessibility chunks are untouched, and places without structured facts keep their curated chunk. Restart the API after `--apply` so its in-memory Chroma handle and BM25 index serve the new chunks. `--check` exits non-zero when drift exists, so it can run in CI.

### Continuous dataset ingestion

Admins can upload additional tourism datasets (JSON, CSV, XLSX, or XLSM) through the admin UI or these endpoints:

- `POST /admin/ingestion/preview` — multipart `file`; parses, normalizes, deduplicates, and stores a detailed review batch. It writes **no** places and **no** Chroma rows.
- `GET /admin/ingestion/batches` — ingestion history.
- `GET /admin/ingestion/batches/{id}` — full report, items, conflicts, and sync status.
- `POST /admin/ingestion/batches/{id}/approve` — the only path that applies approved incremental changes. Conflicts default to keeping the existing value.
- `POST /admin/ingestion/batches/{id}/reject` — records rejection without writing places.
- `POST /admin/ingestion/batches/{id}/retry-sync` — retries failed Chroma synchronization without re-importing.

Repeated uploads of identical bytes return the same batch (`idempotent_replay`). New places are created inactive, matching the original importer's safe default; publish an approved place with `PATCH /admin/places/{id}` and `{"is_active": true}`. Approved places are mirrored into an isolated development collection (`rehlaai_ingestion_dev` by default); the sync guard refuses production-looking collection names unless `REHLA_ALLOW_PRODUCTION_CHROMA=1` is explicitly set.

Excel support is optional: `python -m pip install -r backend/requirements-ingestion.txt`.

### Database migration (chat ownership)

The project has no migration tool; chat tables live in the Supabase database behind `DATABASE_URL`. Apply `backend/migrations/001_chat_thread_owner.sql` once in the Supabase SQL editor (or with `psql "$DATABASE_URL" -f backend/migrations/001_chat_thread_owner.sql`). It is idempotent and:

- adds a nullable `chat_threads.owner_id uuid` (the Supabase `auth.users.id` of the owner);
- adds the index `ix_chat_threads_owner_updated (owner_id, updated_at)`.

Existing chats keep `owner_id = NULL`: they are preserved but no user can see or continue them. Assign an owner only from a trustworthy mapping (`UPDATE chat_threads SET owner_id = '<user-uuid>' WHERE thread_id = '<chat-id>';`).

The script also contains a commented, recommended step that enables Row Level Security on the chat tables so the browser's Supabase keys can't read them through the Data API. Review it before running.

### Database migration (place normalization)

`backend/migrations/002_places_normalization.sql` is additive and idempotent. It
adds `external_id`, `name_ar`, `description_ar`, the renamed `metadata` column,
`price_status`, and `hours_status`, plus duplicate/backfill checks. It does not
drop or rename user data destructively and uses `NOT VALID` checks so existing
rows are reviewed first.

Do not execute it until a **physically isolated staging database** has been
verified and the migration has been explicitly approved. Run the read-only
`backend/migrations/000_preflight_checks.sql` first, then follow
`backend/docs/migration-plan.md` for preflight, backup, validation, and rollback
limits. The importer refuses to use production credentials.

### Database migration (continuous ingestion, payloads, importance)

Apply these after 002, in order:

- `backend/migrations/003_continuous_ingestion.sql` — additive
  `ingestion_batches` and `ingestion_items` history/review tables. It does not
  import, approve, activate, or synchronize anything. Like 002, it must not be
  executed until an independently verified staging database and explicit
  approval are available.
- `backend/migrations/004_chat_message_payloads.sql` — stores the structured
  parts of an assistant turn (plan, budget, warnings, sources, language) so a
  reload renders the same reply.
- `backend/migrations/005_place_importance.sql` — adds nullable `importance`
  (1–5) and `must_see` columns with a range check. Seed the values with
  `python scripts/seed_place_importance.py`; all rows stay `verified: false`.

For a brand-new empty database, `staging_base_schema.sql` must run before 000.
The full ordered list and the seed/import commands are in [`RUN.md`](RUN.md).
See `backend/docs/migration-plan.md` for staging approval and rollback limits.

Deployment checklists (install, build, TLS/CORS, secrets, health checks,
backups, Chroma persistence, monitoring, and CI) are in
`backend/docs/deployment.md`. CI is defined in `.github/workflows/ci.yml`.

### Tests

Install the dev/test requirements first (`requirements-dev.txt` includes
`requirements.txt` and adds `pytest`/`httpx`):

```powershell
cd D:\rehla-guide-github
python -m pip install -r backend\requirements-dev.txt

cd backend
$env:DATABASE_URL = 'sqlite://'
$env:PYTHONPATH = (Resolve-Path .).Path
$env:PYTHONIOENCODING = 'utf-8'
python -m compileall -q .
python -m pytest -c pytest.ini .
```

Expected: `489 passed, 3 skipped` (the 3 skips are embedding tests gated by
`REHLA_RUN_EMBEDDING_TESTS=1`). The same suite can be run with `unittest` (see
the local-development guide).

Frontend tests and production build (Node 22.12+ is required by vitest 5):

```powershell
cd D:\rehla-guide-github\frontend
npm ci
npm test -- --run
npm run build
```

Expected: 6 tests in 3 files and a 35-module build. These commands match
`.github/workflows/ci.yml`.

### Conversation fuzzers and live probes

`tests/` contains the verification tools used for the hardening rounds. All of
them are read-only with respect to application data and create disposable QA
accounts; none reads or prints API keys.

```powershell
# Deterministic, in-process fuzz (temporary SQLite snapshot, no network).
python tests/fuzz_conversations.py --conversations 500

# Same conversation generator against the running backend on port 8000.
python tests/live_probe_fuzz.py --conversations 50

# Replay the three real-chat defect scenarios (A/B/C) and write raw transcripts.
python tests/live_probe_fix_round.py
```

The live scripts expect the backend to be healthy at `http://127.0.0.1:8000`
(`GET /readyz` returns `{"status": "ready"}`). Failures are appended to
`FUZZ_FAILURES.md` with a code-bug/data-gap classification, and raw replies are
written next to it as `LIVE_PROBE_TRANSCRIPTS.md` and
`FIX_ROUND_TRANSCRIPTS.md`. Those generated evidence files and `qa-artifacts/`
are git-ignored; regenerate them with the commands above rather than committing
large transcripts.

### Frontend

```bash
cd frontend
cp .env.example .env.local
npm ci
npm run dev
```

The example leaves `VITE_API_URL` empty so Vite proxies API requests to `http://localhost:8000` during development. Set it to the backend's base URL when the frontend and API are deployed separately. Open `http://localhost:5173`.
