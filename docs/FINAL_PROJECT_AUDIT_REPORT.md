# RehlaAI — Final Project Audit Report

**Repository:** `D:\rehla-guide-github`
**Branch:** `feature/rehla-updates`
**HEAD:** `b31db12`
**Audit date:** 2026-12-04
**Working tree:** pre-existing and new changes remain uncommitted. Nothing was committed, pushed, merged, reset, cleaned, or reverted. No production database, migration, or Chroma write was performed.

---

## 1. Executive Summary

The project was audited end to end: backend startup/wiring, RAG, intent routing, clarification, chat persistence, agents (collector, places, budget, scheduler, validation, revision), auth, admin, ingestion, external services, and the React frontend.

Three genuine defects were reproduced and fixed with regression tests:

| # | Defect | Root cause | Fix |
|---|---|---|---|
| 1 | The same Arabic recommendation flipped between `rag` and `plan`, causing either a correct RAG answer or a planning questionnaire. | Orchestrator classification used default sampling (`temperature` unset, model default > 0). | `ask()` now forwards an explicit `temperature`; the orchestrator uses `temperature=0.0`. |
| 2 | A destination extracted from a knowledge question forced the turn into planning, so RAG answered and then the collector asked for a full itinerary. | `_normalize_decision` promoted **any** `trip_updates` to `plan`. | Only real planning fields override an explicit `rag` intent; `destination`/`interests`/`must_visit_places` alone do not. |
| 3 | Hybrid retrieval claimed `dense+sparse` and `HYBRID` provenance while `rag_tool` ran with `sparse_weight=0`. | `HybridRetriever` fused/reported sparse hits regardless of weight; `rag_tool` defaulted sparse off despite a "hybrid" description. | Zero-weight retrievers are skipped and not reported; `HYBRID` requires both active; `rag_tool` defaults to true hybrid (`sparse_weight=1`). |

**Verification highlights**

- Backend suite: **236 passed, 4 warnings in 42.14 s**.
- `compileall`: exit **0**.
- Frontend production build: exit **0** (Vite 6.4.6).
- Live Groq orchestration of the target query: **12/12 `rag`** after the fix (previously 11/12, with one `plan`).
- Live Arabic RAG turn (`رشحلي أهم الأماكن السياحية في القاهرة.`): `workflow_type=rag`, **7 citations**, Arabic answer, no clarification.
- 12 Arabic user scenarios: **0 errors**, 4 RAG turns, correct routing and progressive plan collection.
- Live OSRM, Nominatim, and Frankfurter calls all succeeded (read-only).
- Auth UI re-checked in a real browser at 390×844, 768×1024, 1366×768, and 1920×1080: **no horizontal overflow, no console errors**.
- Importer dry run: **28 normalized, 0 rejected, 0 writes**.

**Verdict: NOT READY for staging/production.** The local code and tests are strong, but a verified staging PostgreSQL, executed migrations `002`/`003`, a populated production Chroma corpus, live Supabase Auth, and a full live E2E session remain unavailable or unapproved. Details in `FINAL_READINESS_REPORT.md` §14.

---

## 2. Scope and Method

The audit followed the mandated priority order:

1. Startup and connectivity.
2. RAG integration.
3. Intent routing and clarification.
4. Duplicate messages and chat persistence.
5. Agents.
6. Auth, admin, ingestion.
7. Frontend and polish.

Method for each area:

1. Reproduce behaviour (live where safe, mocked/SQLite where infrastructure is blocked).
2. Trace the root cause in code.
3. Make a minimal fix only for confirmed defects.
4. Add a regression test that fails without the fix.
5. Re-run targeted and full suites, compile checks, and the frontend build.

Evidence is labelled by environment:

| Label | Meaning |
|---|---|
| **LIVE** | Exercised against a real external service or real model. |
| **TEMP-CHROMA** | Real embeddings and real Chroma code in a temporary directory/collection; production collection untouched. |
| **LOCAL** | Executed locally with SQLite, fakes, or in-memory stores. |
| **BROWSER** | Driven through the in-app Chromium browser. |
| **BLOCKED** | Requires infrastructure, credentials, or approval that was not available. |

No secrets were printed. No `.env` file was created or modified.

---

## 3. Environment and Constraints

- Python virtualenv: `D:\rehla-guide-github\.venv`.
- Backend test command: `python -m pytest backend -o addopts="" -q`.
- `backend/pytest.ini` sets `addopts = -q`; a second `-q` suppresses the final summary, so the audit overrode it with `-o addopts=""`.
- Real embedding model cached at `D:\hf_cache\hub\models--intfloat--multilingual-e5-large`; loaded without download.
- Node/npm at `C:\Program Files\nodejs` (not on the default shell PATH).
- Live Groq is configured and reachable from the backend environment.
- `backend/.env` is present locally but was never read aloud or added to the repo.

**Hard constraints honoured**

- No connection to production PostgreSQL or `DATABASE_URL` for writes.
- No `REHLA_STAGING_DATABASE_URL` was configured, so no staging apply was attempted.
- No migrations `002`/`003` executed.
- No production Chroma collection created, reset, or written.
- No persistent dataset import or activation.
- No commit, push, merge, reset, clean, or broad revert.

---

## 4. Verification Matrix

| Area | Status | Evidence |
|---|---|---|
| Backend import and app wiring | LOCAL | `main.py` imports; OpenAPI lists `/healthz`, `/readyz`, `/auth/*`, `/chats*`, `/admin/places*`, `/admin/ingestion/*`; debug routes absent when disabled. |
| `/healthz` liveness | LOCAL | `200 {"status":"ok"}`, no external calls. |
| CORS preflight | LOCAL | `200` with `access-control-allow-origin: http://localhost:5173`. |
| Unauthenticated chat access | LOCAL | `/chats` and `/chats/{id}/messages` return `401`. |
| Full backend suite | LOCAL | **236 passed**, 4 dependency deprecation warnings. |
| Compile check | LOCAL | `compileall` exit `0`. |
| Frontend production build | LOCAL | Vite build exit `0`. |
| Intent routing determinism | **LIVE** | 12/12 `rag` for the target query across three graph-like contexts. |
| Arabic RAG lifecycle | **LIVE + TEMP-CHROMA** | `rag` workflow, 7 citations, Arabic answer, no clarification. |
| 12 Arabic scenarios | **LIVE + TEMP-CHROMA** | 0 errors; 4 RAG turns; progressive planning. |
| RAG retrieval (dense/BM25) | **TEMP-CHROMA** | Arabic Cairo documents returned; real E5 embeddings. |
| Hybrid-weight honesty | LOCAL | 4 new regression tests. |
| Collector clarification | LIVE + LOCAL | Progressive missing-field prompts; no loop observed. |
| Places/budget/scheduler/validation/revision | LOCAL | Existing + new tests pass. |
| Auth token verification | LOCAL | 401/403 matrix, HS256/ES256, issuer/audience/subject. |
| Chat ownership and history | LOCAL (SQLite) | Owner isolation, ordering, limit, no duplicate history rows. |
| Admin places and ingestion | LOCAL (SQLite) | CRUD, upload limit, rollback, non-admin 403, dry run. |
| Rate limiting | LOCAL | Memory backend, per-user chat, per-IP auth. |
| External services failure handling | LOCAL | 12 network-free failure tests. |
| External services live availability | **LIVE** | OSRM, Nominatim, Frankfurter all reached successfully. |
| Auth UI | **BROWSER** | Sign-in/sign-up toggle, password toggle, error surfaced, no console errors. |
| Responsive layout | **BROWSER** | No overflow at 390, 768, 1366, 1920. |
| Chat/admin live E2E against real backend | BLOCKED | Checkpointer requires PostgreSQL; staging unavailable. |
| Supabase Auth live | BLOCKED | No live project/session used. |
| Migrations and PostgreSQL behaviour | BLOCKED | Not executed. |
| Production Chroma corpus | BLOCKED | `backend/rag` contains no `chroma.sqlite3`. |

---

## 5. Defects Found and Fixed

### Defect 1 — Non-deterministic intent routing

**Files:** `backend/agent/llm.py`, `backend/agent/agents/orchestrator/agent.py`
**Symptom:** The Arabic query `رشحلي أهم الأماكن السياحية في القاهرة.` was classified `rag` most of the time but occasionally `plan`. A `plan` classification led to the collector questionnaire instead of a knowledge answer.
**Root cause:** `ask()` never sent a `temperature`, so the provider's default stochastic sampling applied to a classification task.
**Fix:**

- `ask()` and `_json_fallback()` accept and forward an optional `temperature`.
- `_interpret()` passes `temperature=0.0`.
- Regression tests in `backend/agent/test_llm.py` assert the value is forwarded and that the orchestrator sends `0.0`.

**Evidence:** three graph-like contexts × four repeats = 12/12 `rag` after the fix.

### Defect 2 — Destination-only knowledge question forced into planning

**Files:** `backend/agent/agents/orchestrator/agent.py`, `backend/agent/graph/test_combined_turns.py`
**Symptom:** Even with a `rag` intent, extracting `destination=Cairo` from "recommend places in Cairo" promoted the turn to `plan`; RAG ran, then the collector demanded dates, travellers, budget, and interests.
**Root cause:** `_normalize_decision` set `intent = "plan"` whenever `trip_updates` was non-empty.
**Fix:** override a `rag` intent only when the update contains a real planning field:

```python
planning_fields = set(trip_updates) - {"destination", "interests", "must_visit_places"}
if intent != "rag" or question is None or planning_fields:
    intent = "plan"
```

A genuine combined turn (`destination + duration_days + visa question`) still becomes `plan`. Regression tests cover both cases.

### Defect 3 — Hybrid retrieval misreported sparse fusion

**Files:** `backend/rag/retrieval/hybrid.py`, `backend/agent/tools/rag_tool.py`, `backend/rag/retrieval/test_hybrid_weights.py`
**Symptom:** `rag_tool` returned `methods_used: ["dense", "sparse"]` and documents marked `hybrid_retrieval` while its default `sparse_weight=0` meant BM25 never contributed. This made citations and diagnostics misleading.
**Root cause:** `HybridRetriever` always ran sparse search, always fused its hits, and marked overlap `HYBRID` based on membership rather than contribution.
**Fix:**

- Skip dense/sparse retrieval when its weight is `0`.
- Only add a method to `methods_used` when it actually ran and returned hits.
- Mark `HYBRID` only when both weights are positive and the document appears in both lists.
- `rag_tool` defaults to `sparse_weight=1`, matching its documented hybrid behaviour.

**Regression coverage:** `test_zero_sparse_weight_skips_sparse_and_reports_dense_only`, `test_zero_dense_weight_skips_dense_and_reports_sparse_only`, `test_both_methods_active_marks_overlap_as_hybrid`, `test_both_weights_zero_returns_nothing`.

### Defect 4 — Graph-level Arabic RAG lifecycle was untested

**File:** `backend/agent/graph/test_combined_turns.py`
**Gap:** Existing graph tests covered RAG routing but not retrieval → citations through the full graph.
**Fix:** added `test_arabic_recommendation_returns_rag_answer_with_citations`, which drives orchestrator → RAG → tool registry → citation construction and asserts no clarification.

---

## 6. Documented Defects and Limitations (not fixed)

These are recorded rather than silently changed, because fixing them requires product or infrastructure decisions.

1. **Orphan user message on graph failure.** `POST /chats` persists the user message before invoking the graph. A graph failure returns `502` but leaves the user message stored; a retry can produce a duplicate user turn. Fixing this needs an idempotency key or a compensating delete, which changes the API contract.
2. **LLM-unavailable fallback defaults to planning.** `_normalize_decision(None, …)` returns `("plan", {}, None)`. When the orchestrator is unavailable, the user gets the questionnaire instead of an explicit service-unavailable message. Existing tests intentionally accept this degradation.
3. **No production RAG corpus.** `backend/rag` has no `chroma.sqlite3`, so a real backend RAG call returns no documents until ingestion runs into an approved collection.
4. **Production Chroma ingestion is unapproved.** The importer and sync code can target an isolated collection, but no approved run was performed.
5. **Intent classification remains model-dependent.** Deterministic decoding makes the target query stable, but a genuinely ambiguous message can still be routed differently from a human's expectation. There is no rule-based fallback classifier.
6. **Arabic BM25 quality is unmeasured at scale.** The temporary collection proves retrieval works; it does not measure precision/recall on the full 28-place corpus.
7. **Chat/admin live E2E is blocked.** A live backend requires a PostgreSQL checkpointer; no staging database was available.

---

## 7. Backend and Agent Verification

### 7.1 Startup and routing

- App title `Rehla Guide`; OpenAPI paths verified.
- Debug endpoints (`/test_api_keys`, `/test_retrieval`) are only registered when `ENABLE_DEBUG_ENDPOINTS` is true and require an admin.
- `lifespan` fails fast if Supabase is unconfigured and builds the graph with the PostgreSQL checkpointer. This is why the live app cannot start on SQLite.
- CORS defaults to `http://localhost:5173`; no wildcard.

### 7.2 Intent, collector, and clarification

Live 12-scenario run (see `USER_SIMULATION_RESULTS.md`):

- Greeting and thanks → `end`.
- Visa, best time, history, and Cairo recommendations → `rag`.
- "Plan 3 days in Cairo with 5000 EGP" → `plan`, asks only for the five remaining fields.
- Follow-ups progressively add start date, travellers/nationality, budget, and starting point until only `interests` remains.
- No clarification loop was observed.

### 7.3 Agents

- **Places:** Arabic normalization/matching tests pass; geocoding is called only when needed.
- **Budget:** partial/unknown costs stay unknown, not zero; conversion failure is explicit; 3 new/partial-budget tests pass.
- **Scheduler:** unknown/conditional hours are not treated as closed; honesty tests pass.
- **Validation:** retries and failure paths pass.
- **Revision:** rollback and interrupted-revision recovery pass.
- See `AGENT_EVALUATION_REPORT.md` for detail.

### 7.4 Auth, admin, ingestion, rate limits

- 89 targeted tests passed for health, chats, admin places, importers, and rate limiting.
- Chat ownership, 401/403 matrices, HS256/ES256, and application-role isolation pass.
- Admin PDF upload limit, rollback on index failure, non-admin rejection, and place CRUD pass.
- Importer dry run: 28 normalized, 0 rejected, 0 database/activation/deletion/Chroma writes.
- Rate limiting: memory backend by default; Redis backend fail-closed unless configured otherwise.

---

## 8. RAG Verification

Full detail in `RAG_DIAGNOSTIC_REPORT.md`.

Summary:

- Temporary Chroma collection with the real `intfloat/multilingual-e5-large` embedder.
- Dense and BM25 both retrieve Arabic Cairo attractions for the target query.
- Live RAG agent returned 7 citations with Arabic snippets and source metadata.
- Graph-level test asserts `workflow_type=rag`, citations present, `clarification_prompt=None`, `requires_user_input=False`.
- Production collection was not opened or written.

---

## 9. Frontend Verification

- Production build: **exit 0**, 34 modules, JS 281.53 kB (85.96 kB gzip), CSS 54.66 kB (11.30 kB gzip).
- Browser (Chromium):
  - Sign-in renders email/password with native validation.
  - Switching to sign-up adds `Full name` and preserves `minLength={8}`.
  - Password show/hide toggles `type` and `aria-pressed`.
  - Invalid submit surfaces an error message; no silent failure.
  - No console errors on the auth flows.
- Responsive emulation inside same-origin iframes:

| Viewport | `scrollWidth` | `clientWidth` | Horizontal overflow | Auth visual |
|---|---|---|---|---|
| 390×844 | 390 | 390 | No | Banner only |
| 768×1024 | 768 | 768 | No | Banner only |
| 1366×768 | 1366 | 1366 | No | Split layout |
| 1920×1080 | 1920 | 1920 | No | Split layout |

- CSS breakpoints at 1080, 960, 780, 620, and 460 px cover the required widths.
- Chat/admin interactive checks were previously performed against a temporary mock API (see `REDESIGN_REPORT.md`); they were not repeated against a live backend because the checkpointer requires PostgreSQL.

---

## 10. Security Review

| Area | Finding | Status |
|---|---|---|
| Token verification | Signature, expiry, issuer, audience, subject, and `authenticated` role checked. | VERIFIED (local) |
| Application role | Read only from verified `app_metadata.role`; request/user metadata cannot grant it. | VERIFIED (local) |
| Cross-user chats | Ownership from token; other users get 404. | VERIFIED (local) |
| Admin surface | Admin role required; debug endpoints disabled by default. | VERIFIED (local) |
| Upload validation | `.pdf` extension + `%PDF` magic bytes; 25 MB limits. | VERIFIED (local) |
| Path traversal | `Path(filename).name`; UUID-based storage paths. | VERIFIED (inspection) |
| SQL injection | SQLAlchemy ORM/parameterised queries. | VERIFIED (inspection) |
| XSS | React escaping; no `dangerouslySetInnerHTML`. | VERIFIED (inspection) |
| CORS | Explicit origins, credentials enabled, no wildcard. | VERIFIED (inspection) |
| Rate limiting | Per-user chat, per-IP auth, configurable Redis, fail-closed. | VERIFIED (local) |
| Secrets in repo | No `.env` added; `.env.example` contains placeholders only. | VERIFIED |
| RLS / Data API | Must be enabled and tested on the real Supabase project. | BLOCKED |

---

## 11. Automated Evidence

### Full backend suite

```powershell
& 'D:\rehla-guide-github\.venv\Scripts\python.exe' -m pytest backend -o addopts="" --no-header -p no:cacheprovider -q
```

Result: `236 passed, 4 warnings in 42.14s`.

The 4 warnings are dependency deprecations (SWIG and LangGraph), not failures.

### Compile check

```powershell
& 'D:\rehla-guide-github\.venv\Scripts\python.exe' -m compileall -q backend
```

Result: exit `0`.

### Frontend build

```powershell
$env:Path = "C:\Program Files\nodejs;$env:Path"
& "C:\Program Files\nodejs\npm.cmd" run build   # from frontend/
```

Result: exit `0`; Vite 6.4.6; 34 modules.

### Importer dry run

```powershell
& 'D:\rehla-guide-github\.venv\Scripts\python.exe' -m importers.run `
  --source 'D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json' `
  --report 'C:\Users\LENOVO\AppData\Local\Temp\opencode\rehla_dry_run_current.json'
```

Result: exit `0`; 28 normalized, 0 rejected; 0 database/activation/deletion/Chroma writes.

### Targeted suites

- `test_health.py test_chats_api.py test_admin_places_api.py importers test_rate_limit.py`: **89 passed**.
- Graph/RAG/orchestrator: **24 passed** (including the new lifecycle test).
- Hybrid weights: **4 passed**.
- LLM sampling: **3 passed**.

---

## 12. Blockers and Required Human Actions

1. **Staging PostgreSQL.** Provision an isolated staging database, set `REHLA_STAGING_DATABASE_URL`, `REHLA_STAGING_CONFIRMED=1`, and expected host/database assertions.
2. **Migrations.** Run `000_preflight_checks.sql`, take a `pg_dump`, then apply `002` and `003` with explicit approval.
3. **Production Chroma corpus.** Ingest into an approved non-production collection, validate retrieval quality, then promote under approval.
4. **Live Supabase Auth.** Verify signup/login/JWKS/roles against the real project.
5. **Full live E2E.** Start the backend with PostgreSQL, run a real user and admin session, including upload, verification, ingestion approval, and PDF export.
6. **RLS.** Enable and test RLS on the exposed `public` tables.
7. **CI and backup drill.** Run the workflow and a restore drill, then update the readiness report.

---

## 13. Final Verdict

**NOT READY for staging or production.**

The local implementation, agent routing, RAG lifecycle, frontend, and safety guards are verified to a high standard. The blocking gaps are infrastructural and evidentiary: unexecuted migrations, no verified staging database, no populated production vector corpus, untested live Supabase Auth, and no full live E2E session. The defects found in this audit were fixed and regression-tested; the remaining risk is deployment integration, not missing local code.
