# PRE-PUSH REPORT — Rehla Guide

Date: 2026-12-12
HEAD: `b31db12` (origin/main and origin/feature/rehla-updates)
Working tree: **143 uncommitted entries** (53 tracked files modified, 90
untracked files/directories). Nothing was committed, pushed, reset, cleaned,
or rewritten.

## 1. Verdict

# NOT READY

All code, CI, security, migration and documentation findings that can be fixed
locally have been fixed and verified. The **only blocking item** is the
required live I11–I19 rerun: the backend at `127.0.0.1:8000` was down for the
entire round (`curl` → HTTP 000 / connection refused), so the 50-conversation
live probe could not run. The previous live run (2026-12-11) and the latest
offline run both had **0 code bugs**, but that is not a substitute for the
required live rerun against the current code.

If the owner starts the backend and the live probe exits with **0 code bugs**,
the verdict becomes **READY WITH FIXES** (no code changes expected).

## 2. What was verified (raw output)

### 2.1 Backend — clean venv, exact CI environment

A fresh venv outside the repo installed `requirements-dev.txt` (including
`requirements.txt`), `requirements-ingestion.txt` and
`requirements-rate-limit.txt`. Run from `backend/` with
`DATABASE_URL=sqlite://`, `PYTHONPATH=backend`, `PYTHONIOENCODING=utf-8`:

```
python -m compileall -q .        -> COMPILEALL_RC=0
python -m pytest -c pytest.ini . -> 489 passed, 3 skipped, 8 warnings in 28.26s
                                    PYTEST_RC=0
```

The 3 skips are the embedding tests gated by `REHLA_RUN_EMBEDDING_TESTS=1`;
they skip the same way on Linux. The suite was rerun after uninstalling
`ortools` and the legacy `dotenv` distribution, proving neither is needed.
It was also rerun with the ignored RAG artifacts (`chroma.sqlite3`, BM25
corpus, manifest, UUID segments) temporarily moved out, to simulate a fresh CI
checkout: **489 passed, 3 skipped** again. The 263-document Chroma store was
then restored and verified (`embeddings=263`). CI therefore does not depend on
local RAG state; the running app does.

### 2.2 Frontend — clean install and Node 22

In a temporary copy of `frontend/` without `.env*`:

```
npm ci                 -> added 130 packages; 0 vulnerabilities; NPM_CI_RC=0
npm test -- --run      -> 3 files / 6 tests passed; NPM_TEST_RC=0
npm run build          -> 35 modules transformed; built in 682ms; NPM_BUILD_RC=0
```

The test/build were repeated with Node **22.24.0** (the CI version):

```
node 22 vitest         -> 3 files / 6 tests passed; TEST22_RC=0
node 22 vite build     -> 35 modules; built in 1.59s; BUILD22_RC=0
```

Running `npm ci` in the live tree hit Windows `EPERM` on `esbuild.exe` and
`rollup.win32-x64-msvc.node` because the owner's Vite server is running. Those
two files were left untouched, the rest of the clean `node_modules` was
restored, and the dev server was not restarted.

### 2.3 Empty database — migrations and seeds (real PostgreSQL)

A throwaway PostgreSQL server was created. `staging_base_schema.sql` and
`000`–`005` were each applied **twice** with no error. Seeds were run twice:

```
seed_extra_places.py       -> {'inserted': 9, 'skipped': 0, 'total': 9}
                              then {'inserted': 0, 'skipped': 9, 'total': 9}
seed_place_importance.py   -> {'updated': 5, 'skipped': 32}
                              then {'updated': 5, 'skipped': 32}
places=9 importance=5 must_see=0 activities=13
ingestion_batches=0 ingestion_items=0 chat_threads=0 chat_messages=0
```

Every migration is idempotent. The checked-in seeds do **not** reproduce the
full 37-place database: the 28 core places come from the external
`rehlaai_rag_data_enhanced.json` dataset through `python -m importers.run`
(dry-run by default). This is now documented in `RUN.md` and
`docs/DATA_COMPLETENESS.md`.

### 2.4 Secret scan

86 tracked files and all 102 commits were scanned for Groq/OpenAI/GitHub/Slack/
AWS/Google keys, private keys, credentialed DB URLs, bearer/JWT literals and
long secret assignments:

```
tracked_files=86
commits_scanned=102
findings=4   # all intentional fixtures in backend/test_chats_api.py
```

The four hits are the test file's deliberately wrong HMAC secret and its
"database URL is not a project URL" assertion (working tree lines 450/506;
commit `6f71651` lines 748/804). No real secret was found. Git history contains
only `.env.example`, never a real `.env`. Local ignored files (`backend/.env`,
`backend/.env.backup-*`, `backend/.env.staging.local`) contain real credentials
and remain ignored. Evidence: `qa-artifacts/secret_scan_2026-12-12.txt`.

### 2.5 Live readiness (blocking)

```
curl.exe http://127.0.0.1:8000/readyz
HTTP=000   (connection refused)
```

Start command given to the owner:

```
cd backend
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Then run:

```
python tests/live_probe_fuzz.py --conversations 50
```

The script generates 50 conversations (48 sampled + 2 forced country) and
covers I11–I19. Its generated evidence goes to the git-ignored
`FUZZ_FAILURES.md` / `LIVE_PROBE_TRANSCRIPTS.md`.

## 3. Security findings

Severity is for the current design; "Open" means the owner must decide/act.

| # | Severity | Status | File:line | Finding |
|---|---|---|---|---|
| S1 | **Medium** | **Fixed** | `backend/config/settings.py:12-26` | `CORS_ORIGINS=*` was accepted while credentialed CORS is always enabled. Wildcard is now rejected at import. |
| S2 | Low | **Fixed** | `backend/config/settings.py:6-9` | `main` read settings before `database` loaded `.env`, so CORS/debug values could be silently ignored. `.env` is now loaded first. |
| S3 | **High (conditional)** | **Open — owner** | `backend/migrations/001_chat_thread_owner.sql:29-31`; `docs/FINAL_READINESS_REPORT.md:472-474` | RLS on the `public` chat tables is not enabled/verified on the real Supabase project. With the project anon key, the Data API may read them. The backend connects as table owner and bypasses RLS, so policies must be tested. Required before public deployment. |
| S4 | **Medium** | **Open — owner** | `backend/services/rate_limit.py:3-7,163-166` | Default rate limiting is process-local memory. With multiple workers, each worker allows the full limit. Use `RATE_LIMIT_BACKEND=redis` + `REDIS_URL` for multi-worker production. |
| S5 | Low | **Open — accepted** | `backend/main.py:108-116`; `backend/services/api_keys_rotator.py:37`; `backend/routes/chats.py:106,370` | `/test_api_keys` is debug-flag + admin only and returns only key **names**; chat responses also include `apis_used` names to the owning user. No key values are exposed. Consider hiding names outside diagnostics. |
| S6 | Low | **Open** | `backend/routes/auth.py:177-181` | The login response returns access/refresh tokens without `Cache-Control: no-store`. POST responses are not normally cached, but adding `no-store` is cheap hardening. |
| S7 | Low | **Open** | `backend/routes/places.py:249-287` | Each PDF is capped at 25 MB, but the number of files per request is not capped; an admin can make a very large aggregate upload. Starlette's multipart limits bound fields, not total bytes. Add an aggregate cap if this matters. |
| S8 | Low | **Open** | `backend/routes/ingestion.py:36-72`; `backend/rag/ingestion/extractor.py:10-11,93-98` | Ingestion uploads are extension-checked and 25 MB-capped, but XLSX decompression and PDF parsing of admin-supplied files can consume CPU/memory. Admin-only; run behind request-size/time limits if exposed. |
| S9 | Info | **Verified clean** | `backend/services/auth.py:84-124`; `backend/routes/chats.py:142-145` | JWT signature/issuer/audience/exp/iat/sub verified, role only from `app_metadata.role`, chat ownership enforced before the graph and on every read. |
| S10 | Info | **Verified clean** | `backend/routes/ingestion.py:36-72`; `backend/routes/places.py:257-285` | Filenames sanitized with `Path(...).name`, PDF magic bytes and size checked, SQL parameterized, errors generic. No critical/high access-control defect found. |

Regression tests: `backend/test_security_access.py` (10 tests, 21 subtests)
covers 401/403 on ingestion/admin places/admin account, debug-route absence and
names-only behavior, and wildcard-CORS rejection;
`backend/test_rate_limit.py` adds a chat per-user 429 test.

## 4. CI findings

| # | Severity | Status | File:line | Finding |
|---|---|---|---|---|
| C1 | **High (CI would fail)** | **Fixed** | `.github/workflows/ci.yml:32-40` | The workflow installed only `requirements.txt`; `pytest`/`httpx` come from `requirements-dev.txt`, so a clean runner failed at the test step. It now installs `requirements-dev.txt`. |
| C2 | **High (CI would fail)** | **Fixed** | `.github/workflows/ci.yml:54-57` | Node 20 was pinned, but vitest 5.1.2 requires `^22.12 || ^24 || >=26`. Node 22 is now used and verified with 22.24.0. |
| C3 | Low | Open | `backend/requirements.txt:3` | `langgraph>=0.2` is unpinned; the clean venv resolved 1.1.10, the main env 1.3.3. Both pass. Pin it for fully reproducible CI if desired. |
| C4 | Low | Open | `.github/workflows/ci.yml` overall | Torch/transformers/chromadb make the backend install large; the 30-minute job timeout is probably enough but a cold run is the slowest path. |
| C5 | Info | Must add | `.github/`; `backend/pytest.ini`; `RUN.md` | These are currently untracked. They must be added in the owner's commit or CI will not exist/run with the intended config. |

## 5. Stale/dead code

Fixed in this round:

| File | Change | Why |
|---|---|---|
| `backend/requirements.txt:14` | Removed `dotenv==0.9.9` | Deprecated package that shadows `python-dotenv`; the code imports `dotenv` from `python-dotenv`. |
| `backend/requirements.txt:23` | Removed `ortools>=9.14,<10.0` | No production import; only a test stub imported it. |
| `backend/agent/graph/test_combined_turns.py:31-40` | Removed the `ortools` stub | No longer needed after the dependency removal. |
| `backend/agent/tools/itinerary_planning.py:14-17,230` | Removed `DEFAULT_CLUSTER_KM` | Dead duplicate of `PLANNER_CLUSTER_KM` in `planner_config.py`; `cluster_cities` reads the config. |
| `.gitignore:247-253` | Removed duplicate evidence entries | Same paths were ignored twice. |

Remaining pyflakes hygiene (20 production findings, no behaviour change; left
for a separate lint PR): unused imports/locals in
`agent/agents/orchestrator/agent.py:24`,
`agent/agents/scheduler/agent.py:6,663`,
`agent/tools/activities.py:15`, `agent/tools/budget.py:1-4`,
`agent/tools/city_registry.py:22`, `agent/tools/place_overview.py:14,17`,
`agent/tools/rag_tool.py:2`, `agent/tools/totals.py:247`,
`agent/tools/travel_table.py:16`, `rag/embeddings.py:17`,
`rag/eval/compare.py:21`, `rag/retrieval/dense.py:6`,
`rag/retrieval/hybrid.py:66`, plus an unnecessary f-string in
`agent/agents/collector/extraction.py:686`. About ten test-only unused imports
were also reported.

## 6. Data and deployment findings

| # | Severity | Status | Finding |
|---|---|---|---|
| D1 | **Medium** | Open — documented | A fresh DB from migrations + checked-in seeds has **9 places**, not 37. The 28 core places require the external `rehlaai_rag_data_enhanced.json` import. `RUN.md` gives the dry-run command. |
| D2 | **Medium** | Open — owner | All 37 places and 13 activities are still `verified: false`; prices/hours are shown as unknown rather than guessed. Human fact-checking is required before presenting the data as authoritative. |
| D3 | Low | Open — documented | `backend/rag/bm25_corpus.json` and `ingest_manifest.json` are git-ignored/generated. A fresh clone must build/restore the corpus; the app's sparse retrieval depends on it. |
| D4 | Info | Verified | Migrations `staging_base_schema` + 000–005 are idempotent; seeds are idempotent; chat/ingestion tables start empty. |
| D5 | Info | Verified | 9 cities, 37 places, 13 activities, 263-document corpus, 0 verified (live DB state from the Part A run). |

## 7. Completeness checklist

| Check | Result |
|---|---|
| Backend suite on clean CI venv | **PASS** — 489 passed, 3 skipped |
| `python -m compileall -q .` | **PASS** — 0 |
| Frontend `npm ci` / tests / build | **PASS** — 0 vulnerabilities, 6/6, 35 modules |
| Frontend on CI Node 22.24.0 | **PASS** — 6/6, 35 modules |
| CI workflow backend deps | **FIXED** |
| CI workflow Node version | **FIXED** |
| Security access-control review | **PASS** — no critical/high |
| Security regression tests | **PASS** — 10 tests/21 subtests + 429 test |
| CORS wildcard with credentials | **FIXED** |
| Secret scan — tracked tree | **PASS** — 0 real secrets |
| Secret scan — all 102 commits | **PASS** — 0 real secrets |
| Empty-DB migrations 000–005, applied twice | **PASS** |
| Seed idempotency | **PASS** |
| Docs (`RUN.md`, README, status, completeness) | **DONE** |
| Generated evidence kept out of git | **PASS** — `qa-artifacts/`, fuzz transcripts ignored |
| Live I11–I19 50-conversation fuzz | **BLOCKED** — backend down |
| RLS verified on real Supabase | **OPEN — owner** |
| Human verification of place/activity data | **OPEN — owner** |
| No commit/push/reset/clean | **PASS** — HEAD still `b31db12` |

## 8. Changed files (summary)

The 143 uncommitted entries are the pre-existing Part A/B hardening plus this
round's additions. The main groups:

- Backend: agent graph/collector/places/scheduler/validation/budget/RAG changes,
  routes/auth/chats/places/ingestion, services rate-limit/auth/rotator,
  models, config, `requirements*.txt`, `pytest.ini`, new tests, migrations,
  scripts, importers, data files.
- Frontend: App/UserWorkspace/AdminWorkspace/IngestionPanel, theme/art/markdown
  components, API client, tests, Vite config, package files.
- CI/docs: `.github/workflows/ci.yml`, `RUN.md`, README, `docs/TASK_STATUS.md`,
  `docs/FINAL_STATUS.md`, `docs/DATA_COMPLETENESS.md`,
  `docs/AUTONOMOUS_USER_TEST_REPORT.md`, this report.
- Generated evidence is **not** part of the commit: `qa-artifacts/`,
  `FUZZ_FAILURES.md`, `LIVE_PROBE_TRANSCRIPTS.md`,
  `FIX_ROUND_TRANSCRIPTS.md`, `TRIP_FLOW_TRANSCRIPTS.md`.

## 9. Owner decisions before pushing

1. **Start the backend and run the live probe** —
   `cd backend; python -m uvicorn main:app --host 127.0.0.1 --port 8000`, then
   `python tests/live_probe_fuzz.py --conversations 50`. If it exits 0 with
   `0 code bugs`, the verdict is READY WITH FIXES. If it reports code bugs,
   fix them and rerun; if it reports only data gaps, they are the known thin-data
   class.
2. **Decide on Supabase RLS (S3).** Enable and test policies on the real
   project before exposing the Data API; the backend bypasses RLS as owner.
3. **Decide on rate limiting (S4).** Use Redis if the API runs with more than one
   worker.
4. **Add the external 28-place dataset** if a fresh database must match the
   current 37-place database. The dry-run importer is safe; apply only to an
   isolated staging DB.
5. **Human-verify the data (D2).** All rows are still `verified: false`.
6. **Commit the new files.** `.github/`, `backend/pytest.ini`, `RUN.md`, and the
   new tests/scripts/migrations/docs are untracked; `git add` them explicitly.
   Do not add `.env*`, `qa-artifacts/`, or the generated fuzz transcripts.

## 10. Ten-line summary

1. HEAD is still `b31db12`; all 143 changes are uncommitted.
2. Backend CI-style suite: **489 passed, 3 skipped, 8 warnings**.
3. Frontend: **0 vulnerabilities, 6/6 tests, 35-module build** on Node 22.
4. CI had two real blockers — missing `requirements-dev.txt` and Node 20 — both fixed.
5. Security review found no critical/high access-control defect; CORS wildcard fixed.
6. Secret scan: **0 real secrets** in 86 tracked files and all 102 commits.
7. Empty-DB schema + migrations 000–005 and both seed scripts are idempotent.
8. A fresh DB has only 9 seeded places; the 28 core places need the external dataset.
9. **The required live I11–I19 50-conversation rerun could not run: backend was down.**
10. **Verdict: NOT READY until that live run exits with 0 code bugs; then READY WITH FIXES.**
