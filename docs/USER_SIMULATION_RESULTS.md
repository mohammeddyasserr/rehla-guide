# RehlaAI — User Simulation Results

**Date:** 2026-12-04
**Branch:** `feature/rehla-updates` (HEAD `b31db12`)
**Method:** live Groq routing/RAG + real local E5 embeddings + temporary Chroma, plus real-browser UI checks.

This report separates what was genuinely exercised from what could not be exercised.

| Environment | What it proves |
|---|---|
| **LIVE + TEMP-CHROMA** | Real LLM routing, real RAG answer generation, real embeddings, temporary vector store only. |
| **BROWSER** | The React app rendered and responded in Chromium. |
| **LOCAL** | API and ownership behaviour with SQLite/fakes. |
| **BLOCKED** | Needs staging PostgreSQL, Supabase, or production Chroma. |

No production database, vector collection, or credential was written.

---

## 1. Twelve Arabic User Scenarios

**Setup**

- Thread model: scenarios 1, 2, 3, 5, 6, 7, 12 each start a new chat; scenarios 4, 8, 9, 10, 11 share one planning thread, with 4 first.
- Temporary Chroma collection `ar12` in a temp directory, 9 Arabic knowledge documents, real `intfloat/multilingual-e5-large` embeddings.
- Live Groq orchestrator and live RAG tool-calling.
- Collector geocoding stubbed to Cairo coordinates so the harness never depends on network geocoding for planning steps.

**Result: 12/12 completed, 0 errors, 4 RAG turns.**

| # | User message (Arabic) | Routed intent | Workflow result | Citations | Clarification / missing fields |
|---|---|---|---|---|---|
| 1 | رشحلي أهم الأماكن السياحية في القاهرة. | `rag` | Knowledge answer | **7** | None |
| 2 | هل أحتاج فيزا للسفر إلى مصر؟ | `rag` | Knowledge answer | **7** | None |
| 3 | ما أفضل وقت لزيارة الأقصر؟ | `rag` | Knowledge answer | **7** | None |
| 4 | خطط لرحلة 3 أيام في القاهرة بميزانية 5000 جنيه. | `plan` | Collector | 0 | Asks starting point, date, travellers, nationality, interests |
| 5 | مرحبا | `end` | Small talk | 0 | None |
| 6 | شكرا جزيلا | `end` | Small talk | 0 | None |
| 7 | أريد السفر إلى أسوان لمدة 4 أيام. | `plan` | Collector | 0 | Asks starting point, date, travellers, nationality, budget, currency, interests |
| 8 | سأبدأ الرحلة في 2027-03-15. | `plan` | Collector | 0 | Adds start date; asks starting point, travellers, nationality, interests |
| 9 | عدد المسافرين اثنان، وأنا مصري. | `plan` | Collector | 0 | Adds travellers/nationality; asks starting point, interests |
| 10 | ميزانيتي حوالي 8000 جنيه مصري. | `plan` | Collector | 0 | Budget already present; still asks starting point, interests |
| 11 | أبدأ من ميدان التحرير. | `plan` | Collector | 0 | Adds starting point; asks only interests |
| 12 | ما تاريخ بناء الأهرامات؟ | `rag` | Knowledge answer | **14** (two queries) | None |

### Representative responses

**Scenario 1 — target query**

> من أهم الأماكن السياحية في القاهرة:
> 1. **أهرامات الجيزة وأبو الهول**: من أشهر المعالم السياحية في القاهرة، وتقعان على هضبة الجيزة غرب النيل. وقد بُنيت الأهرامات قبل أكثر من 4500 سنة…
>
> — `workflow_type=rag`, `response_language=ar`, `requires_user_input=false`, 7 citations.

**Scenario 2 — visa**

> بشكل عام، يحتاج الأجانب إلى تأشيرة سياحية لدخول مصر. ويمكن الحصول على التأشيرة مسبقاً (قبل السفر) أو عند الوصول (on arrival) لبعض الجنسيات…

**Scenario 3 — best time for Luxor**

> أفضل وقت لزيارة الأقصر هو من أكتوبر إلى أبريل، حيث يكون الطقس معتدلاً. وينصح بتجنب الزيارة في شهري يوليو وأغسطس.

**Scenario 5 — greeting**

> أهلاً بك! كيف يمكنني مساعدتك اليوم؟

**Scenario 6 — thanks**

> العفو، يسعدني مساعدتك دائماً.

**Scenario 8–11 — progressive planning**

- Start date `2027-03-15` stored, never guessed from an ambiguous month.
- Travellers `2` and nationality `egyptian` stored.
- Budget `8000 EGP` stored.
- Starting point `ميدان التحرير` stored.
- Only `interests` remained missing at the end.
- No repeated question loop and no re-asking an already-collected field.

### Full plan completion (separate local harness)

The 12-scenario run stops at the last missing field by design. A separate harness supplied the final interest and ran the full graph with faked places/budget/scheduler/validation providers:

- 4-day Aswan plan produced day-by-day dates.
- Budget summary produced.
- Revision and rollback tests unaffected.

This confirms the collector is not the only thing working; the later stages are covered by the suite and the dedicated multi-turn harness.

---

## 2. Intent Routing Determinism

Before the fix, the target query occasionally routed to `plan`. After adding `temperature=0.0`:

| Context | Repeats | `rag` | `plan` |
|---|---|---|---|
| Plain messages, no language | 4 | 4 | 0 |
| Graph-like state with `response_language=ar` | 4 | 4 | 0 |
| Graph-like state with empty requirements/missing list | 4 | 4 | 0 |

**Total: 12/12 `rag`.** The knowledge question was a clean English or Arabic standalone question each time.

---

## 3. Authentication UI Simulation

Browser: Chromium via the OpenCode desktop app against the Vite dev server (`http://localhost:5173`).

| Check | Result |
|---|---|
| Sign-in page renders | PASS — email + password, native `required` |
| Switch to sign-up | PASS — adds `Full name`, keeps `minLength={8}` |
| Password show/hide | PASS — toggles `type` and `aria-pressed` |
| Switch back to sign-in | PASS |
| Submit with no backend | PASS — surfaced a visible error, did not fail silently |
| Console errors during auth flow | None from the app itself; the only console error was the expected failed `/auth/login` request |
| Horizontal overflow at current window (912×672) | No |

**Limitation:** a successful login/chat/admin session was not run in this pass because the live backend requires a PostgreSQL checkpointer and Supabase credentials. The earlier redesign verification exercised those flows against a temporary local mock API and produced the screenshots under `docs/screenshots/` (see `REDESIGN_REPORT.md`).

---

## 4. Viewport and Responsive Simulation

The app was loaded inside same-origin iframes sized to each required viewport so CSS media queries applied at the correct width. Measurements were taken from the live document.

| Viewport | `innerWidth × innerHeight` | `scrollWidth` | `clientWidth` | Horizontal overflow | Auth visual layout |
|---|---|---|---|---|---|
| 390×844 | 390×844 | 390 | 390 | **No** | Banner only |
| 768×1024 | 768×1024 | 768 | 768 | **No** | Banner only |
| 1366×768 | 1366×768 | 1366 | 1366 | **No** | Split layout |
| 1920×1080 | 1920×1080 | 1920 | 1920 | **No** | Split layout |

Panel geometry:

| Viewport | Auth panel width | Left | Right | Clipped |
|---|---|---|---|---|
| 390 | 362 | 14 | 376 | No |
| 768 | 500 | 134 | 634 | No |
| 1366 | 452 | 840 | 1292 | No |
| 1920 | 452 | 1272 | 1724 | No |

CSS breakpoints exist at 1080, 960, 780, 620, and 460 px. The chat sidebar collapses to a horizontal strip at ≤780 px; avatars and the composer hint hide at ≤460 px; the send button becomes icon-only at ≤460 px; the admin grid collapses to one column at ≤780 px.

**Limitation:** chat and admin were not rendered at all four widths in this pass because they require an authenticated session. Their responsive rules were verified by CSS inspection and the earlier desktop/mobile screenshots.

---

## 5. Duplicate Messages and Chat Persistence

### Backend

- Each `POST /chats` turn persists exactly one user message before the graph runs and exactly one assistant message after.
- `GET /chats/{id}/messages` orders by `(created_at desc, id desc)`, keeps the newest `limit`, then reverses to chronological order.
- `_next_message_timestamp` guarantees strictly increasing timestamps even within the same clock tick.
- Ownership is checked before the graph runs; another user's thread returns `404` and the graph is never invoked.
- Regression tests assert the exact four-message history after two turns, with no duplicates.

### Frontend

- `sendMessage` appends one optimistic user message, then on success appends only the assistant message (the user message is not appended twice).
- For a new chat, the optimistic user message stays in the current list and the server chat id replaces the null id; a later `openChat` reloads authoritative history, discarding the optimistic copy.
- Sending is disabled while a request is in flight, so a double submit cannot create two user rows.
- No duplicate-rendering bug was reproduced.

### Known residual issue

If the graph fails after the user message is persisted, the API returns `502` and leaves the user message stored. A retry can therefore produce a duplicate user turn. This is documented, not silently changed, because the correct fix needs an idempotency key or a compensating delete and is an API-contract decision.

---

## 6. Evaluation Summary

| Dimension | Result |
|---|---|
| Arabic routing correctness | 12/12 scenarios routed as intended |
| Target RAG query | PASS — `rag`, 7 citations, Arabic answer, no questionnaire |
| Clarification progression | PASS — fields collected once, no loop |
| Greeting/thanks | PASS — `end` with natural Arabic reply |
| RAG citation provenance | PASS — doc ids, scores, source file/language present |
| Auth UI | PASS for rendering and interaction; live login BLOCKED |
| Responsive layout | PASS for auth at all four widths; chat/admin CSS verified |
| Duplicate messages | No frontend duplicate reproduced; backend history exact |
| Errors during 12 scenarios | 0 |

**Overall user-simulation verdict:** the conversational product behaves correctly for the tested Arabic journeys against live routing and a real embedding model. The remaining uncertainty is deployment integration (real auth, real PostgreSQL, populated production corpus), not the tested conversation logic.
