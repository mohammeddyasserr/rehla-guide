# Data Completeness

Generated from the active places table on 2026-12-12 (importance/must-see columns added in the Part A fix round).

Unknown price or opening hours are shown as «غير متاح» in the plan and are
excluded from the confirmed total; they are never guessed. Seed rows are
`verified: false` and only carry facts that are certain (name, city, category,
approximate location).

| City | Places | With price | With hours | With duration | With coordinates | With sub-area | With importance | Must-see | Activities | Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Alexandria | 3 | 2 | 2 | 3 | 3 | 3 | 3 | 0 | 1 | 0 |
| Aswan | 4 | 2 | 3 | 4 | 4 | 4 | 4 | 2 | 3 | 0 |
| Cairo | 8 | 4 | 4 | 8 | 8 | 8 | 8 | 2 | 1 | 0 |
| Giza | 4 | 4 | 4 | 4 | 4 | 4 | 4 | 2 | 1 | 0 |
| Hurghada | 3 | 0 | 0 | 1 | 3 | 2 | 3 | 0 | 1 | 0 |
| Luxor | 5 | 4 | 4 | 5 | 5 | 5 | 5 | 4 | 3 | 0 |
| Saint Catherine | 3 | 0 | 0 | 1 | 3 | 2 | 2 | 1 | 1 | 0 |
| Sharm El-Sheikh | 3 | 0 | 0 | 1 | 3 | 3 | 2 | 0 | 1 | 0 |
| Siwa Oasis | 4 | 0 | 1 | 1 | 4 | 3 | 1 | 0 | 1 | 0 |
| **Total** | **37** | **16** | **18** | **28** | **37** | **34** | **32** | **11** | **13** | **0** |

## Notes

- `With price` counts places with at least one ticket amount; a place with
  an empty price object is not counted.
- `With hours` counts places with a non-empty opening-hours object.
- `With sub-area` uses `backend/data/place_areas.json` and the place metadata.
- `With importance` counts rows with a 1–5 editorial rank from
  `backend/data/place_importance.json` (migration `005_place_importance.sql`,
  seeded by `backend/scripts/seed_place_importance.py`). Five seed rows were
  skipped because no confident value was available; they remain unranked and
  are treated as importance 1 by the planner.
- `Must-see` counts rows whose `must_see` flag is true. It is seeded only from
  confident editorial values, and every row is still `verified: false`.
- `Verified` counts rows whose metadata flag is explicitly true; all rows
  remain false pending human review.
- **Fresh-database caveat (verified 2026-12-12):** migrations
  `staging_base_schema.sql` + `000`–`005` apply twice with no error, and the
  checked-in seed scripts produce 9 extra places (`siwa`/`saint_catherine`/
  `hurghada`/`sharm`), 5 importance values and 0 must-see flags. The 28 core
  places are **not** reproducible from the repo alone; they require the
  external `rehlaai_rag_data_enhanced.json` dataset through
  `python -m importers.run`. A brand-new database is therefore thin until that
  import runs. See `RUN.md` §5.

## What is still thin

Hurghada, Saint Catherine, Sharm El-Sheikh and Siwa Oasis have no known ticket
price and only one place with a stored visit duration. Multi-day plans for
those cities therefore produce one-visit days and explicit "did not fit"
notes. That is a data gap, not a planner defect; adding priced, timed places
(or reducing the requested days) is the fix.
