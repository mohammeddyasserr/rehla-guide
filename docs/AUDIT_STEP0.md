# STEP 0 AUDIT — City/place hard-coding and slot state

## ≤25-line summary

1. City aliases are duplicated in 7 places: `collector/extraction.py`, `collector/agent.py`, `places/agent.py`, `revision/agent.py`, `i18n.py`, `tools/places_tools.py`, `rag/query_expansion.py`.
2. Known cities are derived from static tables, not the DB. The DB is only consulted by `places_tools._active_cities`.
3. `extraction.py` hard-codes 9 cities and only recognises country scope for Egypt/مصر.
4. `extraction.py` rebuilds `destination` from the current message only; `existing` is used only for a bare-city pending answer.
5. `orchestrator._normalize_decision` overwrites `destination` with the deterministic value when it is multi-city/country.
6. `collector._collector_agent` merges updates with `{**requirements, **updated}`, so any destination replaces the old one.
7. No ordered `cities` slot exists; `destination` is one comma-joined string.
8. Pending-answer resolution unions update dicts; a second destination can overwrite the first.
9. Revision re-runs stages but has no city-list merge logic.
10. Frontend only renders `trip_plan`; it does not store or overwrite slots.
11. `_CITY_ALIASES` in extraction: line 17; `_ARABIC_PLACES` in collector: line 186.
12. `_CITY_NAMES_AR` in places agent: line 94; `_ARABIC_CITIES` in revision: line 175.
13. `_ARABIC_CITY_NAMES` in i18n: line 629; `CITY_ALIASES` in places_tools: line 70.
14. RAG has its own `CITY_ALIASES`: `query_expansion.py:35`, copied into `relevance.py:54`.
15. The 80 km single-base constant is `itinerary_planning.py:17`; scheduler also uses `haversine <= 80` at `scheduler/agent.py:590`.
16. No `if city ==` rule exists today, but Cairo/Giza, Luxor/Aswan and “80 km keeps that pair together” are hard-coded comments/assumptions.
17. DB has 28 active places: Cairo 8, Luxor 5, Giza 4, Aswan 4, Alexandria 3, Siwa 1, Saint Catherine 1, Hurghada 1, Sharm El-Sheikh 1.
18. Per-city price/hours/duration/coords: Cairo 4/4/8/8; Luxor 4/4/5/5; Giza 4/4/4/4; Aswan 2/3/4/4; Alexandria 2/2/3/3.
19. Four cities have <2 places: Siwa, Saint Catherine, Hurghada, Sharm El-Sheikh (1 each).
20. Luxor places: Karnak, Colossi of Memnon, Luxor Temple, Valley of the Kings, Hatshepsut.
21. Aswan places: Abu Simbel, Philae, High Dam, Nubian Villages/Elephantine.
22. Day allocation is proportional (`allocate_days`), but the solver window ends at 24:00, has no lunch block, and only enforces one stop per day.
23. Budget converts per place via `calculate_place_cost`, then sums per-person × travelers; missing budget/currency/nationality still raises.
24. City labels are localised in four separate tables; a new DB city is invisible until code is edited.
25. Phase 1 target: one DB registry + merged ordered `cities`; scope/question/solver/activities stay untouched.

## 1. City/place names used in logic

| File:line | What is hard-coded |
|---|---|
| `backend/agent/agents/collector/extraction.py:17` | `_CITY_ALIASES` with 9 cities and Arabic/English spellings |
| `.../extraction.py:49` | `_COUNTRY_ALIASES = ("egypt", "مصر")` |
| `.../extraction.py:54` | `_COUNTRY_FALSE_FRIENDS` for Old/New Cairo |
| `.../extraction.py:195-225` | city canonicalisation and extraction loop over the static table |
| `.../extraction.py:244-254` | country scope over the static country aliases |
| `.../extraction.py:726-768` | destination is rebuilt from this message; no merge |
| `backend/agent/agents/collector/agent.py:186-209` | `_ARABIC_PLACES` display table |
| `.../collector/agent.py:340-360` | country defaults to `"Cairo"` in code |
| `backend/agent/agents/places/agent.py:94-109` | `_CITY_NAMES_AR` display table |
| `backend/agent/agents/places/agent.py:192` | Luxor/Aswan example in the spread-selection docstring |
| `backend/agent/agents/revision/agent.py:175-186` | `_ARABIC_CITIES` display table |
| `backend/agent/i18n.py:629-650` | `_ARABIC_CITY_NAMES` display table |
| `backend/agent/tools/places_tools.py:70-80` | `CITY_ALIASES` static alias table |
| `backend/agent/tools/places_tools.py:86-94` | `COUNTRY_ALIASES` static table |
| `backend/agent/tools/itinerary_planning.py:14-17` | `DEFAULT_CLUSTER_KM = 80.0` with Cairo/Giza comment |
| `backend/agent/agents/scheduler/agent.py:590` | `haversine_km(hotel, cluster.center) <= 80` |
| `backend/rag/query_expansion.py:35-51` | RAG `CITY_ALIASES` static table |
| `backend/rag/relevance.py:17,54-57` | copy of the RAG alias table |
| `frontend/src/UserWorkspace.jsx:448,570` | renders `trip_plan`; holds no slot state |

No literal `if city == "Luxor"` branch exists. The city-specific behaviour is
implicit in static alias/label tables, the 80 km pairing rule, and the
Cairo-as-country-base default.

## 2. How known cities are derived and where aliases live

- Production city resolution starts at `places_tools._active_cities`, which
  queries `places.city` from the DB, but every other route reads a static table.
- Extraction (planning intent) never queries the DB; it only sees
  `extraction._CITY_ALIASES`.
- Display Arabic names live in four separate dictionaries.
- RAG retrieval has another independent copy.
- Adding a DB city today makes `get_places(city=...)` work only if the name is
  already in the static alias table.

## 3. Where destination/cities can be overwritten

1. `extraction._parse_destination` + final block build a destination from the
   current message only.
2. `orchestrator._normalize_decision` (≈658-663) forces a deterministic
   multi-city/country destination over the model value.
3. `collector._collector_agent` merges `{**requirements, **updated}`; any
   destination update replaces the stored destination.
4. `_resolve_pending` unions update dictionaries; a destination in the pending
   answer can replace the stored destination.
5. RAG turns keep only `llm_updates`; they may still carry a destination.
6. Revision applies changed fields and snapshots the old plan; there is no
   ordered-list merge.
7. Session state persists the whole `trip_requirements` dict via the graph
   checkpointer; no separate slot model exists.
8. Frontend does not store slots; it only renders the returned plan.

## 4. DB statistics (active places)

| City | Places | With price | With hours | With duration | With coords |
|---|---:|---:|---:|---:|---:|
| Cairo | 8 | 4 | 4 | 8 | 8 |
| Luxor | 5 | 4 | 4 | 5 | 5 |
| Giza | 4 | 4 | 4 | 4 | 4 |
| Aswan | 4 | 2 | 3 | 4 | 4 |
| Alexandria | 3 | 2 | 2 | 3 | 3 |
| Siwa Oasis | 1 | 0 | 1 | 1 | 1 |
| Saint Catherine | 1 | 0 | 0 | 1 | 1 |
| Hurghada | 1 | 0 | 0 | 1 | 1 |
| Sharm El-Sheikh | 1 | 0 | 0 | 1 | 1 |
| **Total** | **28** | **16** | **18** | **28** | **28** |

Cities with fewer than 2 places: Siwa Oasis, Saint Catherine, Hurghada,
Sharm El-Sheikh.

Luxor places: Karnak Temple Complex; Colossi of Memnon; Luxor Temple; Valley of
the Kings; Temple of Hatshepsut (Deir el-Bahari).

Aswan places: Abu Simbel Temples; Philae Temple; Aswan High Dam; Nubian
Villages and Elephantine Island.

## 5. Solver, currency, and slots today

- `allocate_days` splits days proportionally to place counts.
- `solve_schedule` uses 08:00 start but a 24:00 end, no lunch block, and only
  forces one visit per day when places >= days.
- `solve_multi_city` groups cities by the 80 km constant and inserts an
  inter-city leg on the first day of the next base.
- `calculate_place_cost` converts each ticket and multiplies adult/child price
  by counts; `optimize_places` compares the summed group total to the budget.
- Budget, currency, and nationality are still mandatory in the budget agent,
  so an omitted budget currently cannot plan.
