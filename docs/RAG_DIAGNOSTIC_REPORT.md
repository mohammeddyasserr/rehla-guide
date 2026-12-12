# RehlaAI — RAG Diagnostic Report

**Date:** 2026-12-04
**Branch:** `feature/rehla-updates` (HEAD `b31db12`)
**Target query:** `رشحلي أهم الأماكن السياحية في القاهرة.`
("Recommend the most important tourist attractions in Cairo.")

**Storage safety:** every retrieval experiment used a temporary Chroma directory and a temporary collection name. The production collection `rehlai_knowledge` and the default persist directory `backend/rag` were never opened or written during the 2026-12-04 diagnosis. No collection was reset or deleted.

> **2026-12-05 restoration update.** The original populated corpus was recovered at `D:\Egypt-AI-Tourism-Guide\data\chroma` (263 documents, 1024-dimension `intfloat/multilingual-e5-large`, 263 manifest entries). It was validated in a temporary copy (31/31 place queries retrieved at top-5; MRR 0.9742 dense / 0.9677 hybrid) and then, **with explicit approval**, promoted into `backend/rag` after backing up the previous empty store. The default-path `rag_tool` now returns 7 documents with `["dense", "sparse"]`, and the full backend suite passes (265 tests). The "production corpus absent" statements later in this report describe the 2026-12-04 state and are superseded. See `PLACES_DATABASE_AUDIT.md` §4 and §6.

---

> ## Arabic Retrieval and Live-Graph Quality Pass — 2026-12-05 (later pass)
>
> This pass exercised the **restored 263-document corpus with the real embedder and the real Groq models**, found and fixed one measurable Arabic retrieval defect and one payload-size defect, and verified language switching, follow-up context, and new-chat isolation on the real LangGraph pipeline. No Chroma document was modified; `backend/rag` was treated as read-only.
>
> ### Verified defect 1 — Arabic city queries could miss their own city
>
> Measured on the real corpus with hybrid retrieval (`top_k=7`):
>
> | Query | Before fix | After fix |
> |---|---|---|
> | `إيه أشهر المعالم السياحية في الأقصر؟` | **no Luxor document in top-7**; `city_aswan` ranked first | `city_luxor::overview::0` **rank 1** |
> | `إيه أفضل الأماكن السياحية في أسوان؟` | `city_saint_catherine` first | `city_aswan` / `high_dam` in top-7 |
> | Arabic Cairo / Giza queries | already relevant | unchanged (still relevant) |
> | English Luxor / Aswan queries | already relevant | unchanged |
>
> Root cause: the Arabic city-overview chunk for Luxor (`city_luxor::overview::1`) starts with `الوصف: طيبة القديمة…` and **never contains the word `الأقصر`**, while the embedding model also reads `الأقصر` as the comparative adjective "shorter". A pure metadata filter cannot fix it because city-overview chunks use region values (`Upper Egypt`) rather than canonical cities (`Luxor`/`Aswan`).
>
> Fix (query-side only, corpus untouched): `backend/rag/query_expansion.py` detects a canonical Arabic/English city name in an Arabic query and appends its canonical English name for retrieval; `backend/agent/tools/rag_tool.py` calls it. The caller's original query is preserved in citations; the expansion is exposed only as `expanded_query` for diagnostics. English queries are returned unchanged.
>
> Regression tests: `backend/rag/test_query_expansion.py` (**7 passed**, pure/no model) and `backend/rag/test_arabic_city_retrieval.py` (**3 passed** against the real corpus, gated by `REHLA_RUN_EMBEDDING_TESTS=1`).
>
> A 12-query Arabic/English retrieval matrix was re-run against the real corpus afterward: all 12 returned 7 documents with `["dense", "sparse"]` and at least one city-relevant document.
>
> ### Verified defect 2 — Groq token-limit failure from duplicated tool payload
>
> Two of six real graph queries failed with Groq **HTTP 413 (7000 input-tokens-per-minute)** because `rag_tool` returned each document twice (once in `documents`, once in `results[].content`) and multiple tool rounds accumulated the payload. Measured: one Arabic Luxor result was **7,606 JSON chars (~2,535 tokens)**, usable but multiplied across rounds.
>
> Fix in `backend/agent/agents/rag/rag.py`: the model now receives a **deduplicated, size-capped** payload (`RAG_TOOL_MAX_DOCS=7`, `RAG_TOOL_MAX_DOC_CHARS=1200`, `RAG_TOOL_MAX_TOTAL_CHARS=6000`) while citations still use the full retrieval result; tool rounds are capped at `RAG_MAX_TOOL_ROUNDS=5`. After the fix, both previously failing Arabic queries answered in Arabic with grounded Luxor/Aswan citations.
>
> A third, smaller fix deduplicates citations **by document across sub-queries** (a source is one source). Observed citation counts fell from 42/21/28 to 27/14/16 on three answers. This does not affect the answer text or retrieval.
>
> ### Verified real-graph results (real E5 + real Chroma + live Groq `qwen/qwen3.8-27b`, in-memory checkpointer)
>
> | Query | Language | Workflow | Result |
> |---|---|---|---|
> | `أشهر الأماكن السياحية في القاهرة؟` | `ar` | `rag` | Arabic, Cairo-grounded |
> | `إيه أشهر المعالم السياحية في الأقصر؟` | `ar` | `rag` | Arabic, Luxor-grounded |
> | `إيه أفضل الأماكن السياحية في أسوان؟` | `ar` | `rag` | Arabic, Aswan-grounded |
> | `What are the most famous tourist attractions in Cairo?` | `en` | `rag` | English, Cairo-grounded |
> | `What are the most famous tourist attractions in Luxor?` | `en` | `rag` | English, Luxor-grounded |
> | `What are the best tourist attractions in Aswan?` | `en` | `rag` | English, Aswan-grounded |
>
> **Language switching:** one thread, `ar` Cairo → `en` "Tell me more about the Egyptian Museum" → `ar` Luxor; each turn's `response_language` matched that turn's query (`ar`, `en`, `ar`).
>
> **Follow-up context:** in one thread, `وإيه أشهر معلم فيها؟` ("and what is the most famous landmark **in it**?") resolved to `ما هو أشهر معلم سياحي في القاهرة؟` and answered with Cairo's Great Pyramid — context carried correctly.
>
> **New-chat isolation:** a brand-new thread asking `إيه أشهر المعالم في الأقصر؟` returned a Luxor answer with Luxor citations (`city_luxor`, `karnak`, `luxor_temple`, `valley_kings`) and **no Cairo carryover**. At the API layer, `routes/chats.py` ownership-checks any client `chat_id` before the graph runs and keys the checkpointer by the verified thread id; a new chat gets a fresh `uuid4()`.
>
> ### Verified vs. assumed
>
> - **Verified:** real 263-doc corpus, real 1024-dim E5 embeddings, real hybrid retrieval, real Groq model IDs (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b` confirmed present and responsive), real graph routing/composition, language switching, follow-up resolution, and in-memory thread isolation.
> - **Assumed / not verified:** these graph runs used `InMemorySaver`, not the PostgreSQL checkpointer, and bypassed HTTP authentication. The FastAPI `/chats` route, Supabase login, and browser UI were **not** exercised end to end.
> - **Residual quality risk:** exploratory sub-queries can still retrieve off-topic chunks (e.g., a Siwa/Aswan document in a Luxor answer's source list). The answer body was correct in every observed case, and deduplicate-by-document reduced noise, but citation relevance is not guaranteed per answer.
> - **Rate-limit note:** the Groq free tier is 7000 input tokens/minute; real-graph runs were paced ~65 s apart to avoid 413.
>
> ### Verification at this point
>
> - Full backend suite: **273 passed, 3 skipped, 4 warnings in 44.15 s** (the 3 skips are the gated real-embedding tests; they pass when enabled).
> - Frontend build unchanged and passing: 34 modules; JS 281.65 kB (86.00 kB gzip), CSS 54.66 kB (11.30 kB gzip).
> - No Chroma write, no database write, no migration, no commit/push/merge.
>
> **Verdict unchanged: RAG is functionally correct on the real local corpus; staging/production readiness remains blocked on the unprovisioned isolated PostgreSQL target and unverified auth/deployment.**

---

## 1. Summary

| Check | Result | Environment |
|---|---|---|
| Orchestrator extracts a standalone knowledge question | PASS | LIVE |
| Orchestrator intent is `rag` consistently | PASS — 12/12 repeats | LIVE |
| Graph routes the turn to the RAG node | PASS | LIVE + TEMP-CHROMA |
| Dense retrieval returns Arabic Cairo attractions | PASS | TEMP-CHROMA |
| BM25/sparse retrieval returns Arabic Cairo attractions | PASS | TEMP-CHROMA |
| Hybrid fusion returns Arabic Cairo attractions | PASS | TEMP-CHROMA |
| RAG agent calls the retrieval tool | PASS | LIVE |
| Answer is in Arabic | PASS | LIVE |
| Citations carry doc id, score, collection, source metadata | PASS — 7 citations | LIVE + TEMP-CHROMA |
| No clarification/questionnaire appended | PASS | LIVE + TEMP-CHROMA |
| Graph-level lifecycle regression test | PASS | LOCAL (fake LLM + fake tool) |
| Production corpus present | **YES — restored 263 documents on 2026-12-05** | VERIFIED (local) |

**RAG lifecycle verdict:** the code path works end to end. The only reason it would return nothing in a fresh deployment is the absence of an ingested production corpus.

---

## 2. Intended Lifecycle

```
user message (Arabic)
  -> orchestrator: standalone knowledge_question + intent
  -> graph route: "rag"
  -> rag_agent
       -> ask(model, tools=[rag_tool])
       -> rag_tool(query)
            -> HybridRetriever
                 -> DenseRetriever (E5 cosine)
                 -> SparseIndex (BM25, Arabic-aware tokenizer)
                 -> RRF fusion
       -> citations built from tool results
  -> compose_response: knowledge_answer only
  -> end (no collector)
```

The critical contract is that a pure recommendation question must not fall through to the collector, even if the router extracts `destination=Cairo`.

---

## 3. Orchestration Diagnostics (LIVE)

### 3.1 Problem observed

In the first full-graph run, the same Arabic query was routed to `plan` and entered the collector questionnaire instead of RAG. Repeating the orchestrator call directly showed occasional `plan` decisions.

### 3.2 Root cause

The orchestrator's structured-output call did not set `temperature`, so the provider's default sampling applied to a classification task. A single different sample flipped `rag` → `plan`.

### 3.3 Fix

- `backend/agent/llm.py`: `ask()` and `_json_fallback()` now accept `temperature` and forward it to the provider.
- `backend/agent/agents/orchestrator/agent.py`: `_interpret()` passes `temperature=0.0`.
- `backend/agent/agents/orchestrator/agent.py`: `_normalize_decision()` no longer lets `destination`/`interests`/`must_visit_places` alone override an explicit `rag` intent.

### 3.4 Post-fix evidence

Three graph-like contexts, four repeats each:

| Context | `rag` | `plan` | `end` |
|---|---|---|---|
| Plain message, no language hint | 4 | 0 | 0 |
| `response_language="ar"` | 4 | 0 | 0 |
| `response_language="ar"`, empty requirements | 4 | 0 | 0 |

**12/12 `rag`.**

Extracted knowledge questions included:

- `What are the most important tourist attractions in Cairo?`
- `ما هي أهم الأماكن السياحية في القاهرة؟`

Both are standalone and suitable for retrieval.

---

## 4. Retrieval Diagnostics (TEMP-CHROMA)

### 4.1 Setup

- Embedder: real `intfloat/multilingual-e5-large`, loaded from the local HF cache (`D:\hf_cache`).
- Store: `ChromaStore(persist_directory=<temp>, collection_name="ar12")`.
- Documents: 9 Arabic travel-knowledge chunks covering Giza, the Egyptian Museum, Khan el-Khalili, Cairo Tower, the Citadel, Luxor timing, Egypt visas, pyramid history, and Aswan.
- Dense top-k: 8; sparse top-k: 8; fused top-k: 7.
- Weights: dense 1.0, sparse 1.0.

### 4.2 Retrieval result

For `رشحلي أهم الأماكن السياحية في القاهرة.`:

- Dense retrieval returned Arabic Cairo attraction chunks.
- BM25 returned Arabic Cairo attraction chunks (Arabic-aware tokenizer).
- Hybrid fusion returned 7 documents.
- `methods_used` reported `["dense", "sparse"]` only when both weights were active (after the fix).
- Overlapping documents were marked `hybrid_retrieval` only when both methods contributed.

### 4.3 Earlier isolated harness

A separate harness with 15 documents (10 English + 5 Arabic) and the same real embedder produced:

- 5 Arabic citations for the Cairo query;
- no production writes;
- correct source metadata.

This confirms the result is not specific to a single fixture.

---

## 5. Live RAG Agent Result

The full graph was invoked with:

```python
{"messages": [{"role": "user", "content": "رشحلي أهم الأماكن السياحية في القاهرة."}]}
```

Observed state:

| Field | Value |
|---|---|
| `workflow_type` | `rag` |
| `response_language` | `ar` |
| `requires_user_input` | `false` |
| `clarification_prompt` | `None` |
| `rag_citations` | **7** |
| `knowledge_answer` | Arabic recommendation with named Cairo attractions |
| `agent_results.rag.status` | `success` |

The answer named Giza/pyramids, the Egyptian Museum, Khan el-Khalili, and other Cairo attractions, grounded in the retrieved chunks. No questionnaire was appended.

### Citation fields verified

Each citation contains:

- `query` — the actual retrieval query (Arabic or English);
- `doc_id` — stable document id;
- `collection` / `section` — topical grouping;
- `score` — fused retrieval score;
- `source_type` — `dense_retrieval`, `sparse_retrieval`, or `hybrid_retrieval`;
- `source.source_file` and `source.language`;
- `excerpt` — capped at 400 characters.

Unit tests additionally assert snippet capping and de-duplication by document id across sub-queries (updated 2026-12-05: a source retrieved by two sub-queries is listed once).

---

## 6. Graph-Level Regression Test

Added `backend/agent/graph/test_combined_turns.py::test_arabic_recommendation_returns_rag_answer_with_citations`.

The test:

1. Feeds the Arabic recommendation.
2. Returns an orchestrator decision with `intent="rag"`, a knowledge question, and `destination="Cairo"`.
3. Fakes the RAG tool to return one Arabic document.
4. Asserts:
   - the RAG node ran;
   - `knowledge_answer` is present;
   - `response_language == "ar"`;
   - `clarification_prompt is None`;
   - `requires_user_input is False`;
   - exactly one citation with the expected `doc_id`, `query`, and source language;
   - `workflow_type == "rag"`.

This test fails against the pre-fix `_normalize_decision` behaviour.

---

## 7. Hybrid Retrieval Defect and Fix

### 7.1 Symptom

`rag_tool` returned:

```json
{
  "methods_used": ["dense", "sparse"],
  "results": [{"source_type": "hybrid_retrieval", "...": "..."}]
}
```

while its default `sparse_weight=0` meant BM25 never contributed. Diagnostics and citations therefore overstated the evidence.

### 7.2 Root cause

- `HybridRetriever.retrieve` always ran sparse search and always appended `"sparse"`.
- `_rrf_fuse` always processed sparse hits and marked overlap `HYBRID`.
- `rag_tool` defaulted sparse off but described itself as hybrid.

### 7.3 Fix

- Zero-weight retrievers are not run.
- `methods_used` reflects only methods that ran and returned hits.
- `HYBRID` requires both weights > 0 and membership in both lists.
- `rag_tool` defaults to `sparse_weight=1`.

### 7.4 Regression tests

`backend/rag/retrieval/test_hybrid_weights.py`:

1. `sparse_weight=0` → sparse never called, `["dense"]`, all docs `DENSE`.
2. `dense_weight=0` → dense never called, `["sparse"]`, sparse docs returned.
3. both active with overlap → `["dense","sparse"]`, overlap marked `HYBRID`.
4. both zero → no calls, no documents, no methods.

All 4 pass.

---

## 8. Production Corpus Status (RESTORED 2026-12-05)

- `backend/rag` now contains the recovered `chroma.sqlite3`, two UUID segment directories, `bm25_corpus.json`, and `ingest_manifest.json`.
- The default `CHROMA_PERSIST_DIRECTORY` is `backend/rag`.
- Default collection name is `rehlai_knowledge`.
- Verified count: **263** documents; manifest: **263** entries; stored dimension: **1024**.
- A default-path `rag_tool` call for `رشحلي أهم الأماكن السياحية في القاهرة.` returned **7** documents with `["dense", "sparse"]`.
- The pre-promotion empty store was backed up to `backend/rag_chroma_backup_20261205-082727`.
- The original source store at `D:\Egypt-AI-Tourism-Guide\data\chroma` was not modified; its hashes were identical before and after the copy.

The corpus is now restored locally. It has not yet been deployed to a staging or production environment, and the live PostgreSQL schema remains pre-migration. Those are separate deployment gates.

---

## 9. What Was Not Measured

- Precision, recall, MRR, nDCG, or answer faithfulness on the full 28-place dataset.
- Retrieval quality for English queries at scale.
- Behaviour of the production collection's actual chunk count and embedding dimensions.
- Arabic BM25 performance on the full corpus (only the fixture corpus was exercised).
- Live retrieval through the running FastAPI app (blocked by PostgreSQL checkpointer).

The evaluation harness `backend/rag/eval/compare.py` is ready to produce dense-vs-hybrid metrics, but it refuses the production collection and was only dry-run (35 queries reported, no model loaded, no store opened).

---

## 10. Recommendations

1. **Ingest an approved corpus** into a temporary collection, run the 35-query evaluation, record precision/recall/MRR/nDCG, and compare dense vs hybrid.
2. **Keep `temperature=0.0`** for all routing/classification calls; use non-zero temperature only for prose generation.
3. **Keep the hybrid-weight honesty fix**; never report a retriever that contributed zero weight.
4. **Add an explicit empty-corpus response** so users get "knowledge base not yet available" rather than a generic failure or an ungrounded answer.
5. **Verify Arabic BM25** against the real corpus before relying on hybrid retrieval.
6. **Promote only after approval**; do not write the production collection during evaluation.

---

## 11. Conclusion

The RAG pipeline is functionally correct and its Arabic lifecycle is proven end to end against real routing, real embeddings, real Chroma code, and a temporary corpus. Two real defects (non-deterministic routing and misleading hybrid provenance) were fixed and regression-tested.

**RAG code verdict: PASS.**
**Local corpus verdict: RESTORED and verified (263 documents; 31/31 place queries at top-5).**
**Staging/production RAG readiness: NOT READY** until the restored corpus is deployed and the PostgreSQL migrations/import are completed.
