-- 000: read-only preflight checks for 002/003
--
-- This file performs NO writes, NO DDL, and NO migration. It only reports the
-- current target identity, schema shape, and data risks so an operator can
-- decide whether 002 and 003 are safe to apply to a verified staging database.
--
-- Run with psql against the dedicated staging URL only:
--   psql "$env:REHLA_STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 \
--        -f backend/migrations/000_preflight_checks.sql
--
-- Stop if any output is unexpected. Do not continue to 002/003 without a
-- reviewed backup and explicit human approval.

\pset pager off
\echo '== Target identity (compare with the intended staging host/database) =='
SELECT
    current_database() AS database,
    current_user AS db_user,
    inet_server_addr() AS server_addr,
    inet_server_port() AS server_port,
    current_setting('server_version') AS server_version;

\echo '== Required tables =='
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_name IN ('places', 'chat_threads', 'chat_messages', 'ingestion_batches', 'ingestion_items')
ORDER BY table_name;

\echo '== places columns (type and nullability) =='
SELECT column_name, data_type, is_nullable, column_default
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'places'
ORDER BY ordinal_position;

\echo '== places row count =='
SELECT count(*) AS places FROM public.places;

\echo '== Existing constraints on places =='
SELECT conname, contype, convalidated
FROM pg_constraint
WHERE conrelid = 'public.places'::regclass
ORDER BY conname;

\echo '== Existing indexes on places =='
SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public' AND tablename = 'places'
ORDER BY indexname;

\echo '== Risk: duplicate non-null external_id (only checked if the column exists) =='
DO $$
DECLARE
    duplicate_groups bigint;
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'places'
          AND column_name = 'external_id'
    ) THEN
        EXECUTE '
            SELECT count(*) FROM (
                SELECT external_id
                FROM public.places
                WHERE external_id IS NOT NULL
                GROUP BY external_id
                HAVING count(*) > 1
            ) duplicates
        ' INTO duplicate_groups;
        RAISE NOTICE 'duplicate non-null external_id groups: %', duplicate_groups;
    ELSE
        RAISE NOTICE 'places.external_id does not exist yet (expected before 002)';
    END IF;
END $$;

\echo '== Risk: invalid coordinates (only checked if the columns exist) =='
DO $$
DECLARE
    bad_rows bigint;
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'places' AND column_name = 'latitude'
    ) AND EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'places' AND column_name = 'longitude'
    ) THEN
        EXECUTE '
            SELECT count(*) FROM public.places
            WHERE (latitude IS NOT NULL AND (latitude < -90 OR latitude > 90))
               OR (longitude IS NOT NULL AND (longitude < -180 OR longitude > 180))
        ' INTO bad_rows;
        RAISE NOTICE 'rows outside valid coordinate ranges: %', bad_rows;
    ELSE
        RAISE NOTICE 'coordinate columns are missing';
    END IF;
END $$;

\echo '== Current category storage types (002 assumes jsonb) =='
SELECT pg_typeof(category)::text AS category_type, count(*) AS rows
FROM public.places
GROUP BY 1
ORDER BY 2 DESC;

\echo '== Preflight complete: no writes were performed =='
