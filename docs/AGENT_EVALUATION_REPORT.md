# RehlaAI — Agent Evaluation Report

**Date:** 2026-12-04
**Branch:** `feature/rehla-updates` (HEAD `b31db12`)
**Scope:** Orchestrator, collector, RAG, places, budget, scheduler, validation, revision, state composition, and external tool integrations.

This report evaluates each agent's routing, contract, failure behaviour, and test coverage. It distinguishes live evidence from local/mocked evidence.

---

## 1. Agent Inventory

| Agent | Responsibility | Main file |
|---|---|---|
| Orchestrator | Classify intent, extract trip updates and a standalone knowledge question, resolve pending clarifications, detect revisions | `backend/agent/agents/orchestrator/agent.py` |
| Collector | Merge trip updates, deterministically ask only for missing required fields | `backend/agent/agents/collector/agent.py` |
| RAG | Call the retrieval tool and build a grounded answer with citations | `backend/agent/agents/rag/rag.py` |
| Places | Select must-visit and interest-based places, clarify ambiguous names | `backend/agent/agents/places/agent.py` |
| Budget | Price places, convert currency, stay within budget, report unknown costs honestly | `backend/agent/agents/budget/agent.py` |
| Scheduler | Build a daily schedule with travel time, opening hours, and dropped-place reporting | `backend/agent/agents/scheduler/agent.py` |
| Validation | Check plan/day/budget invariants, retry the scheduler once, or ask the user | `backend/agent/agents/validation/agent.py` |
| Revision | Apply add/remove/date/budget changes with snapshot and rollback | `backend/agent/agents/revision/agent.py` |
| Compose | Deterministically combine answer, clarification, and stage response | `backend/agent/graph/main_graph.py` |

State contracts live in `backend/agent/graph/state.py`; message history uses `add_messages`, `rag_answer` and `agent_results` use additive reducers.

---

## 2. Test Evidence

| Scope | Tests | Result |
|---|---|---|
| All `backend/agent` tests | 129 | **passed** |
| Agent stages only (budget, places, scheduler, RAG, validation) | 47 | **passed** |
| Full backend suite | 236 | **passed** |
| New LLM sampling tests | 3 | **passed** |
| New hybrid-weight tests | 4 | **passed** |
| Graph/RAG lifecycle tests | 24 | **passed** |

The 4 warnings are dependency deprecations (SWIG, LangGraph), not agent failures.

---

## 3. Orchestrator Evaluation

### 3.1 Intents

`plan`, `rag`, and `end` are the only allowed intents. Additional structured fields are `trip_updates`, `itinerary_edits`, `knowledge_question`, `clarification_question`, and `clarification_answer`.

### 3.2 Live routing results

| Message | Expected | Observed |
|---|---|---|
| رشحلي أهم الأماكن السياحية في القاهرة. | `rag` | `rag` |
| هل أحتاج فيزا للسفر إلى مصر؟ | `rag` | `rag` |
| ما أفضل وقت لزيارة الأقصر؟ | `rag` | `rag` |
| ما تاريخ بناء الأهرامات؟ | `rag` | `rag` |
| خطط لرحلة 3 أيام في القاهرة بميزانية 5000 جنيه. | `plan` | `plan` |
| أريد السفر إلى أسوان لمدة 4 أيام. | `plan` | `plan` |
| مرحبا | `end` | `end` |
| شكرا جزيلا | `end` | `end` |

**8/8 representative single-turn messages routed correctly.**

### 3.3 Determinism

The target query was repeated 12 times across three contexts: **12/12 `rag`**.

Before the fix, one of four repeats in the plain context returned `plan`. Root cause and fix are documented in `RAG_DIAGNOSTIC_REPORT.md` §3.

### 3.4 Reconciliation rules

- A `rag` intent is preserved when the only extracted updates are `destination`, `interests`, or `must_visit_places`.
- Any real planning field (`duration_days`, `start_date`, `traveler_count`, `nationality`, `budget_amount`, `budget_currency`, `starting_point`) promotes a mixed turn to `plan`.
- `end` clears any knowledge question.
- Pending clarification answers are separated from separate factual questions.

### 3.5 Residual risk

- Classification is model-dependent; there is no rule-based fallback classifier.
- If the LLM is unavailable, `_normalize_decision(None, …)` returns `("plan", {}, None)`, producing the questionnaire rather than a clear service error. This is an intentional existing degradation covered by tests, but it is a poor user experience during an outage.

---

## 4. Collector Evaluation

### 4.1 Required fields

The collector requires nine fields before planning:

1. `destination`
2. `starting_point`
3. `duration_days`
4. `start_date`
5. `traveler_count`
6. `nationality`
7. `budget_amount`
8. `budget_currency`
9. `interests`

`interests` may be an explicit empty list (meaning "no preference"); only `None` is treated as missing.

### 4.2 Deterministic behaviour

- Exact ISO dates are accepted; ambiguous values such as `March`, `2027-03`, or `2027-02-30` are dropped and re-asked.
- Duplicate/conflicting updates are cleaned.
- The agent never writes `response`; it writes `clarification_prompt` and `missing_information`, which the composer merges.
- Already-collected fields are not re-asked.

### 4.3 Live progression

In the 12-scenario planning thread:

| Turn | Added | Still missing after turn |
|---|---|---|
| 4. Plan Cairo, 3 days, 5000 EGP | destination, duration, budget | starting_point, start_date, traveler_count, nationality, interests |
| 8. Start date | start_date | starting_point, traveler_count, nationality, interests |
| 9. Two travellers, Egyptian | traveler_count, nationality | starting_point, interests |
| 10. Budget 8000 EGP | budget (already set) | starting_point, interests |
| 11. Start at Tahrir | starting_point | interests |

No loop, no repeated field, no skipped field. Pass.

---

## 5. RAG Agent Evaluation

- Uses a tool schema with a single `rag_tool` and allows up to five retrieval calls.
- Splits multi-topic questions into separate queries.
- Answers only the orchestrator's standalone knowledge question, not the full combined message.
- Builds citations from actual tool results, de-duplicated by `(query, doc_id)`, with excerpts capped at 400 characters.
- On provider failure, returns `agent_results.rag.status = "failed"` with no citations.

Live target query: `rag` workflow, 7 citations, Arabic answer, no clarification. See `RAG_DIAGNOSTIC_REPORT.md`.

---

## 6. Places Agent Evaluation

- Uses `search_places` and `get_places` tools.
- Supports must-visit names and interest categories.
- Uses Arabic-aware normalization and name matching (tests: `test_name_matching.py`, `test_arabic_matching.py`).
- Asks a focused clarification when a requested place is ambiguous, offering candidate names.
- Does not fabricate places; unknown names become clarification requests.
- Tests pass under the agent suite.

**Residual risk:** live place selection against the real database was not exercised (staging/DB blocked); coverage uses fakes and SQLite fixtures.

---

## 7. Budget Agent Evaluation

- Prices each selected place from ticket data, including Egyptian/foreigner and adult/student variants where available.
- Converts non-target currencies through Frankfurter.
- **Unknown prices are never treated as zero.** `total_cost=None`, `priced=False`, `unknown_components`, and warnings are recorded.
- Computes known totals, confirmed totals, unknown costs, and `price_complete`.
- Drops optional places to respect the budget; must-visit places are protected.
- Supports a pending budget decision when the request is ambiguous.
- Conversion failure produces an explicit unknown cost, not a fabricated number.

Live Frankfurter probe: `USD→EGP` returned a rate successfully. Failure-path tests cover unreachable service, HTTP error, and conversion failure.

---

## 8. Scheduler Agent Evaluation

- Uses OR-Tools where available; falls back to an estimate matrix when OSRM is unavailable.
- Travel time source is recorded per leg (`osrm`, `estimate`, or `unknown`).
- Opening hours:
  - known closed day → place not scheduled;
  - unknown/conditional hours → scheduled with `opening_status="unknown"` and a warning, not treated as closed.
- Unknown travel is not silently assumed; the leg is labelled and warned.
- Dropped places are reported, distinguishing must-visit from optional.
- Return-to-start time and warnings are recorded.

Live OSRM probe: a Cairo two-point matrix returned distances and durations successfully.

---

## 9. Validation Agent Evaluation

- Validates object types, agent success, positive duration, ISO start date.
- Validates plan day count, sequential numbering, and dates.
- Validates coordinates.
- Cross-checks:
  - budget-approved places vs selected places;
  - duplicates and inclusion/exclusion conflicts;
  - must-visit places are not excluded;
  - costs and totals are valid;
  - approved places do not exceed the budget;
  - currency and limit match the request;
  - scheduled places are budget-approved;
  - arrival/leave/travel consistency;
  - no duplicate place across the plan;
  - all must-visit places are scheduled.
- Retries the scheduler once for schedule-only errors; otherwise asks the user.
- Writes `plan_valid`, `validation_errors`, `retry_scheduler`, and `validation_retries`.

Tests pass, including Arabic failure summaries.

---

## 10. Revision Agent Evaluation

- Detects an existing revisable plan and treats changes as revisions, not a new trip.
- Supports add/remove places, date/duration/budget/traveller/interests/starting-point changes.
- Takes a snapshot before rerunning and rolls back if a stage fails.
- Recovers an interrupted revision on the next turn so a half-updated plan is not left behind.
- Asks a focused question for ambiguous changes ("make it cheaper" without an amount, unsupported bookings, exact times).
- Rollback and interrupted-revision tests pass.

---

## 11. External Services

### 11.1 Live availability (read-only)

| Service | Call | Result |
|---|---|---|
| Nominatim | Geocode "Cairo" | OK — returned `القاهرة, مصر` at 30.0444, 31.2357 |
| Frankfurter | USD→EGP | OK — rate returned |
| OSRM | Cairo Tahrir → Giza matrix | OK — distances and durations returned |

These calls were read-only and did not persist or activate data.

### 11.2 Failure handling (network-free tests)

12 tests assert:

- OSRM unreachable, HTTP error, non-OK code, missing matrices, invalid JSON → clear `RuntimeError`.
- Nominatim service error, empty result, invalid coordinates, out-of-range coordinates → clear error.
- Frankfurter unreachable/HTTP error → `ValueError`; conversion failure → unknown cost, not zero.

### 11.3 Not verified

- Authenticated/paid external services.
- Rate-limit or quota behaviour under production load.
- Live geocoding for every city in the dataset.

---

## 12. Strengths

1. **Deterministic guardrails around an LLM.** The collector, revision matcher, option matcher, and composer are deterministic; the LLM classifies and extracts, but does not decide field completeness.
2. **Honest data handling.** Unknown prices, hours, and travel times are labelled, not fabricated.
3. **Strong invariant validation.** The validation agent cross-checks places, budget, and schedule rather than trusting upstream output.
4. **Rollback safety.** Revision snapshots prevent half-updated plans.
5. **Good failure semantics.** External failures become explicit errors or unknowns, not silent zeros.
6. **Citation provenance.** RAG answers carry document ids, scores, and source metadata.

---

## 13. Weaknesses and Risks

| Risk | Severity | Notes |
|---|---|---|
| LLM outage defaults to planning questionnaire | Medium | `_normalize_decision(None)` returns `plan`. Consider a clear "assistant unavailable" reply. |
| Orphan user message on graph failure | Low/Medium | Retry can duplicate a user turn; needs idempotency key. |
| Intent classification is model-dependent | Medium | Deterministic temperature helps; no rule fallback. |
| Arabic BM25 quality unmeasured at scale | Medium | Only fixture corpus tested. |
| Live DB place selection untested | Medium | Requires staging PostgreSQL. |
| Live Supabase Auth untested | High for deployment | Code/tests only. |
| No production RAG corpus | High for deployment | Fresh checkout returns no documents. |
| Agent suite relies on fakes for LLM/DB/geo | Expected | Appropriate for CI, but not a substitute for staging E2E. |

---

## 14. Verdict

**Agent logic verdict: PASS (local, plus live routing/RAG/external-service probes).**

The agents are well-structured, deterministic where it matters, and honest about missing data. The audit fixed the routing determinism and hybrid-provenance defects that could produce wrong user experiences.

**Deployment verdict: NOT READY**, for the same infrastructural reasons as the project-wide report: migrations, staging PostgreSQL, live Supabase, and a populated production vector corpus are still required.
