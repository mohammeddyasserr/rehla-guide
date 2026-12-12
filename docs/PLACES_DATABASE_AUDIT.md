# Rehla Guide — Places Database Audit

**Date:** 2026-12-05  
**Branch:** `feature/rehla-updates`  
**Scope:** read-only audit of the live PostgreSQL target and ChromaDB, recovery of the original tourism dataset, and isolated retrieval validation.  
**Safety:** PostgreSQL was queried inside a read-only transaction; no database write, migration, import, or activation was performed. With explicit approval, the validated Chroma corpus was promoted into `backend/rag` on 2026-12-05; the original source store was not modified. Secrets were never printed.

---

> ## 2026-12-05 Database/Retrieval Cross-Check (read-only)
>
> This pass re-confirmed the database state read-only while fixing an unrelated retrieval defect. **No database write, migration, import, or staging connection occurred.**
>
> ### Verified facts
>
> - `backend/.env` contains no `REHLA_STAGING_*` variables; the only database URL is the live Supabase pooler (`aws-1-eu-west-1.pooler.supabase.com:5432/postgres`, user `postgres`). It is **not** an isolated staging target.
> - The live `places` table is still pre-`002`: only `id, name, description, city, address, category, latitude, longitude, ticket_price, opening_hours, is_active, average_visit, documents`. The columns `external_id, name_ar, description_ar, metadata, price_status, hours_status` are absent.
> - Row counts: `places=1`, `chat_threads=6`, `chat_messages=70`; `ingestion_batches`/`ingestion_items` do not exist.
> - `backend/agent/tools/places_tools.py` queries `Place.name_ar`, so it **would fail** against this pre-`002` schema until migration `002` is applied.
> - Supabase Auth is reachable (`/auth/v1/health` 200) and JWKS exposes one **ES256** key; tokens cannot be minted from a local HS256 secret, and signup would write to the production Auth project.
>
> ### Retrieval cross-check (database-independent)
>
> - The restored `backend/rag` corpus remains **263 documents / 1024-dim**; it was not modified in this pass.
> - The Arabic city-query fix (`backend/rag/query_expansion.py`, query-side only) was validated against the real corpus: Arabic Luxor moved from **no Luxor document in the top-7** to **rank 1**; English behaviour unchanged.
> - Real-graph runs with real E5 + real Chroma + live Groq confirmed correct Arabic/English answers, language switching, follow-up context, and new-chat isolation (in-memory checkpointer). Full suite: **273 passed, 3 skipped**.
>
> ### Assumption / limitation
>
> The real-graph checks did **not** use the PostgreSQL checkpointer or Supabase auth, so they do not prove the deployed API/frontend journey. The citation lists can still include off-topic chunks from exploratory sub-queries, although answer bodies were correct.
>
> ### Still required (unchanged)
>
> 1. Provision a **physically isolated** staging PostgreSQL database (not the live Supabase target).
> 2. Set `REHLA_STAGING_DATABASE_URL`, `REHLA_STAGING_CONFIRMED=1`, and optional expected host/database assertions.
> 3. Run `000_preflight_checks.sql`, take a `pg_dump`, then apply `002` and `003` with explicit approval.
> 4. Import the 28 places idempotently and verify external IDs and status distributions.
> 5. Provide a staging login/test user, or approve a local embedded PostgreSQL instance, so the authenticated `/chats` and browser journeys can be exercised.
>
> **Status: NOT READY.** Chroma and local RAG are verified; the database remains pre-migration and no isolated staging target exists.

---

## 1. Evidence Sources

| Asset | Path | State |
|---|---|---|
| Original tourism dataset | `D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json` | Recovered, byte-identical to the historical audit |
| Original Chroma store | `D:\Egypt-AI-Tourism-Guide\data\chroma` | Recovered, populated |
| Repository Chroma store | `D:\rehla-guide-github\backend\rag` | Restored 2026-12-05 (263 documents) |
| Live PostgreSQL | `backend/.env` → Supabase pooler | Read-only audit only |
| Evaluation queries | `backend/rag/eval/queries.json` | 35 queries: 31 place, 4 `not_for_rag` |

Dataset integrity:

- SHA-256: `beeab78a0e976c70e7cf528d27c0f5b2d3b19511e86a390d0da6dd6815c4f753`
- Size: `401,663` bytes
- Project/version: `RehlaAI v0.6`
- Places: `28`
- Cities: `9`
- Activities: `9`
- Itineraries: `6`
- Planning rules: `3`
- Transportation routes: `0` (the source explicitly records that no reliable route data was available)

---

## 2. PostgreSQL Target

| Property | Observed | Notes |
|---|---|---|
| Engine | PostgreSQL `17.12` | Supabase pooler |
| Database | `postgres` | Production-like target |
| Role | `postgres` | Table owner; bypasses RLS |
| Network | Supabase pooler (`aws-1-eu-west-1`) | Credentials not printed |
| Transaction | `SET TRANSACTION READ ONLY` | No writes attempted |

### 2.1 Row counts

| Table | Rows |
|---|---:|
| `public.places` | **1** |
| `public.chat_threads` | 6 |
| `public.chat_messages` | 70 |
| `public.ingestion_batches` | does not exist |
| `public.ingestion_items` | does not exist |
| `public.documents` | does not exist |

The checkpoint tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`) exist, so LangGraph persistence is provisioned. The ingestion tables from migration `003` are absent, which confirms migration `003` has not been applied.

### 2.2 Schema state

`public.places` is still at the pre-migration shape. Columns present:

`id`, `name`, `description`, `city`, `address`, `category (jsonb)`, `latitude`, `longitude`, `ticket_price (jsonb)`, `opening_hours (jsonb)`, `is_active`, `average_visit`, `documents (jsonb)`.

Columns required by migration `002` but **missing**:

`external_id`, `name_ar`, `description_ar`, `metadata`, `price_status`, `hours_status`.

Indexes present: `places_pkey` only. The unique `external_id` index and the lookup indexes from `002` do not exist. Migration `002` has not been applied.

### 2.3 Live place — row by row

| Field | Value |
|---|---|
| `id` | `6862c2b2-f3d4-4a14-b5be-35a1e6ab5391` |
| `name` | Saqqara Pyramid Complex |
| `city` | Giza |
| `is_active` | `true` |
| `category` | `{"main": "Historical", "subcategories": ["Archaeological Site", "Pyramid", "Landmark"]}` |
| `latitude` / `longitude` | `29.8713` / `31.2165` |
| `average_visit` | `120` minutes |
| `ticket_price` | Egyptian adult `60 EGP`, Egyptian child `30 EGP`, foreigner adult `450 EGP`, foreigner child `221 EGP` |
| `opening_hours` | Mon 09:00–20:00; Tue **21:09–20:12 (invalid)**; Wed 09:00–20:00; Thu **09:08–21:00**; Fri 09:00–20:00; Sat 09:00–20:00; Sun 09:00–20:00 |
| `documents` | `[]` (0 documents) |
| `description` | "An archaeological site featuring the Step Pyramid of Djoser." |
| Provenance | None: no `external_id`, `name_ar`, `description_ar`, `metadata`, `price_status`, or `hours_status` |

Data-quality observations:

1. Tuesday's opening time (`21:09`) is later than its closing time (`20:12`), so the interval is invalid.
2. Thursday's `09:08` opening is unusual and unverified.
3. The row cannot be reconciled to the dataset by `external_id` because the column does not exist.
4. The name differs from the dataset's canonical `Saqqara and the Step Pyramid of Djoser`.
5. `category.main` is capitalized (`Historical`), while the dataset uses `historical`; migration `002` would normalize this.
6. `documents` is empty, so the place has no attached PDF evidence.
7. The row is active despite having no verified provenance.

---

## 3. Dataset Reconciliation — Place by Place

The source dataset contains 28 places. The live database contains one row. Only `saqqara_001` has a plausible live counterpart, and even that match is name-based because `external_id` is absent.

| # | external_id | name_en | name_ar | city | category | live DB row |
|---|---|---|---|---|---|---|
| 1 | `giza_pyramids_001` | Giza Pyramids and Sphinx | أهرامات الجيزة وأبو الهول | Giza | historical | missing |
| 2 | `gem_001` | Grand Egyptian Museum | المتحف المصري الكبير | Giza | museum | missing |
| 3 | `saqqara_001` | Saqqara and the Step Pyramid of Djoser | سقارة وهرم زوسر المدرج | Giza | historical | yes — Saqqara Pyramid Complex only |
| 4 | `dahshur_001` | Dahshur Pyramids (Bent and Red Pyramids) | أهرامات دهشور (المنحني والأحمر) | Giza | historical | missing |
| 5 | `egyptian_museum_001` | Egyptian Museum in Tahrir | المتحف المصري بالتحرير | Cairo | museum | missing |
| 6 | `nmec_001` | National Museum of Egyptian Civilization (NMEC) | المتحف القومي للحضارة المصرية | Cairo | museum | missing |
| 7 | `khan_khalili_001` | Khan El-Khalili Bazaar | خان الخليلي | Cairo | cultural | missing |
| 8 | `moez_street_001` | Al-Muizz Street | شارع المعز | Cairo | historical | missing |
| 9 | `al_azhar_001` | Al-Azhar Mosque | الجامع الأزهر | Cairo | religious | missing |
| 10 | `citadel_001` | Saladin Citadel and Muhammad Ali Mosque | قلعة صلاح الدين ومسجد محمد علي | Cairo | historical | missing |
| 11 | `sultan_hassan_001` | Sultan Hassan Mosque and Madrasa | مسجد ومدرسة السلطان حسن | Cairo | religious | missing |
| 12 | `coptic_cairo_001` | Coptic Cairo (Hanging Church and Ben Ezra Synagogue) | مصر القديمة (الكنيسة المعلقة ومعبد بن عزرا) | Cairo | religious | missing |
| 13 | `karnak_001` | Karnak Temple Complex | معبد الكرنك | Luxor | historical | missing |
| 14 | `luxor_temple_001` | Luxor Temple | معبد الأقصر | Luxor | historical | missing |
| 15 | `valley_kings_001` | Valley of the Kings | وادي الملوك | Luxor | historical | missing |
| 16 | `hatshepsut_001` | Temple of Hatshepsut (Deir el-Bahari) | معبد حتشبسوت (الدير البحري) | Luxor | historical | missing |
| 17 | `colossi_memnon_001` | Colossi of Memnon | تمثالا ممنون | Luxor | historical | missing |
| 18 | `abu_simbel_001` | Abu Simbel Temples | معبدا أبو سمبل | Aswan | historical | missing |
| 19 | `philae_001` | Philae Temple | معبد فيله | Aswan | historical | missing |
| 20 | `nubian_village_001` | Nubian Villages and Elephantine Island | القرى النوبية وجزيرة إلفنتين | Aswan | cultural | missing |
| 21 | `high_dam_001` | Aswan High Dam | السد العالي | Aswan | cultural | missing |
| 22 | `bibliotheca_001` | Bibliotheca Alexandrina | مكتبة الإسكندرية | Alexandria | cultural | missing |
| 23 | `qaitbay_001` | Citadel of Qaitbay | قلعة قايتباي | Alexandria | historical | missing |
| 24 | `kom_shoqafa_001` | Catacombs of Kom El-Shoqafa and Pompey's Pillar | كتاكومب كوم الشقافة وعمود السواري | Alexandria | historical | missing |
| 25 | `ras_mohammed_001` | Ras Mohammed National Park | محمية رأس محمد | Sharm El-Sheikh | nature | missing |
| 26 | `giftun_001` | Giftun Islands | جزر الجفتون | Hurghada | nature | missing |
| 27 | `siwa_oracle_001` | Temple of the Oracle of Amun (Siwa) | معبد وحي آمون (سيوة) | Siwa Oasis | historical | missing |
| 28 | `st_catherine_001` | Saint Catherine's Monastery and Mount Sinai | دير سانت كاترين وجبل موسى | Saint Catherine | religious | missing |

**Reconciliation result:** `1` live row, `27` dataset places absent, `0` reliable external-ID matches because the column does not exist. The live database is not a restored copy of the dataset.

---

## 4. ChromaDB Audit

### 4.1 Repository collection (`backend/rag`)

| Property | Before promotion | After promotion (2026-12-05) |
|---|---|---|
| Persist directory | `D:\rehla-guide-github\backend\rag` | same |
| Collection | `rehlai_knowledge` | same |
| Documents | **0** | **263** |
| `chroma.sqlite3` | `188,416` bytes | `2,916,352` bytes |
| `ingest_manifest.json` | absent | present (263 entries) |
| `bm25_corpus.json` | absent | present (`289,739` bytes) |
| Embedding dimension | none stored | **1024** |
| Pre-promotion backup | — | `backend/rag_chroma_backup_20261205-082727` |

Before promotion, dense retrieval had zero candidates, the BM25 corpus was empty, and `methods_used` was `[]`. After promotion, the default `ChromaStore()` reports `263` documents, the stored dimension matches the E5 embedder, and a live Arabic `rag_tool` call returns 7 documents with `["dense", "sparse"]`.

**Packaging note:** `backend/.gitignore` ignores `chroma.sqlite3` and `*.bin`, so the binary index will not be committed. `bm25_corpus.json` and `ingest_manifest.json` are currently untracked. A deployment must reproduce the index from the source/ingestion pipeline or ship the whole Chroma directory as a separate artifact; do not commit a manifest that does not match the deployed SQLite index.

### 4.2 Recovered source collection

| Property | Value |
|---|---|
| Persist directory | `D:\Egypt-AI-Tourism-Guide\data\chroma` |
| Collection | `rehlai_knowledge` |
| Documents | **263** |
| Manifest entries | **263** |
| Embedding dimension | **1024** |
| Embedding model | `intfloat/multilingual-e5-large` |
| Files | 11 |
| `chroma.sqlite3` SHA-256 | `2306717d5ff7d2ccdac18ea198d91cf4a0c67f736236569b6134c6a2be7c5f75` |
| `ingest_manifest.json` SHA-256 | `5d68785c0a35bb851da1ba4d0ba4a7872fa366bea35d52a4f80b7ceafdade72d` |
| `bm25_corpus.json` SHA-256 | `363c8624024f2ccf22be0dc1e70b22edc5f0955f4015f013968b38f13deb419b` |

Chunk metadata carries `place_id`, `place_name`, `name_arabic`, `city`, `category`, `collection` (`place`/`city`/`activity`/`itinerary`), `source_file`, `kb_version`, `verification_status`, and `kb_disclaimer`. Every sampled chunk referenced `rehlaai_rag_data_enhanced.json`.

### 4.3 Isolated validation (temporary copy only)

A temporary copy of the recovered store was opened with the real `ChromaStore`, real `intfloat/multilingual-e5-large` embedder, dense retrieval, BM25, and RRF hybrid fusion. The production directory and collection were not modified.

| Check | Result |
|---|---|
| Collection count | `263` |
| Stored embedding dimension | `1024` |
| Embedder dimension | `1024` |
| Dimension mismatch | none |
| Dense + sparse methods reported | `["dense", "sparse"]` |
| Arabic spot query 1: `رشحلي أهم الأماكن السياحية في القاهرة.` | 7 documents; top hit `city_cairo::overview::1` |
| Arabic spot query 2: `ما هي أسعار تذاكر الأهرامات؟` | 7 documents; top hit `dahshur_001::overview::2` |
| Arabic spot query 3: `ايه أحسن وقت لزيارة معبد الكرنك؟` | 7 documents; top hit `st_catherine_001::overview::2` |
| Arabic spot query 4: `اعمللي خطة 3 أيام في الأقصر.` | 7 documents; top hit `it_luxor_3d` |
| Arabic spot query 5: `هل المتحف المصري الكبير مفتوح يوم الجمعة؟` | 7 documents; top hit `act_museum_visits` |

### 4.4 Full evaluation set

All 31 place queries were run through dense and hybrid retrieval at `top_k=5` on the temporary copy:

| Metric | Dense | Hybrid | Delta |
|---|---:|---:|---:|
| Hit rate | **1.0000** | **1.0000** | 0 |
| Recall | **1.0000** | **1.0000** | 0 |
| MRR | **0.9742** | **0.9677** | -0.0065 |
| English MRR | 1.0000 | 1.0000 | 0 |
| Arabic MRR | 0.9579 | 0.9474 | -0.0105 |

Only two Arabic queries rank the expected place second rather than first: `ar_philae` ("أي معبد يقع على جزيرة في أسوان؟") and `ar_luxor_temple` ("معبد الأقصر على كورنيش النيل"). Every expected place appears in the top 5.

The four `not_for_rag` price/hour queries produced a `0.75` "price or hours text present in retrieved chunks" risk rate under both dense and hybrid. That is a property of the corpus, not the index: descriptive chunks contain price/hour text. The orchestrator must still route structured price/hour questions to SQL/structured tools rather than answer them from RAG text. This remains a documented residual risk.

---

## 5. Findings

| # | Finding | Severity | Evidence |
|---|---|---|---|
| 1 | Repository Chroma collection was empty, then restored to `263` docs with approval | Resolved for RAG | `backend/rag` count before/after |
| 2 | Recovered source collection is complete (`263` docs, 1024-dim) | Restoration asset available | Recovered store + isolated validation |
| 3 | Live PostgreSQL has `1` place, not the `28` in the dataset | Data gap | Read-only audit |
| 4 | Migration `002` is not applied (`external_id` etc. absent) | Schema gap | `information_schema` |
| 5 | Migration `003` is not applied (ingestion tables absent) | Ingestion gap | `information_schema` |
| 6 | The one live place has invalid Tuesday hours and no provenance | Data quality | Row inspection |
| 7 | `/health` is not a backend route; `/healthz` and `/readyz` are canonical | Documentation only | Route source and frontend grep |
| 8 | `not_for_rag` queries can surface price/hour text from Chroma | Residual risk | Evaluation harness |

---

## 6. Restoration Record

### 6.1 Chroma restoration — executed 2026-12-05 with explicit approval

1. Confirmed no Python/uvicorn process held a Chroma handle.
2. Backed up the existing `backend/rag/chroma.sqlite3` to `backend/rag_chroma_backup_20261205-082727`.
3. Copied from `D:\Egypt-AI-Tourism-Guide\data\chroma` into `backend/rag`: `chroma.sqlite3`, the two UUID segment directories, `bm25_corpus.json`, and `ingest_manifest.json`.
4. Verified against the real default path:
   - persist directory `D:\rehla-guide-github\backend\rag`
   - collection `rehlai_knowledge`
   - `ChromaStore().count() == 263`
   - manifest entries `263`
   - stored embedding dimension `1024` equals `LocalEmbedder().dimension`
   - live `rag_tool(query="رشحلي أهم الأماكن السياحية في القاهرة.")` returned 7 documents with `["dense", "sparse"]`
   - full backend suite after promotion: **265 passed**
5. Source-store hashes were identical before and after the copy, proving the original was not modified.
6. Rollback is available by restoring the timestamped backup.

### 6.2 PostgreSQL restoration

This is a separate, larger gate and is **not approved**:

1. Provision a physically isolated staging database (not the live Supabase target).
2. Set `REHLA_STAGING_DATABASE_URL`, `REHLA_STAGING_CONFIRMED=1`, and expected host/database assertions.
3. Run `000_preflight_checks.sql`, review the output, and take a `pg_dump`.
4. Apply migrations `002` and `003` with explicit approval.
5. Run `python -m importers.run --source ... --apply --staging --batch-id <id>`.
6. Verify `28` external IDs, zero rejected records, and the expected price/hours status distribution.
7. Promote only after retrieval and API checks pass on staging.

The CLI dry run already proves the source is importable: **28 normalized, 0 rejected, 76 warnings, 0 writes**.

---

## 7. Verdict

**Chroma: RESTORED and verified.** The repository collection `rehlai_knowledge` now contains the complete 263-document corpus with matching `1024`-dimension embeddings, a 263-entry manifest, and working dense + BM25 retrieval. The full backend suite passes after promotion.

**PostgreSQL: NOT READY.** The live target still has one active place, a pre-`002` schema, and no ingestion tables. The application ORM now expects `external_id`, `name_ar`, `description_ar`, `metadata`, `price_status`, and `hours_status`, so place queries against this database will fail until migrations `002`/`003` are applied and the dataset is imported.

**Final status: NOT READY.**

Remaining approval: provision a physically isolated staging PostgreSQL target, run `000` preflight, take a backup, apply `002`/`003`, and import the 28 places. The Chroma restoration is complete; no further Chroma write is required.
