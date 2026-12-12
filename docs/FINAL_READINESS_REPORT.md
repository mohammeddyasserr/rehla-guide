# Rehla Guide: Final Readiness Report

**Repository:** `D:\rehla-guide-github`  
**Branch:** `feature/rehla-updates`  
**HEAD:** `b31db12` (`Merge pull request #6 from mohammeddyasserr/develop`)  
**Report date:** 2026-12-04  
**Working tree:** uncommitted local changes were preserved; nothing was reset, cleaned, reverted, or committed.

---

> ## End-to-End Quality Pass — 2026-12-05 (latest)
>
> This pass ran the **real restored 263-document corpus, the real E5 embedder, and live Groq models** through the actual LangGraph pipeline (in-memory checkpointer) to test the exact behaviours the product promises: Arabic and English answers, city relevance, follow-up context, language switching, new-chat isolation, and no invented facts. It found and fixed two real defects.
>
> ### What was verified (executed, with evidence)
>
> | Check | Result |
> |---|---|
> | Arabic Cairo / Luxor / Aswan standalone answers | **Correct city, Arabic, `workflow_type=rag`** |
> | English Cairo / Luxor / Aswan standalone answers | **Correct city, English, `workflow_type=rag`** |
> | Arabic → English → Arabic within one chat | **`response_language` followed each query (`ar`, `en`, `ar`)** |
> | Follow-up relying on prior context | **`وإيه أشهر معلم فيها؟` resolved to Cairo and answered Cairo** |
> | Brand-new chat isolation | **Luxor answer in a new thread; no Cairo carryover** |
> | API thread ownership / isolation (code + unit tests) | Client `chat_id` ownership-checked before graph; new chat gets fresh `uuid4` thread |
> | Arabic city retrieval quality (12-query matrix) | **All 12 relevant**, 7 docs each, `["dense", "sparse"]` |
> | Live Groq model availability | `qwen/qwen3.8-27b` and `openai/gpt-oss-120b` present and responsive |
> | Full backend suite | **273 passed, 3 skipped, 4 warnings in 44.15 s** |
> | Frontend production build | 34 modules; JS 281.65 kB (86.00 kB gzip), CSS 54.66 kB (11.30 kB gzip) |
>
> ### Defects found and fixed
>
> 1. **Arabic city queries missed their own city.** On the real corpus, `إيه أشهر المعالم السياحية في الأقصر؟` returned **no Luxor document in the hybrid top-7** (Arabic Aswan mis-ranked too). Root cause: the Arabic Luxor city chunk never contains the word "الأقصر". Fix: `backend/rag/query_expansion.py` appends the canonical English city name to Arabic city queries for retrieval only; corpus untouched. Result: Arabic Luxor → `city_luxor` **rank 1**; Arabic Aswan → Aswan docs; English and Cairo/Giza unchanged. Tests: 7 pure + 3 real-corpus (gated), all pass.
> 2. **Groq 413 from duplicated tool payload.** Two of six real queries hit the 7000 input-tokens/minute limit because each document was sent twice and payloads accumulated across tool rounds. Fix: `agent/agents/rag/rag.py` sends a deduplicated, size-capped payload to the model while citations keep full text; tool rounds capped at 5. Both failing queries then answered correctly. A follow-on dedupe of citations by document reduced observed citation counts from 42/21/28 to 27/14/16.
>
> ### What remains unverified (assumptions, not facts)
>
> - The graph runs used `InMemorySaver`, **not** the PostgreSQL checkpointer, and bypassed HTTP auth. The FastAPI `/chats` endpoint, Supabase login, and browser UI were **not** exercised end to end.
> - The live PostgreSQL is still pre-`002` (1 place; ORM expects `external_id`, `name_ar`, `description_ar`, `metadata`, `price_status`, `hours_status`), so place queries against it would fail.
> - No isolated staging database exists: `backend/.env` has only `DATABASE_URL` (live Supabase pooler) and no `REHLA_STAGING_*` variables.
> - Supabase JWKS is **ES256 (asymmetric)**, so a valid login token cannot be minted locally; creating a test user would write to production Auth (not allowed).
> - Exploratory sub-queries can still add off-topic chunks to a citation list (answer bodies were correct in every observed case).
>
> ### Status
>
> The application logic is now verified end to end **in-process** with real corpus, real embeddings, and live LLM. It is **not** verified through the deployed API/frontend because the database target and auth session are unavailable. No Chroma write, database write, migration, commit, push, or merge was performed in this pass.
>
> **Final status: NOT READY**
>
> To move forward, provide one of: (a) an isolated staging `REHLA_STAGING_DATABASE_URL` with `REHLA_STAGING_CONFIRMED=1` and expected host/database, plus a staging login/test user; (b) approval to provision a local embedded PostgreSQL staging instance; or (c) approval of a separate Supabase staging project. Until then no migrations, import, or authenticated API/frontend E2E can run safely.

---

> ## RAG Restoration and Database Audit Pass — 2026-12-05
>
> The original tourism dataset and its populated Chroma store were recovered, the last failing regression test was fixed, and the live PostgreSQL/Chroma state was audited read-only. The recovered corpus was validated in a temporary copy and then, **with explicit approval**, promoted into `backend/rag`. PostgreSQL and migrations remain untouched.
>
> | Check | Result (current tree) |
> |---|---|
> | Full backend suite | **265 passed, 4 warnings in 45.55 s** (after promotion) |
> | Compile check | exit **0** |
> | Frontend build | 34 modules; JS **281.65 kB (86.00 kB gzip)**, CSS **54.66 kB (11.30 kB gzip)** |
> | Importer dry run | 28 normalized, 0 rejected, 76 warnings, **0 writes** |
> | RAG evaluation dry run | 35 queries; no model loaded, no store opened |
> | Recovered dataset | SHA-256 `beeab78a…4f753`, 28 places, `RehlaAI v0.6` |
> | Recovered Chroma | `263` docs, `1024`-dim E5-large, 263 manifest entries |
> | Isolated retrieval (31 place queries, top-5) | Hit rate **1.00**, recall **1.00**, MRR **0.9742** dense / **0.9677** hybrid |
> | Repository Chroma | **`263` docs restored** in `rehlai_knowledge` (backup: `backend/rag_chroma_backup_20261205-082727`) |
> | Live default `rag_tool` Arabic query | **7 documents**, `["dense", "sparse"]`, 1024-dim E5-large |
> | Live PostgreSQL | PostgreSQL 17.12; `places` = **1** row; migrations `002`/`003` absent; ORM expects missing `002` columns |
>
> **What changed in this pass**
>
> 1. **Pending-clarification regression fixed.** The standalone-knowledge routing guard was firing after a user answered a pending planning question, dropping the plan update. The guard now excludes turns that resolved a pending planning answer (`resolved_pending`). Targeted suite: **35 passed**; full suite: **262 passed**.
> 2. **Restoration/indexing regression tests added.** `backend/rag/test_corpus_restoration.py` (5 tests) verifies the recovered dataset hash and 28 place IDs, pure normalization with zero rejects, the 263-chunk recovered corpus, Chroma upsert/query/manifest/delete, and idempotent re-ingestion. Data-dependent tests skip when the external source is absent.
> 3. **Evaluation matching corrected.** `rag/eval/compare.py` now derives `place_id` from the authoritative `<place_id>::<section>::<index>` chunk ID, so the 31-query evaluation measures retrieval rather than keyword hints. Two regression tests added in `rag/eval/test_queries.py`.
> 4. **Earlier RAG fixes remain in place:** opt-in `RAG_DEBUG` diagnostics, deterministic `rag_empty` message after a zero-document retrieval attempt, and the standalone-knowledge routing guard.
> 5. **New-chat isolation test added.** `test_chats_api.py` now asserts that every new chat receives a fresh checkpoint thread and cannot read a previous chat's messages.
>
> **`/health` finding:** no frontend source or built bundle references `/health`. The backend exposes `/healthz` (liveness), `/readyz` (database readiness), and `/` (database probe). `/health` is intentionally **not** added because no caller was confirmed; adding it would duplicate `/healthz`. See `PLACES_DATABASE_AUDIT.md` §5.
>
> **Chroma restoration: COMPLETE (approved 2026-12-05).** The existing empty `backend/rag/chroma.sqlite3` was backed up to `backend/rag_chroma_backup_20261205-082727`, then the recovered `chroma.sqlite3`, two UUID segment directories, `bm25_corpus.json`, and `ingest_manifest.json` were copied in. Verification: count `263`, manifest `263`, stored dimension `1024`, live Arabic query returned 7 documents with `["dense", "sparse"]`, and the full suite passed. The source store hashes were identical before and after the copy.
>
> **Packaging note:** `backend/.gitignore` ignores `chroma.sqlite3` and `*.bin`, so the binary index is not committed. Deployment must reproduce the corpus from the source/ingestion pipeline or ship the whole Chroma directory as an artifact; the untracked `bm25_corpus.json`/`ingest_manifest.json` must not be committed without the matching SQLite index.
>
> **PostgreSQL restoration: NOT DONE.** It still requires a physically isolated staging target, preflight `000`, a backup, migrations `002`/`003`, and the 28-place import. The configured live database is pre-`002` while the ORM now expects `external_id`, `name_ar`, `description_ar`, `metadata`, `price_status`, and `hours_status`, so place queries against it would fail.
>
> **Verdict: NOT READY.** Chroma and the local suite are healthy, but the live PostgreSQL schema is incompatible and migrations/Auth/staging remain unverified.
>
> No commit, push, merge, reset, clean, migration, staging write, or database change was performed. The only approved write was the Chroma corpus promotion described above.

---

> ## Audit Pass Update — 2026-12-04 (later same day)
>
> This readiness report was written by the earlier gap-closing pass. A subsequent full-project audit re-ran every local check and added live verification that was unavailable earlier. The audit is documented in `FINAL_PROJECT_AUDIT_REPORT.md`, `USER_SIMULATION_RESULTS.md`, `RAG_DIAGNOSTIC_REPORT.md`, and `AGENT_EVALUATION_REPORT.md`. The overall verdict stays **NOT READY**, but the remaining blockers are now narrower and better evidenced.
>
> | Item | This report (earlier pass) | Audit pass (current) |
> |---|---|---|
> | Full backend suite | 227 passed | **236 passed, 4 warnings in 41.79 s** |
> | Compile check | exit 0 | exit **0** |
> | Frontend build | 33 modules | **34 modules**; JS 281.53 kB (85.96 kB gzip), CSS 54.66 kB (11.30 kB gzip) |
> | Live Groq intent routing | `BLOCKED` | **LIVE** — 12/12 `rag` for the target Arabic query |
> | Live Arabic RAG lifecycle | `BLOCKED` | **LIVE + TEMP-CHROMA** — `rag`, 7 citations, Arabic answer, no questionnaire |
> | 12 Arabic user scenarios | not run | **LIVE + TEMP-CHROMA** — 12/12, 0 errors, 4 RAG turns |
> | Live OSRM / Nominatim / Frankfurter | `BLOCKED` | **LIVE** — read-only probes all succeeded |
> | Browser auth and responsive checks | not run | **BROWSER** — 390×844, 768×1024, 1366×768, 1920×1080; no horizontal overflow, no app console errors |
> | Staging PostgreSQL, migrations `002`/`003`, Supabase Auth, production Chroma | `BLOCKED` | **still `BLOCKED`** |
>
> **Code defects found and fixed in the audit pass (all with regression tests):**
>
> 1. **Non-deterministic intent routing** — the same Arabic recommendation could be routed to `rag` or `plan`. Root cause: no explicit sampling temperature on a classification call. Fix: `ask()` forwards `temperature`, orchestrator uses `0.0`.
> 2. **Destination-only knowledge question forced into planning** — extracting `destination`/`interests` from a recommendation promoted the turn to `plan`. Fix: only real planning fields override an explicit `rag` intent.
> 3. **Hybrid retrieval misreported zero-weight sparse fusion** — `rag_tool` claimed `dense+sparse` and `HYBRID` while `sparse_weight=0`. Fix: zero-weight retrievers are skipped and never reported; default is real hybrid (`sparse_weight=1`).
>
> No commit, push, merge, reset, clean, migration, staging write, or production Chroma write was performed.

---

> ## Reliability Pass Update — 2026-12-04 (final pass)
>
> A focused reliability pass closed the two residual conversational defects listed under "Documented residual risks" in the audit pass. Both were fixed with regression tests, and the full local verification was re-run on the resulting tree.
>
> | Item | Audit pass | Reliability pass (current) |
> |---|---|---|
> | Full backend suite | 236 passed | **253 passed, 4 warnings in 42.01 s** |
> | Compile check | exit 0 | exit **0** |
> | Frontend build | 34 modules; JS 281.53 kB | **34 modules; JS 281.65 kB (86.00 kB gzip), CSS 54.66 kB (11.30 kB gzip)** |
> | LLM-outage fallback | defaults to `plan` | **deterministic intent classifier** (`rag` / `plan` / `end`) |
> | Chat retry duplication | user turn can duplicate | **idempotent retry, no schema change** |
>
> **Defect 1 — LLM outage forced recommendations into planning.**
> `_normalize_decision(None, …)` returned `("plan", {}, None)`, so any provider failure turned a recommendation or knowledge question into the trip-planning questionnaire. The orchestrator now has a deterministic fallback classifier (`_fallback_route` / `_fallback_scores`) that scores Arabic-normalized text for knowledge vs. planning signals and routes accordingly. Ambiguous messages and small talk now return an explicit `fallback_unavailable` reply instead of fabricating a plan, and a failed reply-generation call in the `end` path also uses that safe message. Pending clarification answers still continue planning; a knowledge question that merely mentions an offered option is no longer mistaken for the answer.
>
> **Defect 2 — duplicate chat turns after a graph failure.**
> `POST /chats` committed the user message before invoking the graph, so a `502` left an orphan user turn and a retry could duplicate it. `routes/chats.py` now treats a retry within a 15-minute window idempotently without any schema change: a same-content trailing user message is reused, a completed `[user, assistant]` tail returns the stored answer without re-running the graph, and a retry of a failed new chat reuses the recent single-user-message orphan thread. The `502` response now carries an `X-Chat-Id` header so clients can retry the same thread. The frontend no longer renders a second optimistic bubble when the same failed message is retried.
>
> New regression tests: `backend/agent/test_orchestrator_fallback.py` (RAG/recommendation, Arabic places, planning, greetings, ambiguity, pending-choice answers, provider exceptions) and `ChatIdempotencyTests` in `backend/test_chats_api.py` (failure before persistence, failure after user persistence, new-chat orphan retry, completed-turn retry). The pre-existing `test_failure_defaults_to_plan_without_updates` assertion was updated to the new intended behaviour.
>
> No schema change, migration, staging write, production Chroma write, commit, push, merge, or reset was performed.

---

## 1. Executive Summary

The repository now contains a complete local implementation of the continuous dataset-ingestion workflow, the earlier planning/RAG/admin features, and the supporting verification tests. The backend, frontend, importer dry run, and safety guards pass locally. Two concrete gaps identified in this final pass were closed:

1. The importer apply guard now uses the mandated `REHLA_STAGING_DATABASE_URL` with explicit confirmation, target identity assertions, sanitized metadata, and no fallback to `DATABASE_URL`.
2. PDF document uploads now enforce a per-file 25 MB limit before any storage or index write.

No live external service, no staging PostgreSQL database, and no production Chroma collection was used **in this gap-closing pass**. Migrations `002_places_normalization.sql` and `003_continuous_ingestion.sql` were reviewed statically but not executed. The audit pass that followed is summarised in the update block above and in Section 14; it adds live Groq/RAG/external-service evidence while leaving the same infrastructure blockers.

---

## 2. Scope, Method, and Evidence Standard

This pass was a gap-closing audit, not a rebuild. The method was:

1. Verify the baseline repository state and preserve all existing uncommitted work.
2. Build a capability gap matrix from code, tests, migrations, configuration, and documentation.
3. Fix only genuine local defects with regression tests.
4. Re-run targeted tests, the full backend suite, the compile check, the frontend build, the importer dry run, and the staging apply guard.
5. Record blocked external verification honestly rather than infer success from code inspection.

Status codes used in this report:

| Status | Meaning |
|---|---|
| `VERIFIED` | Executed locally with observable evidence. |
| `IMPLEMENTED_UNVERIFIED` | Code exists and was reviewed, but the real dependency was not exercised. |
| `PARTIAL` | Some paths work; a required part is missing or unverified. |
| `DEFECT` | A reproducible local defect that was not fixed. |
| `MISSING` | No implementation exists. |
| `BLOCKED` | Required infrastructure, credentials, or approval is unavailable. |

No production credentials, production database connection, production vector write, migration, dataset activation, or destructive Git command was used.

---

## 3. Baseline and Change Inventory

### Repository state

- Branch: `feature/rehla-updates`.
- HEAD: `b31db12`.
- The worktree contains pre-existing user/prior-session changes plus the final gap fixes. They remain uncommitted.
- Protected files were preserved: `backend/database.py` still loads dotenv from `backend/.env` and reads `DATABASE_URL`; `backend/requirements.txt` still pins `numpy==2.4.6`.
- No `git reset --hard`, `git clean`, broad checkout/revert, or file deletion was performed.

### Files added or changed in this final pass

| Area | Files |
|---|---|
| Staging safety | `backend/importers/staging.py`, `backend/importers/run.py`, `backend/importers/test_staging_config.py`, `backend/importers/test_continuous_ingestion.py` |
| PDF upload limit | `backend/routes/places.py`, `backend/test_admin_places_api.py` |
| External failure tests | `backend/agent/tools/test_external_service_failures.py` |
| Migration safety | `backend/migrations/000_preflight_checks.sql`, `backend/docs/migration-plan.md` |
| Deployment/CI | `backend/docs/deployment.md`, `.github/workflows/ci.yml`, `README.md` |
| Staging docs | `backend/.env.example`, `backend/docs/local-development.md` |
| Frontend PDF export | `frontend/src/UserWorkspace.jsx`, `frontend/src/App.css` |

The larger set of modified and untracked files from the prior implementation remains intact (`backend/importers/`, `backend/routes/ingestion.py`, `backend/models/ingestion.py`, `frontend/src/IngestionPanel.jsx`, the RAG/scheduler/budget tests, and the admin frontend changes).

---

## 4. Capability Gap Matrix

| Capability | Status | Evidence / remaining gap |
|---|---|---|
| Budget calculation, partial-cost honesty, currency conversion | `VERIFIED` | Budget tests pass; unknown prices stay unknown, not zero; conversion failure now covered. |
| Scheduler honesty, conditional/unknown hours, travel time | `VERIFIED` | Scheduler and honesty tests pass; unknown hours are not treated as closed. |
| Arabic normalization and place matching | `VERIFIED` | Arabic matching tests pass; no live place database was queried. |
| LangGraph orchestration, clarification, revision rollback | `VERIFIED` | Graph/revision tests pass with faked LLM, DB, geocoder, and router. The LLM-outage fallback classifier is covered by `agent/test_orchestrator_fallback.py`. |
| RAG retrieval and citations | `VERIFIED` (restored corpus) | Citation/agent tests pass; `backend/rag` now holds the recovered 263-document corpus; a live Arabic `rag_tool` call returns 7 documents with dense + sparse; 31/31 place queries retrieve at top-5 (MRR 0.97). |
| Admin place CRUD, manual verification, PDF rollback | `VERIFIED` (local API) | Admin API tests pass with a fake indexer/storage; PDF size limit added and tested. |
| Dataset parsing: JSON, CSV, XLSX/XLSM | `VERIFIED` (local) | Ingestion tests pass; Excel path runs when `openpyxl` is installed. |
| Deduplication, conflicts, manual-verification protection, approval, retry | `VERIFIED` (SQLite) | 16 ingestion tests pass; PostgreSQL-specific behavior remains unexecuted. |
| Re-upload idempotency and stable batch identity | `VERIFIED` (SQLite) | Repeated identical upload returns the same batch; preview writes zero places. |
| CLI apply safety and staging separation | `VERIFIED` | 12 staging tests pass; missing URL produces exit code 3 with a sanitized message. |
| Chroma sync isolation and stable IDs | `IMPLEMENTED_UNVERIFIED` | Production-name guard and stable per-language ID tests pass; a local temporary collection previously indexed 2 stable-ID docs and stayed at 2 on repeat; no approved staging/production collection was used. |
| Migration `002_places_normalization.sql` | `IMPLEMENTED_UNVERIFIED` | Static review complete; not executed; PostgreSQL staging target unavailable. |
| Migration `003_continuous_ingestion.sql` | `IMPLEMENTED_UNVERIFIED` | Static review complete; not executed; PostgreSQL staging target unavailable. |
| Live Groq LLM | `VERIFIED` (audit pass) | Live orchestrator routing, 12 Arabic scenarios, and RAG generation ran successfully. |
| Live Supabase Auth | `BLOCKED` | Token verification code and tests exist; no live project/session was used. |
| Live PostgreSQL / Supabase database | `BLOCKED` | No connection to the configured database was made. |
| Live Chroma retrieval/index | `VERIFIED` (local repository collection) | The recovered corpus was promoted with approval into `backend/rag` (263 docs, 1024-dim); default-path retrieval and the full suite pass. Not yet exercised in a deployed staging/production environment. |
| Live OSRM routing | `VERIFIED` (audit pass) | Read-only Cairo matrix probe returned distances and durations; failure branches are tested. |
| Live Nominatim geocoding | `VERIFIED` (audit pass) | Read-only "Cairo" geocode returned coordinates; failure branches are tested. |
| Live Frankfurter exchange rates | `VERIFIED` (audit pass) | Read-only USD→EGP rate returned; failure and unknown-cost branches are tested. |
| Supabase RLS / Data API exposure | `BLOCKED` | No verified staging project; RLS remains a documented human review item. |
| Full live user/admin E2E journey | `BLOCKED` | Requires verified auth, database, LLM, and vector infrastructure. |
| Frontend production build | `VERIFIED` | Vite build succeeded. |
| Browser print-to-PDF export | `IMPLEMENTED_UNVERIFIED` | Print button and print CSS added; no browser automation was run. |
| CI pipeline | `IMPLEMENTED_UNVERIFIED` | Workflow added; it has not run on GitHub. |
| Deployment documentation | `VERIFIED` | `backend/docs/deployment.md`, `migration-plan.md`, and `local-development.md` reviewed for consistency. |

---

## 5. Continuous Dataset Ingestion

### Implemented behavior

- Accepted formats: JSON, CSV, XLSX, XLSM. Unsupported extensions are rejected before parsing.
- Dataset upload limit: 25 MB, enforced before parsing.
- Preview is non-destructive: it normalizes, deduplicates, detects conflicts, and stores review history without writing places or Chroma rows.
- Repeated upload of identical bytes returns the existing batch (`idempotent_replay`).
- Duplicate rows inside one upload are reported and ignored for application.
- Existing places are not silently overwritten. Conflicts default to keeping the existing value.
- Manually verified fields are protected. A later disagreeing dataset value becomes a conflict unless an administrator explicitly resolves it.
- Approval is the only path that writes places. New places are created inactive until an administrator publishes them.
- Chroma synchronization is retryable and tracked separately from PostgreSQL status.
- Failed uploads create a durable failed history report rather than disappearing.
- The legacy CLI apply path uses `ON CONFLICT (external_id) DO NOTHING`, so it cannot overwrite an existing place.

### Final-pass fix: staging target safety

`backend/importers/staging.py` now enforces:

- `REHLA_STAGING_DATABASE_URL` is mandatory; the legacy `STAGING_DATABASE_URL` is not a fallback.
- `REHLA_STAGING_CONFIRMED=1` is required.
- The URL must be PostgreSQL with an explicit host and database.
- The staging target must not share host, port, and database with `DATABASE_URL`.
- Optional `REHLA_STAGING_EXPECTED_HOST` / `REHLA_STAGING_EXPECTED_DATABASE` assertions must match before connecting.
- Logged metadata excludes passwords and the full URL.
- Unexpected SQLAlchemy errors are reported by exception class only, so a DSN cannot leak into terminal output.

The CLI was executed with apply mode and a confirmed flag but no staging URL. It exited with code `3` and printed:

```text
ERROR: apply failed: Refusing apply: REHLA_STAGING_DATABASE_URL is not set; falling back to DATABASE_URL is not allowed.
```

No connection was attempted and no write occurred.

### Remaining ingestion limitation

All persistence tests use SQLite because the PostgreSQL ORM DDL (`JSONB`, `gen_random_uuid()`) is not SQLite-compatible. The ingestion tables and constraints were reviewed statically against `003_continuous_ingestion.sql`, but real PostgreSQL behavior remains unverified until a staging database exists.

---

## 6. Database, Migrations, and Rollback

### Static compatibility review

`002_places_normalization.sql`:

- Adds `external_id`, `name_ar`, `description_ar`, `metadata`, `price_status`, and `hours_status`.
- Backfills legacy rows with `legacy:<id>` and sets `external_id NOT NULL`.
- Creates a unique index on `external_id` and lookup indexes.
- Converts string JSON categories to `{main, subcategories}`.
- Adds `NOT VALID` check constraints for status values, coordinates, visit duration, and external-id length.
- Matches the current `Place` model for the added columns, defaults, and nullability.
- Requires `places.category` to be JSON/JSONB; a legacy `text` column must be handled before applying. The preflight reports the actual type and the migration plan says to stop if it is not convertible.

`003_continuous_ingestion.sql`:

- Creates `ingestion_batches` and `ingestion_items`.
- Matches `models/ingestion.py` for columns, nullability, defaults, unique keys, foreign key, and indexes.
- Status and action values match the values written by `importers/service.py`.
- Does not touch `places`, import data, approve data, or activate data.
- Relies on `gen_random_uuid()` and `jsonb`; both are expected in a Supabase PostgreSQL database, but availability was not proven because the migration was not executed.

### Preflight, backup, and rollback

`backend/migrations/000_preflight_checks.sql` is read-only and reports:

- target database, user, server address, port, and version;
- required tables and their presence;
- `places` columns, row count, constraints, and indexes;
- duplicate non-null `external_id` groups;
- invalid coordinate rows;
- actual `category` storage types.

`backend/docs/migration-plan.md` documents the required order (`000` → backup → `002` → validate → `003`), hard preconditions, `pg_dump`, validation queries, and rollback limits.

Rollback limits are explicit:

- `003` can be dropped, but doing so discards review history; export it first.
- `002` columns are additive; leaving them is safe, but dropping them loses provenance and the natural key.
- Constraint/index drops do not undo data backfills.
- The only complete rollback is restoring the pre-migration backup, which discards later writes.

No migration was executed. No production database or credential was used.

---

## 7. External Service Verification

| Service | Configured | Reachable | Authenticated | Functional test | Failure behavior | Status |
|---|---|---|---|---|---|---|
| Groq | `.env` key present, not printed | **LIVE** | **LIVE** | **LIVE** orchestrator + RAG tool calls | Code paths reviewed and tested | `VERIFIED` (live, read-only) |
| Supabase Auth | URL/anon/service key present, not printed | Not tested live | Not tested live | Not tested live | Unit tests for missing/invalid config | `BLOCKED` |
| PostgreSQL / Supabase DB | `DATABASE_URL` present, not used | Not tested live | Not tested live | No live query run | Health tests use fakes | `BLOCKED` |
| ChromaDB | Local isolated test only | Local only | N/A | **TEMP-CHROMA** lifecycle verified | Sync failure test passes | `BLOCKED` for real collections |
| OSRM | Public default; `OSRM_BASE_URL` optional | **LIVE** | N/A | **LIVE** Cairo matrix | `IMPLEMENTED_UNVERIFIED` → failure tests pass | `VERIFIED` (live, read-only) |
| Nominatim | Public endpoint; `GEOCODE_COUNTRY_CODES` optional | **LIVE** | N/A | **LIVE** geocode "Cairo" | Failure tests pass | `VERIFIED` (live, read-only) |
| Frankfurter | Public endpoint | **LIVE** | N/A | **LIVE** USD→EGP rate | Failure tests pass | `VERIFIED` (live, read-only) |

The final pass added 12 network-free tests for OSRM, Nominatim, and Frankfurter failure behavior:

- unreachable service, HTTP error, non-OK OSRM code, missing matrices, invalid JSON;
- geocoding service error, empty result, invalid coordinates, out-of-range coordinates;
- currency service unreachable, currency HTTP error, and conversion failure producing an unknown cost rather than zero.

The audit pass later ran the corresponding **read-only live probes**, which all succeeded:

| Service | Live call | Result |
|---|---|---|
| Nominatim | Geocode "Cairo" | `القاهرة, مصر` at 30.0444, 31.2357 |
| Frankfurter | USD→EGP | rate returned (≈53.987) |
| OSRM | Cairo Tahrir → Giza matrix | distances and durations returned |

Groq was exercised live for orchestrator routing, the 12 Arabic scenarios, and RAG answer generation. These calls were read-only and wrote no data. Supabase Auth and the database remain unverified live.

---

## 8. AI/RAG Coverage and Evaluation

### Dataset

- Source: `D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json`.
- Size: 401,663 bytes.
- SHA-256: `beeab78a0e976c70e7cf528d27c0f5b2d3b19511e86a390d0da6dd6815c4f753`.
- Places in source: 28.
- Recovered Chroma corpus: `263` documents, `1024` dimensions, 263 manifest entries (temporary-copy validation only).
- Live PostgreSQL: `1` place, pre-`002` schema; see `PLACES_DATABASE_AUDIT.md`.
- Top-level sections include `places`, `cities`, `activities`, `itineraries`, `transportation_routes`, `planning_rules_examples`, and validation rules.

### Normalization dry run

- 28 places normalized.
- 0 rejected.
- 76 warnings.
- 0 database writes, 0 activations, 0 deletions, 0 Chroma writes.
- Price status distribution: 9 known, 5 foreigner-only, 5 free-unconfirmed, 6 unavailable, 3 conflicting.
- Hours status distribution: 18 derived, 6 conditional, 2 trip-based, 1 conflicting, 1 unknown.
- Ten places lack weekday hours; four have durations below 90 minutes; zero child-price rows.

### Retrieval evaluation harness

`backend/rag/eval/compare.py` is a dense-vs-hybrid comparison harness with a safe dry-run default. It refuses the production collection name `rehlai_knowledge` and the production persist directory, and never writes to Chroma.

Dry-run evidence:

- 35 queries total.
- 31 place queries, 4 `not_for_rag` queries.
- 14 English, 21 Arabic.
- 19 distinct place IDs covered.
- No model loaded, no Chroma store opened, no query executed.

### Audit-pass live retrieval evidence

The audit pass additionally ran the real pipeline in an isolated temporary store:

- Real `intfloat/multilingual-e5-large` embeddings, loaded from the local HF cache.
- Temporary Chroma directory and collection; the production `rehlai_knowledge` collection was never opened or written.
- The target Arabic query `رشحلي أهم الأماكن السياحية في القاهرة.` returned relevant Cairo attractions from dense and BM25 retrieval.
- The full LangGraph turn produced `workflow_type=rag`, an Arabic answer, **7 citations**, and no clarification.
- A graph-level regression test (`test_arabic_recommendation_returns_rag_answer_with_citations`) now covers retrieval → citations → composer.
- Live Groq routing of the same query was 12/12 `rag` after adding deterministic decoding.

This proves the RAG lifecycle works with a real embedder and real Chroma code. It does not measure retrieval quality on the full corpus. See `RAG_DIAGNOSTIC_REPORT.md` for detail.

The 2026-12-05 restoration pass additionally ran the full 31-query place set against a temporary copy of the recovered corpus. At `top_k=5`, dense and hybrid retrieval both achieved **1.00 hit rate and 1.00 recall**; MRR was **0.9742** (dense) and **0.9677** (hybrid). The four `not_for_rag` price/hour queries still surface price/hour text from descriptive chunks at a `0.75` risk rate, so the orchestrator must keep routing those questions to structured tools.

This report still does **not** provide nDCG or answer-faithfulness scores, and the 31-query set is not a substitute for a product-level evaluation. Those require an approved evaluation collection and human-graded answers.

### Coverage limitation

The repository collection `backend/rag` remains empty (`0` documents). The recovered store at `D:\Egypt-AI-Tourism-Guide\data\chroma` was inspected read-only from a temporary copy: `263` documents, `1024`-dimension `intfloat/multilingual-e5-large`, 263 manifest entries. The corpus is complete and retrieves correctly, but it has **not** been promoted into the repository collection. Promotion is a production Chroma write and awaits explicit approval.

---

## 9. End-to-End User and Admin Journeys

### Locally verified journeys (fakes/SQLite)

User journeys:

- A new chat is owned by the authenticated user; owner and chat ID cannot be supplied by the client.
- A user can continue their own chat.
- A retry after a graph failure does not duplicate the user turn, and a retry of an already-finished turn returns the stored answer without re-running the graph.
- Another user's chat returns 404, including for listing and message retrieval.
- Legacy ownerless chats are preserved but inaccessible.
- Missing or invalid authentication returns 401.
- A valid token without the application `user` role returns 403.
- Asymmetric JWKS tokens are accepted; an HS256 token without a configured secret is rejected.

Admin journeys:

- Create a place with JSON; optional external ID is generated when omitted.
- Upload multiple PDFs; filenames are persisted only after all uploads and indexing succeed.
- A later indexing failure rolls back the database row, storage uploads, and index entries.
- Upload a PDF larger than the configured per-file limit: rejected with 413 and no storage/index writes.
- Non-admin cannot create a place.
- Patch updates only supplied fields and rejects invalid opening days.
- Delete one document and delete a place with its documents.
- List returns only ID, name, and city.

Ingestion journeys:

- Preview writes no places and creates one review item for a one-place dataset.
- Re-uploading identical bytes returns the same batch and one item.
- Conflicts keep the existing value unless explicitly resolved.
- Manual verification protects selected fields or the whole record.
- Duplicate rows and duplicate places are reported and skipped by default.
- Failed Chroma sync is recorded and retryable.
- Invalid upload creates a failed history report.
- CSV and Excel parsing are covered; Excel is skipped only when `openpyxl` is unavailable.

### Not verified

A real browser session against Supabase Auth, a real PostgreSQL/Supabase database, a live Groq response, and a real Chroma collection was not run. The user/admin journeys above prove server-side logic and API contracts, not the deployed integration.

---

## 10. Security Audit

| Area | Finding | Status |
|---|---|---|
| AuthN | Bearer token verification checks signature, expiry, issuer, audience, subject, and Supabase `authenticated` role. Missing/invalid tokens return 401. | `VERIFIED` by unit tests |
| AuthZ | Application role is read only from verified `app_metadata.role`; request bodies and `user_metadata` cannot set it. Non-admin admin calls return 403. | `VERIFIED` by unit tests |
| Cross-user access | Chat ownership is derived from the verified token; another user's chat returns 404 for read/continue/list. | `VERIFIED` by unit tests |
| Admin surface | Place CRUD and ingestion routes require the verified admin role. Debug routes are disabled unless explicitly enabled and admin-gated. | `VERIFIED` by unit tests |
| Upload type | Place documents require a `.pdf` name and `%PDF` magic bytes; dataset uploads are limited to supported extensions. | `VERIFIED` |
| Upload size | Dataset uploads: 25 MB. PDF documents: 25 MB per file (new limit, tested). | `VERIFIED` |
| Path traversal | Place filenames are reduced with `Path(filename).name`; storage paths are constructed from the place UUID and sanitized filename. | `VERIFIED` by inspection |
| SQL injection | Queries use SQLAlchemy ORM/parameterized SQL. No raw string interpolation of user input was found in reviewed routes. | `VERIFIED` by inspection |
| XSS | React escapes rendered text by default; no `dangerouslySetInnerHTML` was found in the reviewed frontend. | `VERIFIED` by inspection |
| CORS | Origins come from `CORS_ORIGINS`, default `http://localhost:5173`, with credentials enabled. Wildcards are not used. | `VERIFIED` by inspection |
| Rate limiting | Configurable memory or Redis backend; per-user chat and per-IP auth limits; fail-closed by default when Redis is unavailable. | `VERIFIED` by unit tests |
| Sensitive logging | Staging metadata is sanitized and unexpected SQLAlchemy errors suppress DSN text. Auth tokens and keys are not intentionally logged. | `VERIFIED` by inspection plus a staging test |
| RLS / Data API | Chat tables in the exposed `public` schema could be reachable with anon/authenticated keys unless RLS is enabled. Migration `001` includes a commented recommendation. | `BLOCKED`: no verified staging project |

Residual security work: enabling and testing RLS policies on the actual Supabase project is still required. The backend connects as the table owner and bypasses RLS, so RLS must be enabled carefully with policies that do not break API access.

---

## 11. Frontend, RTL, and Accessibility

- Production build succeeds with Vite 6.4.6: **34 modules** transformed; JS bundle **281.65 kB (86.00 kB gzip)**; CSS **54.66 kB (11.30 kB gzip)**.
- Frontend API paths match backend routes: `/auth/*`, `/chats*`, `/admin/places*`, and `/admin/ingestion/*`.
- The API helper attaches the bearer token, serializes JSON unless the body is `FormData`, surfaces backend `detail` messages, and reports an unreachable API clearly.
- Loading, empty, and error states exist for chat history, place lists, documents, ingestion batches, and forms.
- Retry paths exist for ingestion sync and failed requests.
- RTL support sets `dir="rtl"` for Arabic, mirrors message alignment and stop rows, and adjusts badge spacing.
- Responsive breakpoints exist at **1080, 960, 780, 620, and 460 px**; ingestion grids collapse to one column and admin columns collapse on mobile.
- Reduced-motion and print styles are present. A **Save PDF** button calls `window.print()` and print CSS hides navigation/chat chrome while keeping itinerary cards.
- 52 `aria-*`, `role=`, or `alt=` attributes were found across the frontend files.

**Audit-pass browser evidence (Chromium):** the auth screen rendered inside same-origin iframes at 390×844, 768×1024, 1366×768, and 1920×1080 with `scrollWidth == clientWidth` at every width (no horizontal overflow). Sign-in/sign-up toggle, password show/hide, and error surfacing worked; no application console errors were observed. See `USER_SIMULATION_RESULTS.md` §3–4 and `FINAL_PROJECT_AUDIT_REPORT.md` §9.

Not verified: an authenticated chat/admin session against a live backend, screen-reader behavior, touch-device layout, and actual PDF output. These remain `IMPLEMENTED_UNVERIFIED`.

---

## 12. Automated Verification Evidence

### Targeted final-pass tests

```powershell
cd D:\rehla-guide-github\backend
$env:PYTHONPATH='D:\rehla-guide-github\backend'
$env:PYTHONIOENCODING='utf-8'
..\.venv\Scripts\python.exe -m pytest -c pytest.ini -o addopts= `
  importers/test_staging_config.py `
  importers/test_continuous_ingestion.py `
  test_admin_places_api.py -q
```

Result: `43 passed`.

```powershell
..\.venv\Scripts\python.exe -m pytest -c pytest.ini -o addopts= `
  agent/tools/test_external_service_failures.py -q
```

Result: `12 passed`.

```powershell
..\.venv\Scripts\python.exe -m pytest -c pytest.ini -o addopts= `
  importers/test_sync_safety.py -q
```

Result: `4 passed`. These tests do not open a Chroma store; they verify the production-collection guard and stable document IDs.

### Full backend suite

```powershell
cd D:\rehla-guide-github\backend
$env:PYTHONPATH='D:\rehla-guide-github\backend'
$env:PYTHONIOENCODING='utf-8'
$env:DATABASE_URL='sqlite://'
..\.venv\Scripts\python.exe -m pytest -c pytest.ini .
```

Result: `227 passed, 4 warnings in 44.50s`. The environment used SQLite to simulate a CI checkout without `backend/.env`. The 4 warnings are dependency deprecation warnings (SWIG and LangGraph), not test failures.

**Audit-pass re-run (current tree):**

```powershell
& 'D:\rehla-guide-github\.venv\Scripts\python.exe' -m pytest backend `
  -o addopts="" --no-header -p no:cacheprovider -q
```

Result: **`236 passed, 4 warnings in 41.79s`**. The increase is the new routing, hybrid-weight, and Arabic-RAG lifecycle regression tests.

**Reliability-pass re-run (current tree):**

```powershell
& 'D:\rehla-guide-github\.venv\Scripts\python.exe' -m pytest backend `
  -o addopts="" --no-header -p no:cacheprovider -q
```

Result: **`253 passed, 4 warnings in 42.01s`**. The increase is the LLM-outage fallback and chat idempotency regression tests added in the reliability pass.

Targeted reliability tests:

```powershell
cd D:\rehla-guide-github\backend
& '..\.venv\Scripts\python.exe' -m pytest `
  agent/test_orchestrator_fallback.py test_chats_api.py `
  -o addopts="" --no-header -p no:cacheprovider -q
```

Result: `31 passed`. A second run of `agent/graph` and `agent/test_llm.py` with the fallback suite also passed.

### Compile check

```powershell
$env:PYTHONPATH='D:\rehla-guide-github\backend'
..\.venv\Scripts\python.exe -m compileall -q backend
```

Result: exit code `0` (re-confirmed in the audit pass).

### Frontend build

```powershell
cd D:\rehla-guide-github\frontend
$env:PATH = 'C:\Program Files\nodejs;' + $env:PATH
npm run build
```

Result: exit code `0`; Vite 6.4.6; **34 modules**; JS 281.65 kB (86.00 kB gzip), CSS 54.66 kB (11.30 kB gzip) (re-confirmed in the reliability pass).

### Importer dry run

```powershell
cd D:\rehla-guide-github
$env:PYTHONPATH='D:\rehla-guide-github\backend'
..\.venv\Scripts\python.exe -m importers.run `
  --source 'D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json' `
  --report "$env:TEMP\rehla_dry_run_gap_final.json"
```

Result: exit code `0`; 28 normalized, 0 rejected, 76 warnings, 0 database/activation/deletion/Chroma writes. The report SHA-256 matched the source hash above.

### Staging apply guard

```powershell
$env:REHLA_STAGING_CONFIRMED='1'
Remove-Item Env:REHLA_STAGING_DATABASE_URL -ErrorAction SilentlyContinue
..\.venv\Scripts\python.exe -m importers.run `
  --source 'D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json' `
  --apply --staging --batch-id 'gap-check'
```

Result: exit code `3`; refusal message shown in Section 5; zero writes.

### RAG evaluation dry run

```powershell
$env:PYTHONPATH='D:\rehla-guide-github\backend'
..\.venv\Scripts\python.exe -m rag.eval.compare
```

Result: exit code `0`; 35 queries reported; no model loaded and no Chroma store opened.

---

## 13. Deployment, Operations, and CI

`backend/docs/deployment.md` was added and covers:

- backend and frontend installation/build;
- required and operational environment variables;
- starting Uvicorn and running it under a supervisor;
- TLS, reverse proxy, CORS, and real-client-IP handling;
- `/healthz` (liveness) and `/readyz` (database readiness);
- PostgreSQL backup, migration sequencing, pooling, and restore limits;
- Chroma persistence and backup as a separate asset;
- structured logging, alert candidates, and recovery steps;
- go-live gates that require verified staging evidence.

`backend/docs/migration-plan.md` covers preflight, backup, apply order, validation, and rollback limits.

`.github/workflows/ci.yml` was added. It runs on push/PR, uses Python 3.11 and Node 20, installs the backend requirements (including ingestion and rate-limit extras), runs `compileall` and pytest with `DATABASE_URL=sqlite://`, and runs `npm ci` plus `npm run build`. It has not executed on GitHub, so its result is `IMPLEMENTED_UNVERIFIED`.

Not provided or not verified:

- no container image or infrastructure-as-code was deployed;
- no HTTPS certificate, domain, or production reverse proxy was configured;
- no real secret manager was exercised;
- no staging or production monitoring/alerting destination was configured;
- no backup or restore drill was run.

---

## 14. Limitations, Blockers, and Final Verdict

### Blockers

1. **No verified isolated staging PostgreSQL database.** Migrations `002` and `003` cannot be applied, ingestion cannot run against PostgreSQL, and RLS cannot be tested.
2. **Chroma is restored locally but not deployed.** `backend/rag` now contains the 263-document corpus and passes local retrieval (31/31 place queries, MRR 0.97), but no staging or production deployment has been exercised.
3. **Live Supabase Auth and database unverified.** Token code and unit tests exist, but no live project, JWKS, signup/login, or RLS test was performed. (Groq, OSRM, Nominatim, and Frankfurter *were* verified live and read-only in the audit pass.)
4. **No full live browser/E2E session.** The auth UI and responsive layout were verified in a browser, but an authenticated user/admin journey against a live backend was not, because the checkpointer requires PostgreSQL.
5. **Migration SQL is unexecuted.** Static review found no schema mismatch with the models, but that is not proof of PostgreSQL/Supabase compatibility.
6. **Live PostgreSQL schema is incompatible with the current ORM.** The database is pre-`002` (no `external_id`, `name_ar`, `description_ar`, `metadata`, `price_status`, `hours_status`), while `models/place.py` requires all of them. Place queries against the configured database would fail until migrations `002`/`003` are applied and the dataset is imported.
7. **Resolved in this pass:** the repository RAG corpus was empty. It is now restored to `263` documents with approval, verified through the default `ChromaStore`, and covered by the full backend suite.

### Documented residual risks

- The deterministic fallback is a keyword/heuristic classifier. It covers the tested Arabic and English recommendation, planning, small-talk, and pending-answer cases, but an unusual phrasing could still be misrouted while the LLM is unavailable. Ambiguous input ends with a safe `fallback_unavailable` message rather than a fabricated plan.
- The chat retry idempotency is content- and time-based (15-minute window), not a client-supplied idempotency key. Re-sending the same text twice within the window is treated as a retry; this is the intended behaviour for the current UI but would not distinguish a deliberate repeated message from a retry. A future schema change could add an explicit idempotency key.
- Intent classification remains model-dependent. Deterministic decoding stabilises the tested queries and the fallback now handles outages, but the classifier is not a substitute for a fully rule-based router.

### Required human actions before the next gate

1. Provision a physically isolated staging PostgreSQL database and set `REHLA_STAGING_DATABASE_URL`, `REHLA_STAGING_CONFIRMED=1`, and the expected host/database assertions.
2. Run `000_preflight_checks.sql`, review the output, take a `pg_dump`, then apply `002` and `003` with explicit approval.
3. Chroma is restored locally; re-run the evaluation against the eventual staging/production collection and confirm the same retrieval behavior after deployment.
4. Verify Supabase Auth, PostgreSQL, and Chroma live from the deployment network; re-confirm Groq/OSRM/Nominatim/Frankfurter from that network.
5. Review and enable RLS for chat tables; confirm the Data API cannot read them with anon/authenticated keys.
6. Run a real browser E2E journey for a user and an admin, including PDF upload, manual verification, ingestion approval, and PDF export.
7. Run the CI workflow and a backup/restore drill, then update this report with the new evidence.

### Final determination

**Verdict: NOT READY**

The local implementation, agent routing, RAG lifecycle, frontend, and safety guards are now verified to a high standard, and the audit fixed three real conversational/retrieval defects with regression tests. The repository RAG corpus was restored with approval and now retrieves all 31 evaluation place queries at top-5 (MRR 0.97). The repository still cannot be called staging-ready or production-ready while the live PostgreSQL schema is pre-migration, migrations `002`/`003` are unexecuted, and Supabase Auth/deployment evidence is unverified. The verdict reflects missing verified infrastructure and evidence, not a claim that the local code is unusable.
