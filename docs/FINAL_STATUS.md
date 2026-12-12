# FINAL STATUS — Rehla Guide

Date: 2026-12-12 · Phases 1–5 complete · pre-push hardening in progress · no
commit, reset, or clean performed.

## What is working

A bilingual (Arabic / English) Egypt trip planner. The user can name one city,
several cities, or «كل حاجة في مصر», answer the app's questions in any order or
all at once, change the plan mid-chat, and ask guide questions without losing
the plan. Replies are grounded in the database and the 263-chunk travel corpus,
prices are shown in the traveller's currency plus EGP, and a 429/timeout/garbage
LLM response still produces a complete deterministic plan.

## Final numbers

| Item | Value |
|---|---|
| Cities in the registry (DB-backed) | **9** — Cairo, Luxor, Aswan, Giza, Siwa Oasis, Alexandria, Hurghada, Saint Catherine, Sharm El-Sheikh |
| Places | **37** (Cairo 8, Luxor 5, Giza 4, Aswan 4, Siwa 4, Alexandria 3, Saint Catherine 3, Hurghada 3, Sharm 3) |
| Activities | **13** |
| Human-verified records | **0** (all rows still `verified: false`) |
| RAG corpus | **263** documents, collection `rehlai_knowledge` (sparse/BM25 live) |
| Backend test suite | **489 passed, 3 skipped, 8 warnings** in a clean CI venv (67 subtests in the main env) |
| Frontend tests | **3 files / 6 tests passed** (also on Node 22.24.0) |
| Frontend build | **35 modules**, 0 npm vulnerabilities |
| Offline fuzz (latest Part A run) | **504 conversations / 0 code bugs**, 576 data gaps (I1=10, I15=28, I5=538) |
| Live fuzz (last completed run, 2026-12-11) | **50 conversations / 0 code bugs**, 88 data gaps (all thin-data) |
| Current live I11–I19 rerun | **blocked** — backend was down at handoff; see `PRE_PUSH_REPORT.md` |
| Live T1–T7 replay | 7/7 as specified (previous run) |
| CI clean run | compileall 0; `489 passed, 3 skipped`; `npm ci` 0 vulns; 6/6 tests; 35-module build |

## What the pre-push round changed

1. **Security review.** No critical/high access-control defect. All
   admin/ingestion routes require an admin token; chat ownership is checked
   before the graph and on every history read; JWT signature/issuer/audience/
   expiry/`sub` are verified and the application role comes only from
   `app_metadata.role`; uploads sanitize names, check magic bytes and enforce
   size limits; SQL is parameterized; errors are generic. Fixed a
   credentialed-CORS risk: `CORS_ORIGINS=*` is now rejected at startup and
   `backend/.env` is loaded before settings are read.
2. **Regression tests.** Added `backend/test_security_access.py` (401/403/404
   and names-only debug-route checks, wildcard CORS rejection) and a chat
   429 test in `backend/test_rate_limit.py`; suite total rose to 489.
3. **CI readiness.** The workflow now installs `requirements-dev.txt` (the old
   one omitted pytest/httpx) and uses Node 22 (vitest 5 does not support
   Node 20). A clean venv and a clean frontend copy both pass the exact CI
   commands.
4. **Dependency/dead-code cleanup.** Removed `dotenv==0.9.9` (deprecated
   shadow of `python-dotenv`), `ortools` (only a test stub used it), and the
   unused `DEFAULT_CLUSTER_KM` constant.
5. **Empty-database check.** `staging_base_schema.sql` and migrations 000–005
   each apply twice without error; seeds are idempotent. The checked-in seeds
   produce 9 extra places, not the full 37; the 28 core places need the
   external `rehlaai_rag_data_enhanced.json` import.
6. **Secret scan.** 86 tracked files and 102 commits: no real secret. The only
   pattern hits are intentional test fixtures in `backend/test_chats_api.py`;
   history contains only `.env.example`, never a real `.env`.

## Honest remaining limits

- **Data thinness, not code, is the remaining fuzz failure.** 37 places across
  9 cities cannot fill every day of a multi-day, multi-city plan with two
  visits. The plan names what was dropped and keeps totals partial; adding
  places or shortening the trip is the fix.
- **Nothing is verified.** All 37 places and 13 activities still need a human
  fact-check; `Verified` stays 0.
- **The live I11–I19 rerun is not complete.** The backend at
  `127.0.0.1:8000` was not running at handoff, so only the offline suite and
  the previous live run are evidence. Start the backend and run
  `python tests/live_probe_fuzz.py --conversations 50` before relying on the
  live result.
- **A fresh database is not the 37-place database.** The core 28 places come
  from an external dataset; `RUN.md` documents the guarded import.
- **Groq free-tier caps** (429 / token exhaustion) frequently force the
  deterministic path. It is complete and grounded, but reads like a structured
  summary rather than polished prose.
- **Dense RAG is broken on this machine** (`torchvision` circular import); live
  retrieval is sparse/BM25. The retrieval fixes were verified against the real
  263-document sparse index.
- **Supabase RLS is not enabled/verified** on the live project. The backend
  connects as the table owner and bypasses RLS; enabling it needs policies
  tested against the real project (documented in `FINAL_READINESS_REPORT.md`).
- **Inter-city times are road estimates**; flights and trains are not modelled.
- **Fuzzers check structure, language, grounding, money arithmetic and state
  retention — not tone.** A human still has to read the replies.

## Evidence files

- `RUN.md` — install, run, migration, test and troubleshooting commands
- `docs/PRE_PUSH_REPORT.md` — verdict, findings, severity table, checklist
- `tests/fuzz_conversations.py`, `tests/live_probe_fuzz.py`,
  `tests/live_probe_trip_flow.py`
- `FUZZ_FAILURES.md`, `LIVE_PROBE_TRANSCRIPTS.md`, `TRIP_FLOW_TRANSCRIPTS.md` —
  generated evidence (git-ignored)
- `qa-artifacts/` — CI/secret-scan logs (git-ignored)
- `docs/AUTONOMOUS_USER_TEST_REPORT.md` **B.12–B.13** — audit and root causes
- `docs/TASK_STATUS.md` — phase-by-phase status

At the end of this audit the frontend was running at
`http://127.0.0.1:5173`; the backend was not running at
`http://127.0.0.1:8000`.
