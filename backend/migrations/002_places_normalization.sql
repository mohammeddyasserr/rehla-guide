-- 002: Places normalization for the tourism dataset
--
-- Additive, idempotent migration. It does NOT run automatically: this project
-- has no migration tool, so apply it manually to an explicitly confirmed
-- staging database first:
--
--   psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -f 002_places_normalization.sql
--
-- NEVER run this against production without a verified backup and approval.
--
-- Rollback: the new columns are additive; leaving them in place is safe. To
-- fully revert, drop the three indexes and the new columns *after* exporting
-- their data. Do not drop `metadata`/status columns while imported data still
-- depends on them.
--
-- This migration deliberately does not activate, delete, or rewrite any row.
-- Existing rows receive `external_id = 'legacy:<uuid>'` and default statuses.

BEGIN;

-- 1. Additive columns -------------------------------------------------------
ALTER TABLE places
    ADD COLUMN IF NOT EXISTS external_id text,
    ADD COLUMN IF NOT EXISTS name_ar text,
    ADD COLUMN IF NOT EXISTS description_ar text,
    ADD COLUMN IF NOT EXISTS metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS price_status text NOT NULL DEFAULT 'unknown',
    ADD COLUMN IF NOT EXISTS hours_status text NOT NULL DEFAULT 'unknown';

-- 2. Stable natural key for legacy rows ------------------------------------
UPDATE places
SET external_id = 'legacy:' || id::text
WHERE external_id IS NULL;

ALTER TABLE places
    ALTER COLUMN external_id SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_places_external_id
    ON places (external_id);

CREATE INDEX IF NOT EXISTS ix_places_active_city
    ON places (is_active, city);

-- Supports case-insensitive name lookup as bilingual matching is added.
CREATE INDEX IF NOT EXISTS ix_places_name_lower
    ON places (lower(name));

-- 3. Normalize legacy string categories to {main, subcategories} -----------
UPDATE places
SET category = jsonb_build_object(
        'main', category #>> '{}',
        'subcategories', '[]'::jsonb
    )
WHERE jsonb_typeof(category) = 'string';

UPDATE places
SET category = '{}'::jsonb
WHERE category IS NULL;

-- 4. Guard rails ------------------------------------------------------------
-- Constraints are added NOT VALID so a pre-existing bad row cannot block the
-- migration. New/updated rows are still checked immediately. Validate
-- explicitly later on staging once the data is reviewed:
--   ALTER TABLE places VALIDATE CONSTRAINT ck_places_price_status;
--   ALTER TABLE places VALIDATE CONSTRAINT ck_places_hours_status;
--   ALTER TABLE places VALIDATE CONSTRAINT ck_places_coordinates;
--   ALTER TABLE places VALIDATE CONSTRAINT ck_places_average_visit;
--   ALTER TABLE places VALIDATE CONSTRAINT ck_places_external_id_length;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_places_price_status'
          AND conrelid = 'places'::regclass
    ) THEN
        ALTER TABLE places
            ADD CONSTRAINT ck_places_price_status
            CHECK (price_status IN (
                'known', 'foreigner_only', 'free', 'free_unconfirmed',
                'unavailable', 'conflicting', 'unknown'
            )) NOT VALID;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_places_hours_status'
          AND conrelid = 'places'::regclass
    ) THEN
        ALTER TABLE places
            ADD CONSTRAINT ck_places_hours_status
            CHECK (hours_status IN (
                'parsed', 'derived', 'verified', 'conditional',
                'trip_based', 'conflicting', 'unknown'
            )) NOT VALID;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_places_coordinates'
          AND conrelid = 'places'::regclass
    ) THEN
        ALTER TABLE places
            ADD CONSTRAINT ck_places_coordinates
            CHECK (
                (latitude IS NULL OR (latitude >= -90 AND latitude <= 90))
                AND (longitude IS NULL OR (longitude >= -180 AND longitude <= 180))
            ) NOT VALID;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_places_average_visit'
          AND conrelid = 'places'::regclass
    ) THEN
        ALTER TABLE places
            ADD CONSTRAINT ck_places_average_visit
            CHECK (average_visit IS NULL OR average_visit > 0) NOT VALID;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_places_external_id_length'
          AND conrelid = 'places'::regclass
    ) THEN
        ALTER TABLE places
            ADD CONSTRAINT ck_places_external_id_length
            CHECK (char_length(external_id) BETWEEN 1 AND 128) NOT VALID;
    END IF;
END
$$;

COMMENT ON COLUMN places.external_id IS
    'Stable natural key from the source dataset; UUID id remains the internal PK.';
COMMENT ON COLUMN places.metadata IS
    'Provenance, raw source prices/hours, verification and quality labels.';
COMMENT ON COLUMN places.price_status IS
    'known|foreigner_only|free|free_unconfirmed|unavailable|conflicting|unknown';
COMMENT ON COLUMN places.hours_status IS
    'parsed|derived|verified|conditional|trip_based|conflicting|unknown';

COMMIT;
