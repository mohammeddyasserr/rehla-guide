-- 005: Editorial importance for places
--
-- Additive, idempotent migration. It does NOT run automatically: this project
-- has no migration tool, so apply it manually to an explicitly confirmed
-- database first:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f 005_place_importance.sql
--
-- importance is 1 (minor) to 5 (must see); must_see marks an unmissable place.
-- Existing rows stay NULL, which the planner reads from
-- data/place_importance.json (default importance 3). The seed script
-- scripts/seed_place_importance.py copies the file values into these columns
-- with verified=false; an administrator may override them afterwards.

BEGIN;

ALTER TABLE places
    ADD COLUMN IF NOT EXISTS importance integer,
    ADD COLUMN IF NOT EXISTS must_see boolean;

ALTER TABLE places
    DROP CONSTRAINT IF EXISTS ck_places_importance_range;
ALTER TABLE places
    ADD CONSTRAINT ck_places_importance_range
    CHECK (importance IS NULL OR (importance >= 1 AND importance <= 5));

COMMIT;
