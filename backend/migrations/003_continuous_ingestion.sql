-- 003: Continuous dataset ingestion history, review, and sync tracking
--
-- Additive and non-destructive. This migration does not import, approve,
-- activate, or synchronize anything. Apply it to an explicitly verified,
-- isolated staging database only:
--
--   psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -f 003_continuous_ingestion.sql
--
-- Rollback (only after exporting review history):
--   DROP TABLE IF EXISTS ingestion_items;
--   DROP TABLE IF EXISTS ingestion_batches;
--
-- `places` is intentionally untouched by this migration.

BEGIN;

CREATE TABLE IF NOT EXISTS ingestion_batches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_name text NOT NULL,
    source_format text NOT NULL,
    source_sha256 text NOT NULL,
    batch_key text NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'previewed',
    sync_status text NOT NULL DEFAULT 'not_started',
    postgres_status text NOT NULL DEFAULT 'not_started',
    chroma_status text NOT NULL DEFAULT 'not_started',
    counts jsonb NOT NULL DEFAULT '{}'::jsonb,
    report jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    approved_by text,
    approved_at timestamptz,
    applied_at timestamptz,
    sync_error text,
    retry_count integer NOT NULL DEFAULT 0,
    CONSTRAINT ck_ingestion_batch_status CHECK (
        status IN ('previewed', 'pending_review', 'applied', 'rejected', 'failed')
    ),
    CONSTRAINT ck_ingestion_sync_status CHECK (
        sync_status IN ('not_started', 'pending', 'in_sync', 'failed', 'partial')
    )
);

CREATE INDEX IF NOT EXISTS ix_ingestion_batches_sha256
    ON ingestion_batches (source_sha256);
CREATE INDEX IF NOT EXISTS ix_ingestion_batches_status
    ON ingestion_batches (status);

CREATE TABLE IF NOT EXISTS ingestion_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL REFERENCES ingestion_batches(id) ON DELETE CASCADE,
    external_id text NOT NULL,
    name text,
    city text,
    action text NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    existing_place_id text,
    existing_external_id text,
    source_record_sha256 text,
    normalized jsonb NOT NULL DEFAULT '{}'::jsonb,
    changes jsonb NOT NULL DEFAULT '[]'::jsonb,
    conflicts jsonb NOT NULL DEFAULT '[]'::jsonb,
    warnings jsonb NOT NULL DEFAULT '[]'::jsonb,
    decision jsonb NOT NULL DEFAULT '{}'::jsonb,
    error text,
    manual_verified boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_ingestion_items_batch_external UNIQUE (batch_id, external_id),
    CONSTRAINT ck_ingestion_item_action CHECK (
        action IN ('create', 'update', 'unchanged', 'duplicate', 'conflict', 'rejected')
    ),
    CONSTRAINT ck_ingestion_item_status CHECK (
        status IN ('pending', 'applied', 'skipped', 'failed')
    )
);

CREATE INDEX IF NOT EXISTS ix_ingestion_items_batch_status
    ON ingestion_items (batch_id, status);

COMMENT ON TABLE ingestion_batches IS
    'One durable preview/approval history row per uploaded dataset content hash.';
COMMENT ON TABLE ingestion_items IS
    'Per-place review plan, conflicts, decisions, and apply status.';
COMMENT ON COLUMN ingestion_batches.chroma_status IS
    'Isolated development Chroma synchronization result; retryable without re-importing.';

COMMIT;
