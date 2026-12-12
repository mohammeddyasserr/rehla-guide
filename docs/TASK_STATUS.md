# TASK_STATUS — General trip-planning hardening

Date: 2026-12-11
Phase: **Phases 1–5 complete (G1–G12 + fuzzer/live probes)**.

## 0. Part A work-in-progress (2026-12-12)

Real-chat defects D1–D10 and invariants I11–I19. All work is uncommitted.

| Step | Status |
|---|---|
| D1 one totals function + EGP identity hiding | Code done; validation suite green |
| D2 lunch placement + day end | Done (scheduler); suite green |
| D4 importance/must-see data + allocation | Done; seeds applied |
| D5 route order + transfer penalties | Done; suite green |
| D8 short Arabic summary + plurals + ≤3 warnings | Done; suite green |
| D9 add-vs-new scope question | Implemented; unit + offline + live pass |
| D10 DB-backed place/activity lists | Implemented; unit + offline + live pass |
| Fallback routing of "Plan … must-see" | Fixed: planning verb + trip fact now outranks recommendation phrases (regression test added) |
| D6 same-area grouping | Fixed: an area is never chunked across days when there is one area per day (Cairo Islamic test added) |
| New plan after an old one | Fixed: replacing the destination drops an auto-derived starting point, so a new Cairo plan no longer keeps Luxor and drops every visit (collector regression tests added) |
| Checkpointer resilience | Fixed: Supabase checkpointer now uses a checked connection pool (no more stale-connection 502s); `psycopg-pool` pinned |
| Full backend suite | **478 passed, 3 skipped** (re-run 2026-12-12 after Part A edits; collector/scheduler/checkpointer edits rerun) |
| `live_probe_fix_round.py` | Before/after replay kept in `FIX_ROUND_TRANSCRIPTS.md`: **3 reproduced before, 0/26 after** |
| I11-I19 offline fuzz | 504 conversations / 0 code bugs / 576 data gaps (`I1=10`, `I15=28`, `I5=538`; the +69 I5 gaps come from keeping a walkable area on one day instead of splitting it) |
| I11-I19 live fuzz | 50-conversation run in progress against the fixed backend |
| Frontend tests / build | 6/6 tests passed; build 35 modules in 781 ms; `npm audit` 0 |
| A3 reports (B.13, DATA_COMPLETENESS, FINAL_STATUS) | DATA_COMPLETENESS updated; B.13/FINAL pending live run |
| PART B pre-push audit (gated) | Scans and clean-state runs done; `PRE_PUSH_REPORT.md` pending live run |

## 0b. Continuation run (2026-12-12, second session)

STEP 0 verified: working tree still uncommitted (HEAD `b31db12`, no commits made);
`python -m pytest -o addopts="" -q` in `backend` → **478 passed, 3 skipped, 46 subtests passed in 40.28s**.
`curl http://127.0.0.1:8000/readyz` → connection refused (backend is not running).
Live fuzz is therefore paused; waiting for the owner to start the backend with:
`cd backend; python -m uvicorn main:app --host 127.0.0.1 --port 8000`.
Proceeding with ITEM 2 (security review), ITEM 3 (CI/audit) which need no live server.

### ITEM 2 — security review (completed)

Reviewed `main.py`, `routes/auth.py`, `routes/ingestion.py`, `routes/places.py`,
`routes/chats.py`, `services/auth.py`, `services/rate_limit.py`,
`services/api_keys_rotator.py`, and `importers/`.

Verified controls: Supabase JWT signature (JWKS RS256/ES256 or optional HS256
secret), issuer/audience/expiry/`iat`/`sub` required, role only from
`app_metadata.role`; all admin/ingestion routes require admin; chat ownership is
checked before the graph and on every history read; PDF uploads are sanitized
(`Path(...).name`), magic-checked and size-limited; ingestion uploads are
extension-checked and capped at 25 MB; SQL is ORM/parameterized; error responses
are generic with details only in server logs; `/test_api_keys` is absent unless
`ENABLE_DEBUG_ENDPOINTS` is true and then requires admin, returning only key
variable names (never values).

Fixed: `CORS_ORIGINS=*` is now rejected at import because credentialed CORS is
always on (`backend/config/settings.py`); `.env` is loaded before settings are
read so CORS config is not silently ignored.

Tests added: `backend/test_security_access.py` (10 tests, 21 subtests) proves
ingestion/admin endpoints are 401 without a token and 403 for a `user` token,
admin account creation is admin-only, `/test_api_keys` is 404 by default and
401/403/200 with names-only when enabled, and wildcard CORS is rejected; one
chat rate-limit 429 test added to `backend/test_rate_limit.py`.

Full suite after the security changes: **489 passed, 3 skipped, 67 subtests**.

### ITEM 3 — CI-readiness and pre-push audit (completed except live run)

**3a. Clean CI-style backend run.** A fresh venv outside the repo
(`%TEMP%\opencode\rehla-ci-venv`) installed exactly what
`.github/workflows/ci.yml` installs: `requirements-dev.txt` (which includes
`requirements.txt`), `requirements-ingestion.txt`, and
`requirements-rate-limit.txt`. With `DATABASE_URL=sqlite://`,
`PYTHONPATH=backend`, and `PYTHONIOENCODING=utf-8`:

```
python -m compileall -q .        -> 0
python -m pytest -c pytest.ini . -> 489 passed, 3 skipped, 8 warnings in 28.26s
```

The 3 skips are the env-gated embedding tests
(`REHLA_RUN_EMBEDDING_TESTS=1`); they skip identically on Linux. The run was
repeated after uninstalling `ortools` and the legacy `dotenv` package, proving
neither is needed.

**CI fixes.** `ci.yml` now installs `requirements-dev.txt` (the old workflow
installed only `requirements.txt`, so `pytest`/`httpx` were missing on a clean
runner) and uses Node **22** (vitest 5.1.2 requires `^22.12 || ^24 || >=26`;
Node 20 was in the old workflow). Frontend was verified with Node 22.24.0:
**6/6 tests, 35-module build**.

**3b. Secret scan.** 86 tracked files and all **102** commits scanned for
Groq/OpenAI/GitHub/Slack/AWS/Google keys, private keys, credentialed DB URLs,
bearer/JWT literals, and long secret assignments. **No real secret found.**
The only four pattern hits are deliberate test fixtures in
`backend/test_chats_api.py` (an intentionally wrong HMAC secret and a
DB-URL-instead-of-project-URL assertion) at working-tree lines 450/506 and
commit `6f71651` lines 748/804. Git history has only `.env.example`, never a
real `.env`. Local ignored files (`backend/.env`, `.env.backup-*`,
`.env.staging.local`) contain real local credentials and remain ignored.
Evidence: `qa-artifacts/secret_scan_2026-12-12.txt` (ignored).

**3c. Stale/dead code.** Fixed: removed the deprecated `dotenv==0.9.9` package
(it shadowed `python-dotenv`), removed `ortools` (only a test stub imported it;
stub also removed), and removed the unused `DEFAULT_CLUSTER_KM` constant in
`agent/tools/itinerary_planning.py` (the live value is `PLANNER_CLUSTER_KM` in
`planner_config.py`). Remaining pyflakes hygiene only (unused imports/locals in
`budget.py`, `scheduler/agent.py`, `place_overview.py`, `dense.py`, `hybrid.py`,
some tests; no behaviour change) is listed in `PRE_PUSH_REPORT.md` and left
unfixed to avoid unrelated edits.

**3d. Empty-database migrations and seeds.** Against a throwaway real
PostgreSQL server: `staging_base_schema.sql`, `000`–`005` were each applied
**twice** with no error; `seed_extra_places.py` inserted 9 and skipped 9 on the
second run; `seed_place_importance.py` updated 5 and skipped 32 on both runs.
Result: `places=9`, `importance=5`, `must_see=0`, `activities=13`, ingestion/chat
tables empty. **Finding:** the 28 core places are not reproducible from the repo
alone; they come from the external `rehlaai_rag_data_enhanced.json` dataset via
`python -m importers.run` (dry-run by default). `RUN.md` and the report state
this explicitly.

**3e. Frontend clean install.** `npm ci` in a temporary copy of `frontend/`
(with no `.env*`) reported **0 vulnerabilities**, **6/6 tests**, and a
**35-module build**. Running `npm ci` in the live tree failed with `EPERM`
because the owner's running Vite server holds `esbuild.exe` and
`rollup.win32-x64-msvc.node`; those two files were left untouched and the rest
of the clean `node_modules` was restored. The dev server was **not** restarted.

**3f. Live fuzz I11–I19.** Still blocked: `GET /readyz` returns connection
refused. Start it with
`cd backend; python -m uvicorn main:app --host 127.0.0.1 --port 8000`
and the 50-conversation run can proceed.

**3g. Docs and stopping point.** Wrote `RUN.md`, updated `README.md`,
`docs/FINAL_STATUS.md`, `docs/DATA_COMPLETENESS.md`, and added
`docs/AUTONOMOUS_USER_TEST_REPORT.md` **B.13**. Wrote
`docs/PRE_PUSH_REPORT.md` with verdict **NOT READY** solely because the live
I11–I19 rerun is missing; every code/CI/security/migration finding that could
be fixed locally is fixed and verified. Final check at stop:
`curl http://127.0.0.1:8000/readyz` → **HTTP 000**. No commit, push, reset,
clean, or history rewrite was performed; HEAD is still `b31db12`. To resume,
start the backend and run `python tests/live_probe_fuzz.py --conversations 50`;
if it exits 0 with `0 code bugs`, change the verdict to **READY WITH FIXES**.

## 1. Current status

| Item | Status | Evidence |
|---|---|---|
| Backend | **Not running at handoff** | `curl http://127.0.0.1:8000/readyz` → HTTP 000; live fuzz blocked |
| Frontend | Running | `http://127.0.0.1:5173/` → 200 |
| Backend test suite | Pass | Clean CI venv: **489 passed, 3 skipped, 8 warnings in 28.26s**; main env: 67 subtests |
| Frontend build/tests | Pass | Clean copy: 0 vulnerabilities, 6/6 tests, 35 modules; also on Node 22.24.0 |
| Current live I11–I19 fuzz | **Blocked** | Backend down; run `python tests/live_probe_fuzz.py --conversations 50` after starting it |
| Phase 2 live replay (a)–(f) | Pass | 8/8 checks passed; raw replies and stored slots in section 3 |
| Phase 3 live scenarios A–D | Pass | 24/24 checks passed; per-day table and seeded activities in section 2b |
| Phase 4 live scenarios | Pass | **47/47 checks passed**; Arabic/English, SAR/USD/EGP, visa gap, thin city (section 2c) |
| Phase 4 failure simulation | Pass | 429, timeout, malformed output all return the complete deterministic plan (section 2c) |
| Phase 1 (G1, G3) | Done | DB city registry + ordered merged city slots (section 4) |
| Phase 2 (G2, G4, G5) | Done | Scope/sightseeing, required-slot policy, intent routing (section 2) |
| Phase 3 (G6, G7, G8) | Done | Rules as data, solver quality, activities as data (section 2b) |
| Phase 4 (G9–G12) | Done | Money clarity, UI language/warnings, LLM resilience, data completeness (section 2c) |
| Phase 5 (fuzzer + live probes) | Done | 500 offline + 50 live conversations, **0 code bugs**; exact T1–T7 replay passes (section 9) |

## 2. Phase 2 behaviour implemented

### G2 — general scope and all-places requests

- **Country/all-city phrases** («كل حاجة»، «كل الأماكن»، «كل المدن»، «مصر كلها»، «everything»، «all cities»، «all places») resolve through the DB city registry to `destination_scope = "country"` with `destination = "Egypt"`. Cities are allocated across the available days; any city that cannot fit is reported with an explicit reason instead of being silently dropped.
- **Omitted-city reporting** now survives all the way to the API: the places stage emits `destination_warnings`, and the scheduler merges them into `trip_plan.warnings`. Example from the live run: «رحلة 5 أيام لا تكفي لتغطية كل المدن المطلوبة؛ هذه الخطة لا تشمل سيوة، سانت كاترين، الغردقة، شرم الشيخ. أضف أيامًا أكثر لتشملها.»
- **Generic sightseeing** («كل المعالم»، «المعالم السياحية»، «أماكن سياحية»، «tourist attractions»، «سياحة»، «معالم») means **no interest filter**. It is never searched as a literal category and never echoed as an interest. The deterministic reading wins over a model-supplied `"sightseeing"` interest.
- **Zero-result retry**: if a filtered search returns nothing for a city that has DB places, the places stage retries unfiltered for that city before replying. «لا توجد أماكن» is only used when the city has zero DB places. This works per city for multi-city trips.
- The `cities` list remains the ordered source of truth; `destination` is only the comma-joined mirror.

### G4 — required slots only, defaults, one clarification message

- Required slots are only: **cities / ALL scope**, **duration (days or dates)**, **travelers**.
- Every message and the conversation history are read before asking. Only genuinely missing required slots are asked, in one short message.
- A filled or already-asked slot is never asked again; the latest explicit value wins (for example 2 days → 3 days, and the summary states the final value).
- Safe defaults:
  - start date = tomorrow (with an explicit assumption warning);
  - nationality = foreign-tourist tier when unstated (asked at most once, with an explicit warning);
  - budget optional: the plan is generated without it and only the estimated total is shown;
  - interests = all places;
  - starting point optional, defaults to the first destination city (Cairo for country scope) and never blocks planning.
- Planning starts immediately once the required slots exist; the budget stage never blocks plan generation.

### G5 — intent robustness

- Handles plan request, plan edit, plan refresh, knowledge question, small talk, off-topic, and mixed turns (for example a knowledge question in the middle of planning).
- «اديني خطة…» with an existing plan and no requested change shows/refreshes the stored plan (`last_plan_response`); it never answers «ما الذي تودّ تغييره؟».
- Actionable changes are executed and the full plan is re-solved with merged slots:
  - «عاوز الخطة فيها كل أماكن X و Y» → re-scope + rerun places;
  - «ضيف X» → add place;
  - «غير لـ N أيام» → duration change.
  A clarification question is asked only when a turn has zero actionable content.
- Deterministic classifier first; if uncertain, a tiny-prompt LLM classification is used. If the provider is unavailable, the deterministic fallback preserves slots and the existing plan.
- Repeating an identical message is idempotent (refresh, no loop, no failure).
- «والأسعار؟» / «prices?» / «هل احتاج فيزا؟» / «كم سعر تذكرة الكرنك؟» route to RAG. The plan and stored slots stay untouched. (The visa question is routed correctly; the corpus has no visa records, so Phase 4 returns the deterministic “not covered” answer instead of guessing.)

## 2b. Phase 3 behaviour implemented (G6–G8)

### G6 — rules as data, no city branches in the solver

- `backend/data/place_areas.json` maps every active place `external_id` (28/28) to a nullable `sub_area` such as `east_bank`, `west_bank`, `downtown`, `island`. `backend/agent/tools/place_areas.py` reads it; DB metadata `sub_area` / `raw.sub_area` wins when present. `Place.sub_area` flows from `places_tools._serialize_place` into the scheduler.
- `backend/data/city_profiles.json` gives each city an optional `base`; `city_registry.CityRecord.base_id`, `city_base_ids()` and `base_id_for_city()` expose it. Cairo and Giza share `greater_cairo`; any city without a stored base is its own base. The old "Cairo+Giza single base" branch is gone.
- `backend/data/city_travel.json` plus `backend/agent/tools/travel_table.py` hold inter-city legs as data: Luxor↔Aswan 200 min (`curated_estimate`, label `estimate`), Cairo↔Alexandria 150 min, Cairo↔Giza 30 min. An absent pair is derived from OSRM when coordinates exist and otherwise from a straight-line estimate, always labelled `estimate`; no city-specific code path remains.
- The cluster distance is `PLANNER_CLUSTER_KM` in `backend/agent/tools/planner_config.py` (default 80), not a literal in the solver.
- Synthetic proof: `test_synthetic_city_pair_reads_from_the_data_table` plans Alphaville→Betatown from a `TravelLeg` row with zero code change; `test_explicit_city_base_overrides_distance` proves an explicit shared base wins over distance.

### G7 — solver quality (generic for any cities)

- `planner_config.py` owns daily window `08:00–18:00` (`PLANNER_DAY_START`/`PLANNER_DAY_END`), 60-minute lunch, minimum 2 items/day, target day end `14:00`, minimum major-visit duration `60`, max 3 user warnings, and the `400 km` long-transfer threshold.
- Days are allocated proportionally to place count; a long incoming road leg (≥ `PLANNER_LONG_TRANSFER_KM`) borrows a day from the largest base so the destination is not left with zero visits (logged, not user-facing).
- Within a city, places are grouped by `sub_area`, then ordered by proximity; a sub-area is not split across days when avoidable. Inter-city transfers are explicit `kind=transfer` blocks with their real duration, counted inside the day window and never clamped or overlapped with a visit. Lunch is inserted before the first afternoon visit and travel after lunch is counted.
- A day ends at or after `14:00` whenever at least 3 items are available; no day drops below 2 items while places remain elsewhere unless the city itself has fewer (a transfer-only day is the only exception and is shown as such).
- Visit duration uses the DB value and enforces a sensible per-type minimum; raised/defaulted durations go to `Schedule.logs`, not user warnings. Dropped places are returned in `trip_plan.dropped_places` with a reason. Only 3 warnings are user-facing; `warnings_all` keeps the rest and overflow goes to `logs`.
- Covered by `backend/agent/agents/scheduler/test_phase3_solver.py` (19 tests): synthetic travel table, sub-area grouping, window/lunch/minimum items, `≥14:00` target, dropped-with-reason, transfer cursor, long-transfer rebalance, currency-failure resilience.

### G8 — activities as data

- `backend/data/activities.json` seeds 13 high-confidence rows for the DB cities: felucca rides, sound-and-light shows, optional hot-air balloon, optional Abu Simbel full-day excursion, plus a few well-known walks. Every row has `verified: false`; unknown prices stay `null` (never invented). `backend/agent/tools/activities.py` validates and exposes them.
- Activities are placed as `kind=activity` stops in suitable morning/sunset/evening slots alongside places. Optional activities are skipped when the day has no room; an excursion linked to a selected place is skipped instead of duplicated. Excursions stay optional and only appear when the day count allows.
- `frontend/src/UserWorkspace.jsx` (`ItineraryView`) renders activity, transfer and lunch blocks, each day's window/start/end/item count, and dropped places. Unknown-priced activities show `غير متاح`; the confirmed total excludes them and the unconfirmed list includes them.
- i18n keys for transfer/lunch/unknown leg/hours/window/durations/dropped/travel estimate/compressed trip were added in English and Arabic.

### Phase 3 live verification (2026-12-11, fresh sessions)

All 24 scenario checks passed on the final run. The scenarios were: 3 days Luxor+Aswan; 2 days Luxor+Aswan; 7 days all Egypt; 2 days country scope. Every plan was valid, no clarification was asked after the second turn, both cities appeared where requested, transfer blocks and activities were present, windows were respected, and warnings were ≤3 (overflow was kept in `warnings_all`/`logs`).

Per-day end rule (`end`, `items`, violation of "≥3 items but ends before 14:00"):

```
A: [(1, '17:30', 5, False), (2, '16:37', 3, False), (3, '17:51', 3, False)]
B: [(1, '17:30', 5, False), (2, '17:51', 3, False)]
C: [(1, '16:41', 3, False), (2, '15:33', 3, False), (3, '15:55', 3, False), (4, '17:29', 4, False), (5, '17:48', 0, False), (6, '17:37', 5, False), (7, '16:45', 3, False)]
D: [(1, '18:00', 3, False), (2, '17:00', 3, False)]
```

Scenario C detail: the 588-minute Alexandria→Luxor road leg occupies day 5 as an explicit travel-only day (0 visits, transfer shown with its real measured duration) and day 6 then carries all 5 Luxor stops. No Luxor place is dropped any more (`dropped: []` for C), and every day with 3+ available items ends at or after `14:00`. A transfer-only day is the documented exception to the ≥2-items rule because no usable visiting time remains.

Seeded activities printed by the run all carried `"verified": false` and `"price": null`, for example `luxor_felucca_sunset`, `luxor_karnak_sound_light`, `luxor_hot_air_balloon`, `aswan_felucca_sunset`, `aswan_philae_sound_light`, `aswan_abu_simbel_day_trip`, `cairo_nile_dinner_cruise`, `giza_pyramids_sound_light`, `alexandria_corniche_sunset`.

### Phase 3 key files

- New data: `backend/data/place_areas.json`, `backend/data/city_travel.json`, `backend/data/activities.json`.
- New tools: `backend/agent/tools/place_areas.py`, `backend/agent/tools/travel_table.py`, `backend/agent/tools/activities.py`, `backend/agent/tools/planner_config.py`.
- Modified: `backend/agent/agents/scheduler/agent.py`, `backend/agent/agents/validation/agent.py`, `backend/agent/tools/itinerary_planning.py`, `backend/agent/tools/places_tools.py`, `backend/agent/tools/city_registry.py`, `backend/agent/tools/budget.py`, `backend/data/city_profiles.json`, `backend/agent/i18n.py`, `frontend/src/UserWorkspace.jsx`.
- Tests: `backend/agent/agents/scheduler/test_phase3_solver.py` (19), `backend/agent/tools/test_external_service_failures.py` (cache isolation for rate failures).

## 2c. Phase 4 behaviour implemented (G9–G12)

### G9 — money clarity, one conversion path

- **One conversion module:** `backend/agent/tools/currency.py` owns all arithmetic, the configured fallback table, and the quote metadata (`from_currency`, `to_currency`, `rate`, `source`, `date`, `approximate`). `agent/tools/budget.py` still fetches/caches Frankfurter in `get_exchange_rate`, but `convert_currency` delegates to `currency.convert`; on a live-rate failure it uses the configured approximate rate instead of dropping the cost.
- **Every amount is shown twice:** the plan response, budget summary, day totals, visit costs, PDF, and frontend all carry both the traveller's currency and EGP. The frontend `ItineraryView` / print button render the same DOM, so the PDF stays in sync.
- **Rate line once at the top:** `1 SAR = 14.453373 EGP — Frankfurter, 2026-12-11`. A live rate is labelled `Frankfurter`; a fallback is labelled `configured fallback` / `سعر احتياطي مُعدّ` and `(approximate)` / `(تقريبي)`. EGP plans use an identity quote (`1 EGP = 1 EGP`).
- **Price basis and group total:** `price_basis = "per_person"`, `traveler_count`, `group_total` (per-person × travellers), `per_person_total`, and both EGP values. The budget is compared with the **group total**, with `budget_gap`, `budget_remaining`, `over_budget`, and both EGP values. Without a budget the plan shows totals only.
- **Exclusions line:** hotels, food, inter-city transport, and activities with unknown prices are stated once and remain in `excluded_costs`.
- **Saudi/Gulf/Arab nationality tier:** DB ticket keys are only `egyptian_adult` / `foreigner_adult`, defined in `backend/importers/normalize.py` (`_VISITOR_FIELDS`). Saudi and every other non-Egyptian nationality resolve to the **`foreigner`** tier in `backend/agent/agents/collector/extraction.py` (`_NON_EGYPTIAN_NATIONALITY_ALIASES` and `_parse_nationality`). The live Saudi run priced with `foreigner_adult` (warning text: “no foreigner adult price is available” for unpriced places).

### G10 — user-facing text and warning cap

- `PLANNER_MAX_USER_WARNINGS = 3` in `agent/tools/planner_config.py`; the scheduler also writes the overflow to `warnings_all` / `logs`. `routes/chats.py` caps the API-level warning list at 3 after localisation, and `ItineraryView` slices to 3.
- Replies follow `response_language`: Arabic users get Arabic warnings, Arabic place names (`place_name_ar`), and Arabic section labels; no raw interest keys (`religion`, `tourist attractions`) are shown.
- The deterministic fallback is fully bilingual; Arabic output contains `سعر الصرف`, `الأسعار للفرد الواحد`, `إجمالي الفرد`, `إجمالي المجموعة`, budget comparison, `غير مشمول`, and at most three `ملاحظة:` lines.

### G11 — LLM resilience and prompt size

- **Compact prompt payload:** `_compact_plan_payload` sends only the structured days/visits, rate quote, totals, budget comparison, exclusions, and the three displayed warnings. The orchestrator trims recent messages to 6 × 320 chars and the previous assistant response to 400 chars; the router output cap is 300 tokens.
- **Measured prompt-size reduction** (estimated tokens, full validation object → compact payload):
  - 3-day plan: **1368 → 706 tokens**
  - 7-day plan: **2870 → 1391 tokens**
  - `agent/tools/prompt_budget.py` provides the estimator; `agent/tools/test_prompt_budget.py` prints these numbers.
- **Output cap + completeness guard:** the plan writer is capped at `_MAX_PLAN_RESPONSE_TOKENS = 700`. `_plan_response_is_usable` rejects empty/refusal/truncated output that lacks totals or exclusions, so a cut-off model answer cannot replace the plan.
- **Complete deterministic fallback:** `_fallback_plan_response` always returns the full plan and summary (rate line, per-person/group totals in both currencies, budget comparison, exclusions, ≤3 warnings) in Arabic or English. It is used for 429s, timeouts, and malformed output; it never returns a stub and never blocks the plan.
- Tests: `backend/agent/agents/validation/test_phase4_resilience.py` simulates 429, timeout, and garbage output and asserts the full plan; `test_prompt_budget.py` asserts prompt shrinkage and the output cap.

### G12 — data gaps, unknown prices, completeness table

- Unknown price/hours remain `null` in data and render as `غير متاح`; unknown-price places are excluded from the confirmed total and stay listed in `unknown_costs` / the unconfirmed-costs section.
- `backend/data/extra_places.json` adds well-known places for the four thin cities. Only name, city, category, and approximate location are populated; price, hours, duration, address, and descriptions stay empty; every row is `verified: false`. `backend/scripts/seed_extra_places.py` inserts missing rows only, and `backend/data/place_areas.json` gives them sub-areas.
- `backend/scripts/data_completeness.py` writes `DATA_COMPLETENESS.md` from the active places table. Current totals: **37 places, 16 with price, 18 with hours, 28 with duration, 37 with coordinates, 34 with sub-area, 13 activities, 0 verified** (G12 seed rows intentionally unverified).
- Visa/weather/safety are never invented: `rag_agent` returns `rag_topic_missing` deterministically for those topics before any generation, including when retrieval is empty:
  - EN: “The verified guide does not cover visas yet, so I won't guess…”
  - AR: «الدليل الموثوق لا يغطي التأشيرات بعد، لذا لن أخمّن…»

### Phase 4 live verification (2026-12-11, fresh sessions)

**47/47 checks passed.** Scenarios:

- Arabic SAR: `عاوز رحله للاقصر و اسوان 3 ايام، 4 اشخاص، سعوديين، ميزانية 1000 ريال`
- English SAR, USD, and EGP versions of the same trip.
- Visa question in English and Arabic.
- Siwa Oasis with two travellers to exercise the new G12 places.

Every plan had 3 days, the correct language, a rate line with source/date, `per_person` basis with 4 travellers, both currencies on totals, a budget comparison, an exclusions line, exactly ≤3 warnings, and no raw interest keys. Example from the Arabic SAR run:

```
سعر الصرف: 1 SAR = 14.453373 جنيه مصري — المصدر: Frankfurter، 2026-12-11.
الأسعار للفرد الواحد (عدد المسافرين: 4).
إجمالي الفرد: 222.08 SAR (≈ 3209.8 جنيه مصري).
إجمالي المجموعة لعدد 4 مسافر/مسافرين: 888.32 SAR (≈ 12839.22 جنيه مصري).
ميزانيتك 1000 SAR (≈ 14453.37 جنيه مصري)؛ إجمالي المجموعة أقل منها بـ 111.68 SAR.
غير مشمول: الإقامة والطعام والانتقال بين المدن والأنشطة ذات الأسعار غير المعروفة.
```

**Simulated failures:** 429 rate limit, provider timeout, and malformed output each returned `plan_valid = true` with the full deterministic summary. All three checks passed:

```
429     PASS  rate line, day, per-person, group total, budget, exclusions, not a stub
timeout PASS  rate line, day, per-person, group total, budget, exclusions, not a stub
garbage PASS  rate line, day, per-person, group total, budget, exclusions, not a stub
```

### Phase 4 key files

- New: `backend/agent/tools/currency.py`, `backend/agent/tools/prompt_budget.py`, `backend/data/extra_places.json`, `backend/scripts/seed_extra_places.py`, `backend/scripts/data_completeness.py`, `DATA_COMPLETENESS.md`.
- New tests: `backend/agent/tools/test_currency.py`, `backend/agent/agents/budget/test_phase4_money.py`, `backend/agent/agents/validation/test_phase4_resilience.py`, `backend/agent/tools/test_prompt_budget.py`, `backend/test_extra_places_data.py`.
- Modified: `backend/agent/tools/budget.py`, `backend/agent/agents/budget/agent.py`, `backend/agent/agents/validation/agent.py`, `backend/agent/agents/orchestrator/agent.py`, `backend/agent/agents/rag/rag.py`, `backend/routes/chats.py`, `backend/agent/i18n.py`, `backend/data/place_areas.json`, `frontend/src/UserWorkspace.jsx`.

## 3. Live replay evidence (2026-12-11, fresh sessions)

All 8 replay checks passed:

```
PASS (a) asks only days+travelers
PASS (b) plan valid with Luxor+Aswan
PASS (b) no no-places text
PASS (b) no literal tourist-attractions interest
PASS (c) plan shown twice
PASS (d) all-places executes
PASS (e) all Egypt scope stored
PASS (e) plan built with DB cities
```

Raw replies and stored slots:

### (a) «عاوز رحله للاقصر و اسوان»

Reply:

```
تمام — الأقصر، أسوان.
بضع تفاصيل وسأجهّز خطتك:
• كم يومًا ستستغرق رحلتك؟
• كم عدد المسافرين؟
```

Stored: `destination = "Luxor, Aswan"`, `cities = ["Luxor", "Aswan"]`, `missing_information = ["duration_days", "traveler_count"]`. Only days + travelers were asked; start date defaulted to tomorrow and nationality to the foreign-tourist tier with warnings.

### (b) «15 ديسمبر و احنا 4 و احنا من السعوديه الميزانيه 1000 ريال و عاوز اشوف كل المعالم السياحيه في الاقصر و اسوان لمده 3 ايام»

Reply starts with a 3-day itinerary containing Luxor and Aswan places (Luxor Temple, Valley of the Kings, Memnon, Karnak, Hatshepsut, Philae, High Dam). Stored: `duration_days = 3`, `traveler_count = 4`, `start_date = "2026-12-15"`, `nationality = "foreigner"`, `budget = 1000 SAR`, `cities = ["Luxor", "Aswan"]`, `interests = []`. No «لم أجد أماكن» and no literal `tourist attractions` interest.

### (c) «اديني خطه لمده 3 ايام بالاماكن الي اروحها و ايه الانشطه الي اعملها» — twice

Both turns returned the same 3-day plan (`plan_valid = true`, 7 places in Luxor and Aswan). Neither reply contained «ما الذي تودّ تغييره؟». The second identical turn was idempotent.

### (d) «طيب انا عاوز الخطه يبقى فيها كل اماكن الاقصر و اسوان»

Reply: «حدّثتُ خطتك. إضافة كل الأماكن المتاحة في المدن المطلوبة.» Then a 3-day plan with all available Luxor/Aswan places; `cities = ["Aswan", "Luxor"]`, no clarification question.

### (e) New session: «عاوز اروح كل حاجة في مصر» → «5 ايام و احنا 2»

First reply asked only for the two genuinely missing slots:

```
تمام — مصر.
بضع تفاصيل وسأجهّز خطتك:
• كم يومًا ستستغرق رحلتك؟
• كم عدد المسافرين؟
```

Stored: `destination = "Egypt"`, `destination_scope = "country"`, `duration_days = 5`, `traveler_count = 2`. The plan was built with DB cities: `["Alexandria", "Aswan", "Cairo", "Giza", "Luxor"]`, 13 places, 5 days. The omitted-city warning named Siwa, Saint Catherine, Hurghada and Sharm El-Sheikh with the reason "a 5-day trip is too short".

### (f) Knowledge questions mid-plan

- «والأسعار؟» → RAG answer with price details; plan and slots unchanged.
- «prices?» → RAG answer in English; plan and slots unchanged.
- «هل احتاج فيزا؟» → RAG route; Phase 4 returns the deterministic «الدليل الموثوق لا يغطي التأشيرات بعد» answer; plan and slots unchanged.

## 4. Phase 1 summary (preserved)

- **G1 — DB city registry**: `backend/agent/tools/city_registry.py` is the single city source, consumed by extraction, collector, `places_tools`, places agent, revision, i18n, and RAG query expansion/relevance. A city present only in `places.city` resolves, extracts, searches and plans with no code change.
- **G3 — merged ordered city slots**: `backend/agent/agents/collector/city_slots.py`; ordered `cities` is the source of truth, `destination` is a mirror. Merge by default; only explicit replace/remove/re-scope changes the list; country scope is `destination_scope = "country"`.
- Arabic word-boundary matching fixed (Arabic punctuation such as `؟` previously broke city matching).

## 5. Key files touched in Phase 2

Modified:

- `backend/agent/agents/collector/extraction.py` — scope/all-places extraction, date ranges, generic sightseeing, origin-vs-starting-point fix, pronoun party size («احنا 4»، «we are 2»), nationality fix for "tourist attractions".
- `backend/agent/agents/collector/agent.py` — required-slot policy, defaults, one-message clarification.
- `backend/agent/agents/orchestrator/agent.py` — show-plan/change routing, deterministic-vs-LLM merge, all-places rescope, reset of per-turn state (`destination_warnings`).
- `backend/agent/agents/revision/agent.py` — show-current-plan, force places rerun, idempotent revision branch.
- `backend/agent/agents/places/agent.py` — no-filter all-places selection, unfiltered retry, generic-interest filtering, omitted/missing-city warnings, `destination_warnings`.
- `backend/agent/agents/scheduler/agent.py` — merges destination warnings into the final plan warnings.
- `backend/agent/agents/budget/agent.py` — optional budget path, default currency/nationality, assumption warnings.
- `backend/agent/graph/state.py` — `destination_warnings` field.
- `backend/agent/i18n.py` — Phase 2 messages (`plan_omitted_cities`, `plan_city_no_places`, etc.).
- `backend/agent/tools/city_registry.py` — `asks_for_everything`, `asks_for_all_places`, `_ALL_CITY_PHRASES`.

Tests added/updated:

- `backend/agent/agents/collector/test_city_slots.py` — `AllScopeExtractionTests` (country scope, all-places with/without cities, sightseeing ≠ interest).
- `backend/agent/agents/collector/test_extraction.py` — origin word, generic sightseeing, pronoun party size.
- `backend/agent/agents/collector/test_collector_agent.py` — required-slot defaults, filled-slot never re-asked, latest duration wins.
- `backend/agent/agents/orchestrator/test_phase2_routing.py` — G5 routing, idempotency, RAG mid-plan, all-places rescope, city-not-a-place.
- `backend/agent/agents/places/test_multi_city_selection.py` — omitted cities reach `destination_warnings`.
- `backend/agent/agents/scheduler/test_scheduler_honesty.py` — destination warnings reach `trip_plan.warnings`.
- `backend/agent/agents/budget/test_budget_partial.py` — optional no-budget plan includes every place.
- `backend/agent/graph/test_plan_revision.py`, `test_combined_turns.py`, `test_arabic_language.py` — updated for Phase 2 wording/defaults.

## 6. How to start the app

Backend (from `D:\rehla-guide-github\backend`):

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Frontend (from `D:\rehla-guide-github\frontend`):

```powershell
npm.cmd run dev -- --host 127.0.0.1 --port 5173
```

Notes: use system `python` 3.11, not `.venv\Scripts\python.exe` (launch failed with `Shell.NotFoundError`). Use `npm.cmd`; the PowerShell `npm` shim is blocked by execution policy.

## 7. Verification commands

```powershell
# from backend
$env:PYTHONIOENCODING='utf-8'
python -m pytest -o addopts='' -q
```

Expected: `489 passed, 3 skipped` (67 subtests with the main environment's
subtest plugin; the clean CI venv reports 8 warnings instead).

Frontend (from `D:\rehla-guide-github\frontend`):

```powershell
npm.cmd test -- --run
npm.cmd run build
```

Data completeness report (from `backend`):

```powershell
$env:PYTHONIOENCODING='utf-8'
python scripts/data_completeness.py
```

Prompt-size evidence (from `backend`):

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m pytest -o addopts='' -q agent/tools/test_prompt_budget.py -s
# 3-day prompt: 1368 -> 706 tokens
# 7-day prompt: 2870 -> 1391 tokens
```

Phase 2 live replay script (local, outside the repo): `C:\Users\LENOVO\AppData\Local\Temp\opencode\live_phase2_replay.py`; raw output in `live_phase2_out.txt` next to it.

Phase 3 live scenarios A–D (local, outside the repo): `C:\Users\LENOVO\AppData\Local\Temp\opencode\live_phase3.py`; output in `live_phase3b_out.txt` and raw API replies in `live_phase3_raw.json` next to it.

Phase 4 live scenarios (local, outside the repo): `C:\Users\LENOVO\AppData\Local\Temp\opencode\live_phase4.py`; output in `live_phase4_out.txt` and raw API replies in `live_phase4_raw.json`. Failure simulation: `phase4_failure_sim.py`, output in `phase4_failure_sim.txt`.

## 8. Phase 4 outcome and what remains

Phase 4 (G9–G12) is complete: one conversion path with rate/source/date, per-person vs group totals in the traveller's currency and EGP, budget compared to the group total, exclusions stated once, ≤3 user warnings, bilingual replies, compact prompts with a 700-token output cap, a complete deterministic fallback for 429/timeout/garbage, and a per-city completeness report with unverified facts kept null.

Remaining:

- Human review of the 13 G12 seed rows and existing rows: all rows are still `verified: false`, so `Verified` stays 0 until facts are checked. Siwa, Saint Catherine, Hurghada, and Sharm El-Sheikh each have 3–4 places but little price/hours data; those stay «غير متاح» rather than guessed.
- Environment notes (unchanged): Groq free-tier limits can force the deterministic fallback (handled); dense embeddings fail on this machine because of a `torchvision` import error, so RAG uses sparse retrieval; `/health` is 404 by design, use `/readyz`.

## 9. Phase 5 outcome — fuzzer, live probes, and the four fixes

Phase 5 is complete. The deliverables are `tests/fuzz_conversations.py` (in-process, deterministic, 500 conversations / 1,567 turns), `tests/live_probe_fuzz.py` (live app, 50 conversations), and `tests/live_probe_trip_flow.py` (exact T1–T7 plus country, one-message and mid-plan-question flows).

**Fuzz results after the fixes:**

| Run | Conversations | Code bugs | Data gaps | Invariants |
|---|---|---|---|---|
| Offline | 500 (1,567 turns, seed 20261211) | **0** | 462 | `I5-min-items=452`, `I1-city=10` |
| Live | 50 (48 sampled + 2 country) | **0** | 88 | `I5-live-min-items=88` |

The first live run found **7 code bugs** (4 mixed-script language, 3 overnight-transfer overlap); both classes are fixed and absent from the rerun. All failures, with full transcripts, are in `FUZZ_FAILURES.md`; every live turn is in `LIVE_PROBE_TRANSCRIPTS.md`.

**Root-cause fixes made during Phase 5:**

1. **Overnight transfers** — `_parse_clock` now parses extended clocks (`26:35`); a leg that would pass midnight starts earlier and ends at 24:00 with the same duration, so no visit can overlap it (`test_overnight_transfer_stays_inside_one_day_and_has_no_overlap`).
2. **Arabic retrieval** — tokenizer switched to Unicode word characters (Arabic punctuation no longer attaches to a token), and the sparse index now indexes `place_name` / `name_arabic` metadata, so `"كم سعر تذكرة الكرنك؟"` returns the Karnak prices (`test_normalize.py`, `test_sparse_index.py`).
3. **Knowledge routing** — «أعرف عن / الآثار / antiquities» now route to the guide, while «عاوز أعرف خطة 3 أيام» still routes to the planner; T1/T4 answer without resetting the plan.
4. **Geocoder timeout** — a socket `TimeoutError` is converted to the same clear error as an HTTP/URL failure, so the optional starting point is skipped instead of turning the turn into a 502 (`test_external_service_failures.py`).

**Exact real-chat replay (T1–T7), all passing:** T1 guide answer about Luxor antiquities; T2 asks only travelers; T3 2-day Luxor+Aswan plan with SAR rate, per-person/group totals and budget comparison; T4 cited excerpts with the plan preserved; T5 duration edit 2→3 days; T6 byte-identical replay of the completed T5 turn; T7 widens to all 7 Luxor+Aswan places. The country flow produced a 10-day/18-place plan with Alexandria explicitly omitted; the one-message all-cities request produced the identical plan; «والأسعار؟», «prices?», «هل احتاج فيزا؟» and «كم سعر تذكرة الكرنك؟» all left the plan unchanged.

Final counts after the Part A plus pre-push fixes: **489 backend tests passed /
3 skipped** (67 subtests in the main env), **6 frontend tests**, **35-module
build**. Data remains **9 cities / 37 places / 13 activities / 0 verified**.
The latest offline fuzz is 504 conversations / 0 code bugs; the required live
I11–I19 rerun is blocked because the backend is down. See
`docs/PRE_PUSH_REPORT.md` for the verdict and findings.

No commit, reset, or clean was performed; all work remains uncommitted as before.

2026-12-12: Created `docs/PROJECT_EXPLAINED.md` (project history from git, 13 explained topics, 25 instructor Q&A including 5 tricky ones, verified PowerShell commands); left uncommitted.

## 10. English verification run (2026-12-12, third session)

Mirroring the Arabic I11-I19 process with 52 knowledge + 14 plan English
conversations (72 turns). All work stays uncommitted; HEAD remains `b31db12`.

| Step | Status |
|---|---|
| English baseline live probe | **75 failures / 72 turns**: 69 code bugs, 6 data gaps (33 Arabic script, 24 Arabic punctuation, 3 incomplete lists, 3 unnamed gaps, 2 missing topics, 2 intake misroutes, 1 phantom lunch, 7 one-visit days) |
| Fix: bilingual/Arabic leakage | `english_text` + language-aware `readable_content`/labels/evidence; English post-generation cleaning |
| Fix: unsupported requests | Restaurant/hotel/transport gap topics; transport/hotel questions route to RAG, not intake |
| Fix: natural list phrasings | `what can I see`, `what should I do`, `what is there to see`, `must-see sights` |
| Fix: phantom lunch | A day retries without lunch when fewer than the minimum visits fit |
| Fix: tight-trip allocation | Rebalance only with zero spare places; D6 area integrity still wins with slack |
| Regression tests | `rag/test_english_answer_quality.py`, orchestrator routing, place-overview phrasings, scheduler lunch/rebalance; 39 targeted tests pass |
| English live rerun | pending |
| Arabic live rerun | pending |
| Backend suite | pending |
| Frontend tests/build | pending |
