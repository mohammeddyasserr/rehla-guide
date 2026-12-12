# Rehla Guide (RehlaAI) — شرح المشروع من الأول للآخر

> آخر تحديث: 2026-12-12
> HEAD: `b31db12` (Merge pull request #6)
> حالة الريبو: 101 commit على HEAD (102 مع كل الـ refs)، و144 entry غير متتبعة أو متعدلة في working tree (منها هذا الملف)
> الغرض: ملف مراجعة ومناقشة، مش مادة تسويقية.

الملف ده مبني على قراءة الكود والـ git history والـ docs اللي جوه الريبو، مش على الذاكرة. أي رقم أو سلوك مكتوب هنا له مصدر في الريبو، والملفات اللي فيها التفاصيل الكاملة مذكورة في آخر الملف.

الملف مقسوم 4 أجزاء:

1. إزاي المشروع اتبني من أول commit لحد دلوقتي.
2. شرح المشروع في 13 موضوع أساسي.
3. 25 سؤال متوقع من الدكتور، منهم 5 أسئلة صعبة بإجابات صريحة.
4. أوامر PowerShell جاهزة للنسخ، وكل أمر مكتوب جانبه: verified أو not verified.

---

## الجزء 1 — إزاي المشروع اتبني: من أول commit لحد HEAD

### طريقة الاستدلال

استخدمت:

```powershell
git --no-pager log --reverse --stat
git --no-pager show --stat --oneline <commit>
```

من غير أي commit أو reset أو clean. الـ HEAD الحالي هو `b31db12`، وفيه 144 entry في working tree لسه متسجلتش. الـ `git rev-list --count HEAD` بيرجع 101 commit، و`--all` بيرجع 102 لأن `origin/develop` فيه commit إضافي (`4b41356`) لسه مش مدموج. يعني المشروع اللي بيتشغل النهاردة = آخر commit + شغل hardening غير متسجل.

### نظرة سريعة على المراحل

| # | الفترة / أهم commits | اللي اتعمل |
|---|---|---|
| 1 | `03ee79e` → `63eebc5` | مستودع فاضي، بعدين FastAPI skeleton بسيط |
| 2 | `70b85ca` → `44e9993` | توصيل قاعدة البيانات، embeddings محلية، rotation لمفاتيح Groq |
| 3 | `1d4b49a` → `1bd9b8e` | RAG retrieval، ingestion، upload |
| 4 | `1549270` → `06f0d8d` | LangGraph وmulti-agent planner |
| 5 | `6f71651` | Supabase Auth، ملكية الشات، migration 001 |
| 6 | `bd90001` | React UI، admin places، ingestion UI |
| 7 | `b31db12` | دمج develop في main |
| 8 | بعد `b31db12` (غير متسجل) | إصلاحات QA والأمان والـ CI والـ docs |

### Phase 1 — من مستودع فاضي لـ FastAPI skeleton

**المشكلة:** أول commit (`03ee79e`, 2026-11-19) كان `.gitignore` وREADME سطر واحد بس. مفيش تطبيق يتشغل.

**السبب:** المستودع اتفتح قبل ما التصميم يتحدد. بعد كده `c39f4fb` ("Arc.") ضاف scaffold كبير: `backend/main.py`، `database.py`، `models/`، `routes/`، `controllers/`، `agents/travel_agent.py`، `rag/knowledge.py`، و`frontend/initial.py`. الكود ده كان هيكل تجريبي مش implementation حقيقي. بعدها `63eebc5` ("feat: fastapi intial") شال 171 سطر من الوحدات الوهمية وساب skeleton بسيط.

**الملفات اللي اتغيرت:** `.gitignore`، `README.md`، `backend/main.py`، `backend/database.py`، `backend/config/settings.py`، `backend/requirements.txt`، `backend/.env.example`، وملفات `__init__.py`.

**التحقق:** `git show --stat` بيوضح إن `03ee79e` كان 224 insertion معظمها ignore، و`c39f4fb` كان 17 ملف، و`63eebc5` شال 171 سطر. الـ skeleton الحالي لسه بيبدأ من `main.py` و`settings.py`، و`python -m compileall -q .` بينجح.

### Phase 2 — قاعدة البيانات والـ embeddings والـ API keys

**المشكلة:** الـ API كان بيتشغل من غير ما يتأكد إن قاعدة البيانات شغالة، ومفيش embeddings محلية، ومفتاح Groq واحد معناه إن أول quota يوقف كل حاجة.

**السبب:** الـ skeleton الأول كان ناقصه infrastructure: مفيش `SELECT 1` في readiness، مفيش local embedding model، ومفيش rotation أو cooldown للمفاتيح.

**الملفات اللي اتغيرت:** `backend/database.py`، `backend/rag/embeddings.py`، `backend/services/api_keys_rotator.py`، `backend/main.py`، `backend/.env.example`، و`backend/requirements.txt`.

**التحقق:** `services/test_api_keys_rotator.py` فيه 4 tests. `rag/embeddings.py` بيستخدم `intfloat/multilingual-e5-large` على الجهاز، و`/readyz` بيعمل `SELECT 1` على قاعدة البيانات. الـ `pool_pre_ping` و`pool_recycle` اتضافوا بعد كده في Phase 8.

### Phase 3 — RAG retrieval وingestion

**المشكلة:** المعرفة السياحية كانت ملفات PDF وJSON، لكن التطبيق ما كانش قادر يستخرجها أو يقسّمها أو يرجع منها إجابة.

**السبب:** مفيش loader/chunker/indexer، ومفيش hybrid retrieval، ومفيش endpoint للـ upload. الـ commit `bf09333` ضاف `loader.py` و`extractor.py` و`chunker.py` و`indexer.py`، و`ff0da1c` ضاف retrieval dense/sparse/hybrid، و`1bd9b8e` ضاف upload من `main.py`.

**الملفات اللي اتغيرت:** `backend/rag/retrieval/{dense,sparse,hybrid}.py`، `backend/rag/ingestion/{loader,extractor,chunker,indexer}.py`، `backend/rag/vector_store.py`، `backend/rag/query_processing.py` (481 سطر في commit `ff0da1c`)، و`backend/main.py`.

**التحقق:** الـ corpus الحالي 263 document في collection `rehlai_knowledge`. فيه 11 test لـ place sync، 5 لـ corpus restoration، 4 لـ hybrid weights، 4 لـ normalize، و1 لـ sparse index. الـ importer dry-run رجع 28 place normalized و0 rejected. على الجهاز ده الـ dense متعطل بسبب `torchvision`، والـ live retrieval شغال sparse/BM25.

### Phase 4 — LangGraph وmulti-agent planner

**المشكلة:** RAG لوحده مش planner. محتاج تجميع متطلبات، اختيار أماكن، ميزانية، جدولة، validation، وإمكانية تعديل خطة موجودة. لو كل ده في prompt واحد، أي خطأ في مرحلة بيفسد الباقي.

**السبب:** مفيش state machine واضحة ولا checkpoint بين الأدوار. الـ commit `1549270` نقل الـ agents من `backend/agents/` لـ `backend/agent/`، وبعدها اتضافوا `places` و`budget` و`scheduler` و`validation` و`revision` و`orchestrator`.

**الملفات اللي اتغيرت:** `backend/agent/graph/{main_graph,state}.py`، `backend/agent/checkpointer.py`، `backend/agent/agents/{orchestrator,collector,places,budget,scheduler,validation,revision,rag}/`، و`backend/agent/tools/`، و`backend/agent/llm.py`.

**التحقق:** الـ graph tests مغطية 26 حالة Arabic language، 19 combined turns، 16 plan revision، 14 validation، 20 scheduler، و13 orchestrator routing. الـ backend suite كله وصل 489 passed / 3 skipped. الـ live T1–T7 replay السابق كان 7/7.

### Phase 5 — Auth وملكية الشات وmigration 001

**المشكلة:** الشات كان keyed by `thread_id` بس. أي حد يعرف/يجيب thread id كان ممكن يقرأ محادثة غيره، ومفيش owner ولا JWT.

**السبب:** الـ chat API اتبني في البداية كـ prototype، والـ auth اتأخر لحد `6f71651` ("claude apis").

**الملفات اللي اتغيرت:** `backend/services/auth.py` (191 سطر)، `backend/routes/chats.py` (+100 سطر)، `backend/models/chat.py`، `backend/migrations/001_chat_thread_owner.sql`، `backend/test_chats_api.py`، و`backend/requirements.txt` (PyJWT).

**التحقق:** `backend/test_security_access.py` فيه 10 tests للـ 401/403/404، و`backend/test_chats_api.py` فيه 23 tests. كل قراءة/كتابة شات بتتحقق من `owner_id` الأول، والـ migration 001 additive وidempotent. الـ legacy threads اللي `owner_id = NULL` بتفضل موجودة بس مش بتظهر لأي user.

### Phase 6 — React UI وadmin

**المشكلة:** المشروع كان API بس. مفيش واجهة للمستخدم ولا لوحة admin، والـ upload route القديم اتشال.

**السبب:** المشروع اتبني backend-first، والواجهة اتأخرت لحد `bd90001` ("feat: interface").

**الملفات اللي اتغيرت:** `frontend/src/{App,UserWorkspace,AdminWorkspace,IngestionPanel,Markdown,api}.jsx|js`، `frontend/vite.config.js`، `frontend/package.json`، `frontend/package-lock.json`، `backend/routes/auth.py`، `backend/routes/places.py`، وtests.

**التحقق:** 3 ملفات frontend tests / 6 tests passed، وbuild بـ 35 module. `backend/test_admin_places_api.py` فيه 15 test. الـ UI بقى فيه login، chats، plan cards، budget، citations، Arabic/RTL، وadmin places/ingestion.

### Phase 7 — دمج develop في main

**المشكلة:** كل الشغل كان على develop، وmain متأخر. الدمج المتأخر بيخلي integration risk أكبر.

**السبب:** long-lived branch وPR #6.

**الملفات اللي اتغيرت:** merge commit `b31db12`، 67 ملف، +11,691 / −112 سطر. أهمها `agent/`، `routes/`، `frontend/`، `README.md`، وtests.

**التحقق:** الـ merge commit نفسه، وبعده الـ suite اشتغل 489/3. لكن الـ merge مش معناه إن كل حاجة اتجربت live؛ الـ QA الحقيقي كشف مشاكل بعده.

### Phase 8 — إصلاحات QA والأمان والـ CI (غير متسجلة)

**المشكلة:** جولة QA حقيقية لقت:

- P0: كل الـ 28 core place في قاعدة البيانات `is_active = false`، فالـ planner مش لاقي أماكن وبيقول للمستخدم إن الـ interest هو المشكلة.
- P0: بعد فترة idle، اتصال Supabase pooler بيموت، وأول chat بيرجع 502 لحد ما تعمل restart.
- P1: parser مش فاهم بعض الإجابات الطبيعية المركبة، وraw Markdown بيظهر في الشات، وفيه hallucination في "Turin Collection"، والـ citations plain text ومش persisted.
- P2: Arabic UI مش بيضبط `lang`/`dir`، وعناوين الشات بتاخد آخر رسالة، و"ASSISTANT READY" بتظهر وقت الفشل.
- تشغيلي: مفتاح Groq واحد والـ quota بيوقف كل حاجة.

**السبب:**

- البيانات: import قديم ساب `is_active=false`، والـ interests اتشالت من `category.subcategories`.
- الاتصال: `PostgresSaver.from_conn_string` كان بيفتح اتصال واحد طويل، والـ pooler بيقفله بعد idle.
- الكود: مسؤوليات مختلطة بين prompt/validation/UI، ومفيش payload persistence، ومفيش key rotation كافي.
- الـ UI: Markdown كان بيتعرض كنص، والـ RTL ما كانش بيغير document language.

**الملفات اللي اتغيرت (working tree):** `backend/database.py` (pre-ping/recycle/pool)، `backend/agent/checkpointer.py` (ConnectionPool + check)، `backend/agent/llm.py` (429 cooldown/retry/fallback)، `backend/routes/chats.py` (retry/idempotency/payloads/warnings)، `backend/agent/agents/*` (Arabic/grounding/revision)، `frontend/src/*` (Markdown/RTL/titles/status)، `backend/migrations/004_chat_message_payloads.sql` و`005_place_importance.sql`، وtests وdocs. `git diff --stat` بيقول 53 ملف و+12,856 / −1,249 سطر.

**التحقق:**

- QA Appendix B: بعد تفعيل الـ 28 core rows، الحالة بقت 28/28 active، و2-day Cairo plan اتعمل بنجاح.
- backend: 489 passed، 3 skipped، 67 subtests.
- frontend: 6 passed / 3 files، build 35 module.
- offline fuzz: 504 conversations، 0 code bugs، 576 data gaps.
- live T1–T7 replay السابق: 7/7.
- live I11–I19 rerun: blocked لأن الـ backend كان down وقت الجولة، ومش هنعيد تشغيله في الملف ده.

> ملاحظة مهمة: Phase 8 كله لسه غير متسجل. HEAD فضل `b31db12`، والـ CI workflow نفسه (`.github/`) و`RUN.md` و`backend/pytest.ini` لسه untracked. يعني GitHub Actions مش هيشتغل قبل ما يتعمل commit ليهم.

---

## الجزء 2 — المشروع في 13 موضوع

### 1. المشروع بيعمل إيه؟

Rehla Guide تطبيق chat ثنائي اللغة (عربي/إنجليزي) لتخطيط رحلات مصر. المستخدم بيعمل sign in، بيقول إنه عايز رحلة لمدة معينة وميزانية واهتمامات، والتطبيق بيرجع:

- خطة يوم بيوم (places، أوقات، أنشطة، warnings).
- Budget summary بالعملة الأصلية + EGP.
- إجابات معرفية من corpus سياحي مع citations.
- إمكانية تعديل الخطة في نفس الشات ("خليها 3 أيام"، "شيل المتحف").
- Admin panel لإدارة الأماكن، المستندات، وingestion batches.

المشروع مش booking engine: مفيش payments، ولا حجز فنادق/طيران/قطارات. المسافات بين المدن road estimates، ومفيش live availability.

### 2. Architecture وrequest flow

الـ architecture ثلاث طبقات:

```text
React 19 / Vite 6
        |
        |  HTTPS + Bearer JWT
        v
FastAPI (routes, auth, rate limit, CORS)
        |
        +--> PostgreSQL / Supabase (places, chats, ingestion, checkpoints)
        +--> LangGraph (orchestrator + planner nodes)
        +--> ChromaDB + BM25 (RAG corpus)
        +--> Groq via OpenAI SDK (LLM)
        +--> Supabase Auth / Storage
```

**رحلة رسالة chat من أولها لآخرها:**

1. `App.jsx` بيقرأ session من `localStorage`، وبيتأكد منها بـ `/auth/me`.
2. `UserWorkspace.jsx` بيبعت `POST /chats` مع `Authorization: Bearer ...`.
3. FastAPI بيشغل dependency `rate_limited_chat_user`: JWT verification + rate limit.
4. `routes/chats.py` بيتأكد إن الـ thread ملك المستخدم؛ لو مش ملكه أو مش موجود → 404.
5. بيحفظ رسالة المستخدم في `chat_messages`.
6. بيستدعي `app.state.chat_graph` بـ `thread_id` كـ checkpoint key.
7. الـ graph بيختار المسار: RAG أو planning أو end، وبينفذ الـ nodes.
8. الـ compose node بيجمع الرد، والـ route بيحفظ `trip_plan` و`budget_summary` و`warnings` و`citations` و`response_language` في `chat_messages`.
9. الـ frontend بيرندر الرد والكروت. أي reload بيقرأ من `/chats/{id}/messages`، مش بيعيد توليد الخطة.

**الصحة:** `/healthz` بيقول إن العملية شغالة، و`/readyz` بيعمل `SELECT 1` على قاعدة البيانات. `readyz` لو رجع 503 معناه الـ API شغال بس الـ DB مش متاحة.

### 3. Stack وليه اتختار

| Technology | دوره | ليه موجود |
|---|---|---|
| FastAPI | HTTP API | typed models، dependency injection، async، OpenAPI، TestClient |
| SQLAlchemy + PostgreSQL/Supabase | structured data | places/chats/ingestion محتاجة relational data وJSONB للمرن |
| LangGraph | agent orchestration | state machine صريحة، conditional edges، checkpoints، retries، revision |
| Groq + OpenAI SDK | LLM | سريع ورخيص نسبيًا، structured output، والـ SDK standardized |
| ChromaDB | vector store | محلي، persistent، سهل rebuild، مفيش server إضافي |
| sentence-transformers (`multilingual-e5-large`) | embeddings | عربي + إنجليزي، محلي بدون cloud embedding API |
| rank-bm25 | sparse retrieval | keyword matching دقيق للأسماء والأسعار |
| Reciprocal Rank Fusion | دمج dense + sparse | بيجمع ranks مش scores غير متكافئة |
| React 19 + Vite 6 | frontend | SPA بسيطة، dev proxy، build سريع |
| Supabase Auth | identity | JWT/JWKS، roles، إدارة users |
| Redis (optional) | rate limit مشترك | multi-worker deployment |
| pytest / vitest / GitHub Actions | testing/CI | deterministic tests وCI |

**ليه مش حاجات تانية؟** مفيش LangChain agent framework كامل؛ المشروع بيستخدم LangGraph بس. مفيش Alembic/migration tool؛ الـ migrations SQL يدوية. مفيش vector DB server؛ Chroma محلي. مفيش payment/booking integration لأن النطاق مش كده.

### 4. Backend folders

```text
backend/
  main.py                  # FastAPI app, lifespan, CORS, routers, debug endpoints
  config/settings.py       # app name, CORS parsing, env checks
  database.py              # engine, SessionLocal, get_db, pool settings
  routes/
    auth.py                # signup/login/me/admin user creation
    chats.py               # send/list/messages, ownership, idempotency
    health.py              # /healthz, /readyz
    places.py              # /admin/places CRUD, documents, verify
    ingestion.py           # /admin/ingestion preview/batches/approve/reject/retry
  services/
    auth.py                # Supabase JWT verification and role checks
    rate_limit.py          # memory/Redis fixed-window limiters
    api_keys_rotator.py    # Groq key rotation
  models/
    chat.py                # ChatThread, ChatMessage
    place.py               # Place
    ingestion.py           # IngestionBatch, IngestionItem
  agent/
    graph/main_graph.py    # nodes, edges, routing, compose
    graph/state.py         # RehlaState
    checkpointer.py        # PostgresSaver + ConnectionPool
    llm.py                 # chat calls, 429 cooldown, JSON fallback
    i18n.py                # Arabic/English messages and localization
    agents/                # orchestrator, collector, places, budget,
                           # scheduler, validation, revision, rag
    tools/                 # places, budget, maps, rag, city registry, ...
  rag/
    embeddings.py          # E5 local embeddings
    vector_store.py        # Chroma wrapper
    query_expansion.py     # Arabic city/topic expansion
    relevance.py           # city/topic-aware filtering
    retrieval/             # dense, sparse, hybrid (RRF)
    ingestion/             # loader, extractor, chunker, indexer
  importers/
    run.py                 # guarded CLI (dry-run default)
    formats.py             # JSON/CSV/XLSX parsing
    normalize.py           # schema normalization, no invented values
    service.py             # preview/approve/sync history
    sync.py                # isolated Chroma sync
    staging.py             # staging target guard
  migrations/              # 000–005 + staging_base_schema.sql
  scripts/                 # seeds, place-to-RAG sync
  data/                    # city profiles, extra places, importance
  tests/                   # root-level and per-module tests
```

الملفات اللي على root زي `test_chats_api.py` و`test_security_access.py` بتشتغل بنفس `pytest.ini`، والـ tests اللي جوه الـ modules زي `agent/agents/scheduler/test_*.py` بتغطي السلوك المحلي.

### 5. Frontend

- `App.jsx`: session gate. بيقرأ `rehla-guide-session` من `localStorage`، بيعمل login/signup، وبيتحقق من `/auth/me`. `isSessionRejection` بيرجع true فقط لـ 401/403؛ network error مش بيسجل خروج عشان restart الـ backend ما يضيعش الشات.
- `UserWorkspace.jsx`: chat list، pagination، فتح محادثة، تحميل 500 رسالة، إرسال، suggestions، plan card، budget card، citations، Arabic/English toggle، RTL.
- `AdminWorkspace.jsx`: list/create/edit/delete places، price rows، opening hours، documents، verify، إنشاء admin.
- `IngestionPanel.jsx`: preview upload، batch list/detail، approve/reject/retry-sync.
- `Markdown.jsx`: renderer آمن على React elements، مش `dangerouslySetInnerHTML`، عشان ما يبقاش XSS.
- `api.js`: fetch wrapper، Bearer token، JSON/FormData، استخراج `detail` من الأخطاء، ورسالة network واضحة.
- `vite.config.js`: dev proxy لـ `/auth` و`/chats` و`/admin` إلى `http://127.0.0.1:8000`، مع bypass لصفحات HTML عشان `/chats` كصفحة SPA ما تروحش للـ API.
- `App.css` و`theme.css`: التصميم، responsive، Arabic typography/RTL.

مفيش React Router؛ الـ views state-based. الـ session وUI language في `localStorage`. الـ frontend مش بيعرف Supabase keys؛ بيكلم الـ backend بس.

### 6. Database schema وmigrations 000–005

**الجداول الأساسية:**

| Table | أهم الأعمدة | الغرض |
|---|---|---|
| `chat_threads` | `thread_id` PK، `owner_id`، `created_at`، `updated_at` | محادثة واحدة لكل user |
| `chat_messages` | `id`، `thread_id` FK، `role`، `content`، `trip_plan`، `budget_summary`، `warnings`، `citations`، `response_language` | رسائل الشات + الـ structured payload |
| `places` | `id`، `external_id` unique، `name`/`name_ar`، `city`، `category` JSONB، `ticket_price`/`opening_hours` JSONB، `average_visit`، `importance`، `must_see`، `metadata`، `is_active` | مصدر الحقيقة للأماكن |
| `ingestion_batches` | source name/format/sha256، `batch_key` unique، statuses، counts/report، sync error/retry | تاريخ كل upload |
| `ingestion_items` | batch FK، `external_id`، action/status، normalized/changes/conflicts/decision | قرار كل record |

**Checkpoint tables:** `PostgresSaver.setup()` بينشئ جداول LangGraph checkpoint في نفس PostgreSQL. دي مش جزء من ملفات الـ migrations، وبتتعمل عند startup.

**الـ migrations:**

| File | بيعمل إيه |
|---|---|
| `staging_base_schema.sql` | قاعدة جديدة فاضية فقط: `places` بشكل pre-002 + `chat_threads` + `chat_messages` + indexes |
| `000_preflight_checks.sql` | read-only checks: target identity، الجداول، الأعمدة، row count، constraints، indexes، duplicate `external_id`، إحداثيات غير صحيحة، نوع `category` |
| `001_chat_thread_owner.sql` | يضيف `owner_id` وindex `(owner_id, updated_at)`؛ legacy rows تفضل `NULL` ومش بتظهر لأي user |
| `002_places_normalization.sql` | يضيف `external_id`، `name_ar`، `description_ar`، `metadata`، `price_status`، `hours_status`؛ يملأ legacy IDs، unique index، indexes للـ active/city والاسم، يnormalize category، constraints `NOT VALID`؛ **مش بيفعّل أو يمسح أي row** |
| `003_continuous_ingestion.sql` | `ingestion_batches` و`ingestion_items` + indexes؛ `places` مش بتتلمس |
| `004_chat_message_payloads.sql` | يضيف `trip_plan`، `budget_summary`، `warnings`، `citations`، `response_language` |
| `005_place_importance.sql` | يضيف `importance` 1–5 و`must_see` + check constraint |

**طريقة التطبيق:** مفيش migration tool. الملفات additive وidempotent، وبتتطبق يدويًا بـ `psql` بالترتيب. `staging_base_schema.sql` ممنوع على production. `000` read-only. بعد الـ migrations بتشغل seeds.

**Seeds:** `scripts/seed_extra_places.py` بيضيف 9 أماكن رقيقة، و`scripts/seed_place_importance.py` بيملأ importance/must-see. الـ 28 place الأساسية مش جوه الريبو؛ بتيجي من `rehlaai_rag_data_enhanced.json` عبر importer. عشان كده قاعدة جديدة = 9 places فقط، مش 37.

### 7. Chat generation: من الرسالة للخطة

**Orchestrator** هو router مش planner. بياخد آخر رسالة + السياق ويرجع JSON فيه:

- `intent`: `plan` أو `rag` أو `end`.
- `trip_updates`: الحقول الجديدة (destination، dates، travelers، budget، interests، ...).
- `itinerary_edits`: إضافة/شيل places من خطة موجودة.
- `knowledge_question`: سؤال معرفي منفصل.
- `clarification_question` / `clarification_answer`: سؤال توضيحي أو إجابة على سؤال سابق.

بعد كده الـ graph بيختار:

| Node | وظيفته |
|---|---|
| `rag` | إجابة معرفية من الـ corpus + citations |
| `revision` | يحسب earliest stage متأثر بالتعديل، يعمل snapshot، ويرجع rollback لو فشل |
| `collector` | يدمج المتطلبات، يسأل الناقص، يحل المدينة/التاريخ/المدة |
| `places` | يختار أماكن active حسب المدينة والاهتمامات وmust-see |
| `budget` | يحسب التذاكر، يحول العملة، يجمع totals، ويتعامل مع الأسعار الناقصة |
| `scheduler` | يوزع الأيام، يحترم opening hours وaverage visit، يحسب المسافات، ويضيف lunch/activities |
| `validation` | يتحقق من invariants (days، place IDs، totals، time windows، language) ويعمل retry لـ budget/scheduler |
| `compose` | يجمع الرد النهائي deterministically من غير LLM |

**RAG بالتفصيل:**

1. `rag_tool` بياخد query، بيعمل `expand_query` لو عربي (يضيف اسم المدينة الإنجليزي + topic terms).
2. `DenseRetriever` بيعمل embed بـ E5 ويبحث في Chroma؛ `SparseIndex` بيبني BM25 على نفس الـ corpus.
3. `HybridRetriever` بيدمج النتيجتين بـ RRF:

```text
score(d) = sum over retrievers of weight / (k + rank(d))
```

السبب: BM25 وcosine similarity scales مختلفة، فبنجمع ranks مش raw scores.

4. `select_documents` بيفلتر/يعيد ترتيب حسب المدينة والـ section (overview/practical/facts/accessibility) عشان chunks عامة ما تسبقش المدينة المطلوبة.
5. الـ RAG agent بيجاوب من الـ evidence بس، وبيرجع citations فيها `doc_id` وscore وsource. لو السؤال عن visa/weather/safety ومفيش evidence، بيقول إن الموضوع مش مغطى بدل ما يخترع.
6. لو الـ LLM فشل (429/timeout/garbage)، بيرجع extractive answer من الـ passages مع citations. فيه grounding guard بيشوف أسماء/أرقام مش موجودة في الـ evidence، يحاول rewrite مرة، وبعدها يشيل الجمل غير المدعومة.

**Planning بالتفصيل:**

- `collector` بيحول الكلام الطبيعي لحقول، ويسأل سؤال واحد/مجموعة قصيرة عند النقص.
- `places` بيستخدم `search_places`/`get_places` على DB، مش hard-coded city rules.
- `budget` بيستخدم `ticket_price`، ويحول بـ currency tools، ولو السعر مش معروف بيحط "غير متاح" ويستبعده من الـ confirmed total؛ مفيش اختراع أرقام.
- `scheduler` بيحط visits في اليوم، يحترم `opening_hours` المعروفة، ويعتبر unknown hours مفتوحة (مش closed)، ويضيف lunch وactivities في clock windows.
- `validation` بيشوف هل الخطة كاملة ومتسقة؛ لو فيه مشكلة ممكن يرجع لـ budget أو scheduler مرة.
- `revision` بيشتغل على خطة valid موجودة؛ لو التعديل فشل، بيرجع snapshot القديم بدل خطة نصف متعدلة.

**الحفظ والـ retry:**

- كل thread ليها `thread_id`، والـ checkpointer بيحفظ state في PostgreSQL.
- `POST /chats` فيه idempotency: رسالة مكررة خلال 15 دقيقة ممكن ترجع نفس الرد المحفوظ بدل ما تعمل thread جديد.
- لو الـ graph فشل، الـ API بيرجع 502 مع header `X-Chat-Id` عشان العميل يعيد المحاولة على نفس الـ thread.
- الـ assistant payload بيتحفظ في `chat_messages` (migration 004)، وعند reload الواجهة بتعرض نفس الخطة/الميزانية/citations.

**اللغة:** `i18n.py` فيه messages عربي/إنجليزي، والـ orchestrator بيحدد `response_language` لكل turn. الواجهة بتضبط RTL و`lang="ar"` لما اللغة عربي.

### 8. Auth وsecurity

**تسجيل الدخول:**

1. `/auth/signup` و`/auth/login` بيكلموا Supabase Auth ويرجعوا access/refresh tokens.
2. `/auth/me` بيتحقق من الـ token ويرجع user id + role.
3. كل request محمي بيبعت `Authorization: Bearer <access_token>`.

**JWT verification (`services/auth.py`):**

- Asymmetric RS256/ES256 عبر JWKS: `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`.
- HS256 ممكن فقط لو `SUPABASE_JWT_SECRET` متظبط (legacy project)؛ غير كده مرفوض.
- بيتحقق من `iss` = `<SUPABASE_URL>/auth/v1`، `aud` = `authenticated`، `exp`، `iat`، `sub`، و`role` claim لازم يكون `authenticated`.
- **الـ application role من `app_metadata.role` فقط**؛ `user_metadata` (اللي المستخدم يقدر يعدله) و`role` بتاع Supabase (`authenticated`) مش بيستخدموا كـ app role.
- `require_chat_user` بيطلب role = `user`، و`require_admin` بيطلب `admin`. غير كده 403.

**ملكية الشات:**

- `chat_threads.owner_id` = `auth.users.id`.
- `_get_owned_thread` بترجع 404 لو الـ thread مش موجود أو owner مختلف. 404 مش 403 عشان ما نكشفش وجود thread لحد.
- الفحص بيحصل قبل تشغيل الـ graph وكمان على كل قراءة history.

**Rate limiting:**

- Default: in-memory fixed window، 60 chat/minute لكل user، 20 auth/minute لكل IP.
- Redis optional (`RATE_LIMIT_BACKEND=redis` + `REDIS_URL`) للـ multi-worker.
- `RATE_LIMIT_FAIL_OPEN=false` افتراضيًا: لو Redis واقع، بيرجع 503 مش بيسمح بكل الطلبات.
- IP من socket peer فقط؛ proxy headers مش موثوقة افتراضيًا.

**CORS:** `CORS_ORIGINS` لازم قائمة origins صريحة. `*` مرفوض عند startup لأن credentialed CORS شغال.

**Debug endpoints:** `/test_api_keys` و`/test_retrieval` مش بيتسجلوا إلا لو `ENABLE_DEBUG_ENDPOINTS=true` **و** المستخدم admin. `/test_api_keys` بيرجع أسماء المفاتيح فقط، مش القيم.

**Uploads:** admin only. PDF: 25 MB، `.pdf`، magic bytes `%PDF`. Ingestion: JSON/CSV/XLSX/XLSM، 25 MB. Filenames بتتنضف بـ `Path(...).name`. SQL parameterized، والأخطاء العامة مش بتكشف stack traces.

**Secrets:** `.env` ignored، و`.env.example` placeholders. الـ secret scan على 86 ملف متتبع و102 commit لقى 0 real secret؛ فيه 4 intentional test fixtures في `backend/test_chats_api.py` (commit `6f71651`، سطور 748/804). القيم نفسها مش مكتوبة هنا.

**نقاط أمان لسه مفتوحة:**

- Supabase RLS مش enabled/verified على المشروع الحقيقي. الـ backend بيتصل كـ table owner وبالتالي بيتخطى RLS؛ لو الـ anon key اتستخدم على Data API، السياسات لازم تتظبط وتتختبر.
- Session في `localStorage`، وده عرضة لـ XSS رغم إن الـ Markdown renderer آمن.
- Rate limit الافتراضي memory، فمش دقيق مع multi-worker بدون Redis.
- مفيش aggregate cap لعدد PDFs في request واحد (كل ملف 25 MB بس مجموعهم مش متحدد).
- Login response مفيهوش `Cache-Control: no-store` (تخفيف بسيط).
- `/test_api_keys` بيرجع أسماء المفاتيح للـ admin؛ مش قيم، لكن أسماء ممكن تتخفي في الإنتاج.

### 9. Admin

**Endpoints (كلها admin فقط):**

| Endpoint | وظيفته |
|---|---|
| `POST /admin/places` | إنشاء place |
| `GET /admin/places` | list |
| `GET /admin/places/{id}` | تفاصيل |
| `PATCH /admin/places/{id}` | تعديل (including `is_active`) |
| `POST /admin/places/{id}/verify` | تسجيل verified fields |
| `POST /admin/places/{id}/documents` | رفع PDFs |
| `DELETE /admin/places/{id}/documents/{filename}` | حذف مستند |
| `DELETE /admin/places/{id}` | حذف place + مستنداته |
| `POST /auth/admin/users` | إنشاء admin user |
| `POST /admin/ingestion/preview` | preview dataset |
| `GET /admin/ingestion/batches` | قائمة batches |
| `GET /admin/ingestion/batches/{id}` | تفاصيل |
| `POST /admin/ingestion/batches/{id}/approve` | apply |
| `POST /admin/ingestion/batches/{id}/reject` | reject |
| `POST /admin/ingestion/batches/{id}/retry-sync` | retry Chroma sync |

**سلوك ingestion المهم:**

- Preview بيسجل `ingestion_batches` و`ingestion_items` ويعمل review plan فقط؛ **مش بيكتب places**.
- الموافقة (approve) هي المسار الوحيد اللي بيكتب places. الـ places الجديدة بتتكريت بـ `is_active=False` لحد ما admin يفعلها صراحة.
- التحديثات بتحترم `manual_verified`/manual overrides، والـ batch idempotent بـ SHA-256: نفس الملف مرتين بيرجع نفس الـ batch.
- الـ Chroma sync بتروح لـ isolated dev collection فقط، ومش بتلمس production collection. لو فشل، `retry-sync` بيعيد المحاولة.
- بعد تعديل price/hours في admin، لازم `python -m scripts.sync_places_to_rag --apply` عشان RAG practical chunks تتحدث، وبعدها restart للـ API.

**Importer CLI (منفصل عن API):** dry-run هو الافتراضي وبيكتب 0. `--apply` محتاج `--staging`، `REHLA_STAGING_DATABASE_URL`، `REHLA_STAGING_CONFIRMED=1`، batch id غير default، ويرفض لو staging identity = `DATABASE_URL`.

### 10. Data

**الأرقام الحالية:**

| Item | Value |
|---|---:|
| Cities | 9 |
| Places | 37 |
| Activities | 13 |
| RAG documents | 263 |
| Verified places | 0 |
| Places with price | 16 |
| Places with hours | 18 |
| Places with duration | 28 |
| Places with coordinates | 37 |
| Places with importance | 32 |
| Must-see | 11 |

**الـ 9 مدن:** Cairo (8)، Luxor (5)، Aswan (4)، Giza (4)، Siwa Oasis (4)، Alexandria (3)، Hurghada (3)، Saint Catherine (3)، Sharm El-Sheikh (3).

**مصدر الـ 37:**

- 28 place أساسية من `rehlaai_rag_data_enhanced.json` عبر importer.
- 9 place رقيقة من `backend/data/extra_places.json` عبر seed script.
- عشان كده fresh DB فيه 9 places فقط؛ الـ 28 مش reproducible من الريبو لوحده.

**جودة البيانات:**

- كل الصفوف `verified: false`؛ مفيش human fact-check.
- 12 place من الـ 28 بدون ticket price، و10 بدون opening hours (في dataset الأساسي). الـ seed rows كمان فيها gaps.
- Hurghada / Saint Catherine / Sharm / Siwa عندهم صفر أو سعر واحد وduration واحدة؛ multi-day plans هناك بتطلع days رقيقة أو warnings.
- أي سعر/ساعة غير معروفة بتتعرض "غير متاح" وبتتستبعد من الـ confirmed total؛ مفيش تخمين.

**Data files:** `city_profiles.json` (aliases/regions)، `extra_places.json`، `place_importance.json`، `place_areas.json`، و`planner_config.json` (لو موجود). الـ city registry بيقرأ من DB + profiles، مش per-city if rules.

### 11. Testing

**Backend:** 489 passed، 3 skipped، 67 subtests، 4 warnings. الـ 3 skips هما embedding tests gated behind `REHLA_RUN_EMBEDDING_TESTS=1`.

**تغطية الاختبارات:**

- API/auth/security: 401/403/404، ownership، debug names-only، wildcard CORS، rate limit 429.
- Chats: send/list/messages، retry/idempotency، payload persistence، warnings، ownership.
- Admin places: CRUD، documents، verify، validation.
- Agents: orchestrator routing، collector/extraction، places matching، budget decisions، scheduler constraints، validation resilience، revision rollback، RAG citations.
- Arabic/i18n: 26 Arabic language tests، 19 combined turns، 11 pending clarification، 16 plan revision.
- RAG: hybrid weights، normalize، sparse index، query expansion، relevance، corpus restoration، place sync.
- Importers: normalization، staging config، sync safety، continuous ingestion.
- Services: API key rotator.

**Frontend:** 3 ملفات / 6 tests:

- `IngestionPanel.test.jsx`: preview success reset.
- `ItineraryView.test.jsx`: knowledge answer sources، no structured content.
- `session.test.js`: 401/403 only ends session، API error status، network failure not auth failure.

**Fuzzers:**

- `tests/fuzz_conversations.py`: offline، deterministic، forced fallback، 504 conversations / 0 code bugs / 576 data gaps في آخر Part A run.
- `tests/live_probe_fuzz.py`: live على 127.0.0.1:8000؛ آخر run مكتمل 50 conversations / 0 code bugs / 88 data gaps.
- `tests/live_probe_trip_flow.py`: T1–T7 replay + country/one-message/mid-plan questions.
- quick smoke في الملف ده: 24 conversations / 0 code bugs / 37 data gaps (I5=32، I15=5).

**الـ fuzzers بتختبر:** structure، language، grounding، money arithmetic، state retention. **مش بتختبر:** tone، أسلوب الكلام، أو جودة الإجابة كتجربة إنسانية.

**حدود الاختبار:** أغلب الاختبارات deterministic وبتحاكي الـ LLM أو تستخدم fallback؛ مش proof إن الـ live model هيجاوب كويس. الاختبارات مش بتستخدم مفاتيح حقيقية ولا شبكة، والـ DB في الاختبارات SQLite.

### 12. CI

**الملف:** `.github/workflows/ci.yml` — jobs: backend وfrontend.

**Backend job:**

- Ubuntu، Python 3.11، timeout 30m.
- Env: `DATABASE_URL=sqlite://`، `PYTHONPATH=<workspace>/backend`، `PYTHONIOENCODING=utf-8`.
- Install: `requirements-dev.txt` + `requirements-ingestion.txt` + `requirements-rate-limit.txt`.
- `python -m compileall -q .`
- `python -m pytest -c pytest.ini .`

**Frontend job:**

- Ubuntu، Node 22 (مش 20؛ vitest 5 محتاج 22.12+)، timeout 15m.
- `npm ci`
- `npm test -- --run`
- `npm run build`

**إصلاحات CI المهمة:**

- C1: الـ workflow القديم كان بيثبت `requirements.txt` بس، وpytest/httpx مش موجودين. اتصلح لـ `requirements-dev.txt`.
- C2: Node 20 كان هيفشل مع vitest 5. اتصلح لـ Node 22.

**حالة الـ CI الحقيقية:** الأوامر نفسها اتجربت محليًا: compileall OK، 489/3، 6/6، 35-module build. لكن `.github/` و`backend/pytest.ini` و`RUN.md` لسه **untracked** في working tree؛ لازم يتعمل commit ليهم قبل ما GitHub Actions تشتغل. كمان `langgraph>=0.2` مش pinned (C3)، والـ install تقيل بسبب torch/chromadb (C4).

### 13. Limitations والخطوات الجاية

**حدود حقيقية دلوقتي:**

1. **البيانات مش كافية ومش verified:** 37 place / 9 cities / 0 verified، وفيه مدن رقيقة. ده سبب معظم fuzz data gaps، مش bug في الكود.
2. **Fresh DB ≠ الـ 37 place:** الريبو بيزرع 9 فقط؛ الـ 28 الأساسية محتاجة external dataset import.
3. **Dense RAG متعطل على الجهاز ده:** `torchvision` circular import. الـ sparse/BM25 شغال، والـ dense كود موجود لكن مش live هنا. الـ 3 embedding tests skipped.
4. **Live rerun ناقص:** live I11–I19 مش متأكد بعد آخر إصلاحات؛ الـ backend كان down. الـ evidence الحالية offline + live runs قديمة.
5. **RLS مش مفعّل/متظبط:** لازم policies وتجربة على Supabase المشروع نفسه. لو الـ anon key متاح، ده خطر قبل public deployment.
6. **Rate limit الافتراضي memory:** مع أكثر من worker، كل worker بيسمح بالحد كامل. الحل Redis.
7. **Groq free tier:** 429/TPD/TMP بيخلّي الـ deterministic fallback هو الأساس في أوقات كتير. الـ fallback grounded لكن مش مصقول زي LLM.
8. **مفيش booking/payments/hotels/flights:** النطاق تخطيط مش حجز. المسافات road estimates، مش flights/trains.
9. **مفيش migration tool:** كل migration يدوي، ومفيش automatic rollback. الـ additive/idempotent بيقلل الخطر، مش بيلغيه.
10. **CI وdocs غير متسجلة:** `.github/`، `pytest.ini`، `RUN.md`، و`docs/PROJECT_EXPLAINED.md` في working tree. لازم commit قبل push.
11. **الاختبارات مش حكم على الجودة:** fuzzers بتفحص structure/grounding/money، مش tone. محتاج human review.
12. **Grounding guard heuristic:** بيمسك أسماء/أرقام مش موجودة في الـ evidence، لكن مش ضمان كامل ضد كل hallucination.

**الخطوات الجاية المقترحة بالترتيب:**

1. Commit للـ CI/config/docs و`pytest.ini`/`RUN.md`، وتشغيل GitHub Actions فعليًا.
2. تفعيل RLS وكتابة policies واختبارها بالـ anon key.
3. تشغيل live I11–I19 + T1–T7 على build نظيف، وتسجيل النتائج.
4. استكمال البيانات: 28 core import قابل للتكرار + human verification للأسعار/المواعيد.
5. Redis rate limit للإنتاج، وaggregate upload cap، و`Cache-Control: no-store` للـ auth.
6. إصلاح dense embeddings (`torchvision`) أو توثيق sparse-only كوضع تشغيلي واضح.
7. إضافة E2E test للـ UI مع backend حقيقي، ومراجعة بشرية للردود.

---

## الجزء 3 — 25 سؤال متوقع من الدكتور

### أسئلة عادية (1–20)

**1. المشروع بيعمل إيه في جملة واحدة؟**
Chat ثنائي اللغة لتخطيط رحلات مصر: بيجمع متطلبات المستخدم، بيختار أماكن من DB، بيحسب ميزانية، بيعمل جدول يوم بيوم، وبيجاوب أسئلة معرفية من RAG مع citations.

**2. المشكلة اللي بيحلها إيه؟**
إن تخطيط رحلة لمصر بيحتاج تجميع معلومات من مصادر متفرقة وحسابات ميزانية ومواعيد. التطبيق بيحول الكلام الطبيعي لخطة قابلة للتعديل، وبيوضح المصادر والـ warnings بدل ما يخترع.

**3. ليه FastAPI مش Flask/Django؟**
لأنه typed بـ Pydantic، فيه dependency injection مناسبة للـ auth/rate limit، async، OpenAPI تلقائي، وTestClient سهل. المشروع API-heavy مش content site، فـ FastAPI مناسب أكتر.

**4. ليه LangGraph مش prompt واحد كبير؟**
لأن التخطيط فيه مراحل مستقلة: requirements، places، budget، schedule، validation، revision. LangGraph بيدي state صريحة وconditional edges وcheckpoints وretry، فلو مرحلة فشلت نقدر نرجع من غير ما نفسد الخطة كلها.

**5. إيه الـ nodes الأساسية في الـ graph؟**
`orchestrator` → (`rag` أو `revision` أو `collector`) → `places` → `budget` → `scheduler` → `validation` → `compose`. فيه retry edges من validation لـ budget/scheduler، وrevision بيختار earliest stage.

**6. رحلة الـ chat request بتمشي إزاي؟**
React بيبعت `POST /chats` بـ Bearer token → FastAPI بيتحقق من JWT والـ rate limit والملكية → بيحفظ رسالة المستخدم → بيشغل الـ graph بـ `thread_id` → النتيجة بتتحفظ في `chat_messages` → الـ frontend بيرندر الخطة/الميزانية/citations.

**7. RAG هنا بيشتغل إزاي؟**
بيستخدم hybrid retrieval: dense من Chroma بـ E5 embeddings + sparse BM25، ويدمجهم بـ RRF، وبعدها `select_documents` بيفلتر حسب المدينة والـ section. الـ RAG agent بيجاوب من الـ evidence بس ويرجع citations.

**8. إيه هو RRF وليه مستخدم؟**
Reciprocal Rank Fusion بيجمع ranks: `score = Σ weight/(k+rank)`. السبب إن BM25 وcosine similarity scales مختلفة، فلو جمعنا raw scores النتيجة تبقى غير عادلة؛ RRF بيجمع ترتيب كل retriever.

**9. لو Groq رجع 429 أو timeout، بيحصل إيه؟**
الـ rotator بيجرب مفتاح تاني، والـ `llm.py` بيقرأ الـ retry hint، يستنى لو قصير (≤15s) ويعيد مرة، ولو طويل بيرجع deterministic fallback. الـ planner بيكمل خطة كاملة، والـ RAG بيرجع extractive answer مع citations.

**10. إزاي الحالة بتفضل بين الرسائل؟**
الـ LangGraph checkpointer بيحفظ state في PostgreSQL keyed بـ `thread_id`. الـ state فيها `trip_requirements`، `messages`، `trip_plan`، `budget_summary`، `pending_clarification`، etc. عشان كده "خليها 3 أيام" بتفهم في سياق الخطة.

**11. إزاي بتتأكد إن الشات ملك المستخدم؟**
كل thread ليها `owner_id` = `auth.users.id`. `_get_owned_thread` بتقارن `owner_id` بـ `user.user_id`، ولو مختلف بترجع 404. الفحص قبل الـ graph وعلى كل قراءة history.

**12. الـ JWT بيتحقق إزاي؟**
عن طريق JWKS من Supabase، مع التحقق من التوقيع و`iss` و`aud` و`exp` و`iat` و`sub`. الـ role بييجي من `app_metadata.role` فقط.

**13. ليه role من `app_metadata` مش `user_metadata`؟**
لأن `user_metadata` المستخدم يقدر يعدله، فلو اعتمدنا عليه أي user يرفع نفسه لـ admin. `app_metadata` بيتكتب بـ service role/admin API فقط.

**14. إزاي الخطة بتفضل ظاهرة بعد reload؟**
migration 004 ضافت `trip_plan`، `budget_summary`، `warnings`، `citations`، `response_language` لجدول `chat_messages`. الـ route بيحفظهم مع الرد، والواجهة بتقرأهم من history بدل ما تعيد التوليد.

**15. Budget بيتعامل مع الأسعار الناقصة إزاي؟**
بيستخدم `ticket_price` الموجود فقط، وبيحط "غير متاح" للناقص، وبيستبعده من الـ confirmed total. الـ `budget_summary` بيبقى partial مع warnings، ومفيش تخمين أو سعر مخترع.

**16. Scheduler بيحترم المواعيد إزاي؟**
بيستخدم `opening_hours` و`average_visit`، ويحسب المسافات من road matrix، ويحط lunch/activities في clock windows. لو الساعات مش معروفة، ما بيعتبرهاش "مغلق"؛ بيحط warning بدل اختراع.

**17. Admin بيدير إيه؟**
Places CRUD، price/hours، documents PDFs، verify، وcreate admin user. وكمان ingestion: preview، list/detail، approve/reject، retry-sync. كل الـ endpoints محمية بـ admin role.

**18. إيه الفرق بين ingestion preview وapply؟**
Preview بيسجل batch/items وreview plan من غير ما يكتب places. Approve هو المسار الوحيد اللي بيكتب places، والجديد بيتكتب `is_active=false` لحد ما admin يفعله. الـ Chroma sync بيروح لـ isolated dev collection.

**19. الـ DB schema شكلها إيه؟**
5 جداول أساسية: `chat_threads`، `chat_messages`، `places`، `ingestion_batches`، `ingestion_items`، plus LangGraph checkpoint tables. الـ migrations 000–005 additive وidempotent وبتتطبق يدويًا.

**20. المشروع بيتشغل ويتختبر إزاي؟**
Backend: `python -m compileall -q .` و`python -m pytest -c pytest.ini .` مع `DATABASE_URL=sqlite://`. Frontend: `npm.cmd test -- --run` و`npm.cmd run build`. النتيجة الحالية 489/3 و6/6 و35 module. الأوامر كاملة في الجزء 4.

### أسئلة tricky (21–25)

**21. [tricky] الـ dense RAG متعطل على الجهاز. إزاي تقول إن فيه RAG؟**
الكود فيه dense + sparse + RRF، لكن الـ live على الجهاز ده sparse/BM25 لأن dense بيفشل بسبب `torchvision`. يعني الـ RAG شغال فعليًا، لكن نصفه الدلالي مش متاح في البيئة دي؛ لازم أصلح الـ embedding stack أو أوضح إن الوضع التشغيلي sparse-only. مش صح أقول إن الـ hybrid كامل شغال live.

**22. [tricky] 37 مكان و9 مدن و0 verified. البيانات كافية؟**
لأ، مش كافية للإنتاج. 16 place بس عندها سعر، 18 عندها hours، ومدن زي Hurghada/Siwa فيها بيانات رقيقة؛ عشان كده الخطط بتعمل warnings أو بتشيل أماكن. هي كافية كـ demo/portfolio، لكن محتاجة human verification واستيراد الـ 28 core بشكل قابل للتكرار.

**23. [tricky] RLS مش مفعّل والـ rate limit in-memory. ده آمن للإنتاج؟**
مش آمن للإنتاج بالكامل. الـ JWT والملكية والـ CORS والـ fail-closed rate limit حلوين، لكن RLS لازم يتفعّل ويتختبر، والـ rate limit لازم Redis مع multi-worker، وفيه hardening ناقص (aggregate upload cap، `no-store`، localStorage). لازم أقول ده صراحة بدل ما أسميه production-ready.

**24. [tricky] 489 test ناجح، بس live probe متوقف وCI نفسه untracked. إزاي ده؟**
الاختبارات بتشتغل offline وSQLite وبتحاكي الـ LLM، فهي مفيدة لكنها مش proof على live. الـ live rerun الأخير مش مكتمل لأن الـ backend كان down، و`.github/`/`pytest.ini`/`RUN.md` لسه في working tree فمش هتشتغل على GitHub. لازم commit للـ CI وتشغيل live probe قبل أي ادعاء إن كله أخضر.

**25. [tricky] لو هتصلح حاجة واحدة قبل التسليم، تبدأ بإيه؟**
أبدأ بالـ hygiene + evidence: commit للـ CI/config/docs، وتشغيل live probe على build نظيف. بعدها RLS، وبعدها البيانات (import + verification). لو هختار حاجة واحدة بس: **إغلاق فجوة الـ live/CI evidence**، لأن من غيرها كل الأرقام مجرد offline claims.

---

## الجزء 4 — أوامر PowerShell جاهزة

> قبل أي أمر: متطبعش أي قيمة من `backend/.env`. الأوامر دي مش بتقرأ المفاتيح ولا بتطبعها.

### ملخص الحالة

| # | الأمر | الحالة |
|---|---|---|
| 1 | `git log` / `git show` | verified |
| 2 | `python -m compileall -q .` | verified |
| 3 | `python -m pytest -c pytest.ini .` | verified (489 passed, 3 skipped) |
| 4 | `npm.cmd test -- --run` | verified (6 passed / 3 files) |
| 5 | `npm.cmd run build` | verified (35 modules) |
| 6 | importer dry-run | verified (28 normalized, 0 rejected, 0 writes) |
| 7 | offline fuzzer smoke | verified (24 conversations, 0 code bugs, 37 gaps) |
| 8 | migrations / seeds | not verified (needs live server) |
| 9 | uvicorn / health endpoints | not verified (needs live server) |
| 10 | live probes | not verified (needs live server) |

### C1 — التحقق من تاريخ المشروع

```powershell
cd D:\rehla-guide-github
git --no-pager log --reverse --date=short --pretty=format:"%h|%ad|%s"
git --no-pager show --stat --oneline 03ee79e
git --no-pager show --stat --oneline b31db12
git --no-pager status --short
```

**الحالة:** verified. الأرقام المذكورة في الجزء 1 (101 commit على HEAD، 102 مع كل الـ refs، 144 entry، 67 files في merge) طلعت من الأوامر دي.

### C2 — Backend: compile + tests

```powershell
cd D:\rehla-guide-github\backend
$env:DATABASE_URL = 'sqlite://'
$env:PYTHONPATH = (Resolve-Path .).Path
$env:PYTHONIOENCODING = 'utf-8'
python -m compileall -q .
python -m pytest -c pytest.ini .
```

**الحالة:** verified. النتيجة الفعلية:

```text
compileall: OK
489 passed, 3 skipped, 4 warnings, 67 subtests passed in 22.19s
```

الـ 3 skips هما embedding tests؛ مش failures.

### C3 — Frontend: tests + build

```powershell
cd D:\rehla-guide-github\frontend
npm.cmd test -- --run
npm.cmd run build
```

**الحالة:** verified. النتيجة:

```text
Test Files  3 passed (3)
Tests       6 passed (6)
35 modules transformed
built in 727ms
```

ملاحظة: على الجهاز ده `npm` العادي (npm.ps1) بيتوقف بسبب PowerShell execution policy، فاستخدم `npm.cmd`. على CI (Ubuntu) الأمر `npm test -- --run` عادي.

### C4 — Importer dry-run

```powershell
cd D:\rehla-guide-github\backend
python -m importers.run --source "D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json" --report "$env:TEMP\rehla-import-dry-run.json"
```

**الحالة:** verified. النتيجة:

```text
Places: 28 normalized, 0 rejected
Writes: 0 database, 0 activation, 0 deletion, 0 Chroma
```

المسار الخارجي موجود على الجهاز. لو الملف مش موجود عندك، غيّر `--source` للمسار الصحيح؛ dry-run مش بيكتب في DB ولا Chroma.

### C5 — Offline fuzzer smoke

```powershell
cd D:\rehla-guide-github
python tests\fuzz_conversations.py --conversations 20
```

**الحالة:** verified. النتيجة في آخر run:

```text
Done: 37 failure(s) (0 code bugs, 37 data gaps).
By invariant: I15-zero-day=5, I5-min-items=32
```

ده smoke سريع، مش الـ 500-conversation run. الأمر بيضيف report في `FUZZ_FAILURES.md` وهو git-ignored.

### C6 — Migrations (لا تشغلها من غير مراجعة)

```powershell
cd D:\rehla-guide-github
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/000_preflight_checks.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/001_chat_thread_owner.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/002_places_normalization.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/003_continuous_ingestion.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/004_chat_message_payloads.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/005_place_importance.sql
```

**الحالة:** not verified (needs live server). لم يتم تشغيل أي migration في هذه الجولة، ولم يتم لمس قاعدة البيانات. الترتيب مهم، و`000` read-only. `staging_base_schema.sql` لقاعدة جديدة فاضية فقط وممنوع على production. على staging استخدم `REHLA_STAGING_DATABASE_URL` للـ 000–003، ومتفعلش 004/005 على production من غير backup وموافقة.

Seeds (also not run; they write to the DB):

```powershell
cd D:\rehla-guide-github\backend
python scripts\seed_extra_places.py
python scripts\seed_place_importance.py
```

**الحالة:** not verified (needs live server).

### C7 — تشغيل الـ backend والـ health checks

```powershell
cd D:\rehla-guide-github\backend
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

في terminal تاني:

```powershell
curl.exe http://127.0.0.1:8000/healthz
curl.exe http://127.0.0.1:8000/readyz
```

**الحالة:** not verified (needs live server). لم نعد تشغيل الـ backend ولم نوقفه. وقت كتابة الملف، فحص read-only لـ `/readyz` رجع `{"status":"ready"}`، لكن ده مش بديل عن تشغيل الـ live probes. لو `/readyz` رجع 503، الـ API شغال بس الـ DB مش متاحة.

### C8 — Live probes (مش هتتشغل هنا)

```powershell
cd D:\rehla-guide-github
python tests\live_probe_fuzz.py --conversations 50
python tests\live_probe_trip_flow.py
python tests\live_probe_fix_round.py
```

**الحالة:** not verified (needs live server). مشغلتهمش عشان مفيش restart ولا load إضافي على السيرفر. لازم `/readyz` يكون ready الأول.

### C9 — Frontend dev (اختياري)

```powershell
cd D:\rehla-guide-github\frontend
npm.cmd run dev
```

**الحالة:** not verified (needs live server). لم نبدأ dev server.

---

## خلاصة سريعة

- المشروع Demo قوي لفكرة AI trip planner: FastAPI + LangGraph + RAG + React + Supabase.
- أقوى حاجة فيه: فصل الـ planning stages، الـ deterministic fallback، والـ citations/grounding guard.
- أضعف حاجة فيه: البيانات (37/0 verified)، dense RAG متعطل على الجهاز، RLS/rate limit للإنتاج، والـ live/CI evidence الناقص.
- 489 backend test + 6 frontend tests + 35-module build أرقام حقيقية، لكنها offline.
- مش production-ready، والـ `PRE_PUSH_REPORT.md` نفسه كتب **NOT READY**. ده مش عيب في الشرح؛ ده الوضع الفعلي.

## مراجع داخل الريبو

- `README.md` — API، env، auth، roles، security summary.
- `RUN.md` — تشغيل، migrations، tests، fuzz، troubleshooting.
- `docs/TASK_STATUS.md` — تاريخ المراحل والأرقام.
- `docs/FINAL_STATUS.md` — الأرقام النهائية والحدود الصريحة.
- `docs/PRE_PUSH_REPORT.md` — security findings S1–S10، CI findings C1–C5، secret scan.
- `docs/AUTONOMOUS_USER_TEST_REPORT.md` — QA الحقيقي وAppendix B.
- `docs/DATA_COMPLETENESS.md` — تغطية البيانات والـ fresh-DB caveat.
- `docs/FINAL_READINESS_REPORT.md` — RLS/الإنتاج.
- `backend/migrations/` — 000–005 + staging base.
- `.github/workflows/ci.yml` — CI commands.
- `tests/fuzz_conversations.py`، `tests/live_probe_fuzz.py` — fuzz evidence.
