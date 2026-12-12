-- Base schema for a BRAND-NEW, EMPTY staging database only.
--
-- The production project was created by hand in Supabase, so there was no
-- checked-in base schema. This file reproduces the pre-002 `places` shape and
-- the chat tables so a new staging project can be brought up from scratch:
--
--   staging_base_schema.sql  ->  000_preflight_checks.sql
--   -> 001_chat_thread_owner.sql -> 002_places_normalization.sql
--   -> 003_continuous_ingestion.sql
--
-- It is idempotent and must never be run against production. It only creates
-- tables/indexes; it does not insert places or users.

BEGIN;

-- PostgreSQL 13+ provides gen_random_uuid() in core; no extension is needed.
-- (Supabase also provides it. Do not require pgcrypto, which some minimal
-- PostgreSQL builds do not ship.)

-- Pre-002 places table (matches the live production column list exactly).
CREATE TABLE IF NOT EXISTS places (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    description text,
    city text NOT NULL,
    address text,
    category jsonb DEFAULT '{}'::jsonb,
    latitude double precision,
    longitude double precision,
    ticket_price jsonb DEFAULT '{}'::jsonb,
    opening_hours jsonb DEFAULT '{}'::jsonb,
    is_active boolean DEFAULT true,
    average_visit integer DEFAULT 90,
    documents jsonb DEFAULT '[]'::jsonb
);

-- Chat threads/messages (owner_id comes from 001, included here because the
-- live schema already has it and 001 is idempotent).
CREATE TABLE IF NOT EXISTS chat_threads (
    thread_id uuid PRIMARY KEY,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    owner_id uuid NULL
);

-- Supabase projects already have auth.users. A minimal local staging database
-- may not, so add the ownership FK only when the Auth schema is present.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'auth' AND table_name = 'users'
    ) AND NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chat_threads_owner_id_fkey'
    ) THEN
        ALTER TABLE chat_threads
            ADD CONSTRAINT chat_threads_owner_id_fkey
            FOREIGN KEY (owner_id) REFERENCES auth.users(id) ON DELETE CASCADE;
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS ix_chat_threads_owner_updated
    ON chat_threads (owner_id, updated_at);

CREATE TABLE IF NOT EXISTS chat_messages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    thread_id uuid NOT NULL REFERENCES chat_threads(thread_id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('user', 'assistant')),
    content text NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_chat_messages_thread_created
    ON chat_messages (thread_id, created_at);

COMMIT;
