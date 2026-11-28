-- 001: chat thread ownership (Supabase Auth)
--
-- The project has no migration tool; chat tables were created directly in
-- the Supabase database used by DATABASE_URL. Run this once in the Supabase
-- SQL editor (or psql against DATABASE_URL). It is safe to re-run.
--
-- Existing threads keep owner_id = NULL. They are preserved (no data is
-- dropped or reassigned) but the API never returns them to any user, because
-- every chat query filters on owner_id = <verified user id>. Assign owners
-- later only from a trustworthy mapping, e.g.:
--   UPDATE chat_threads SET owner_id = '<auth.users.id>' WHERE thread_id = '<id>';

BEGIN;

ALTER TABLE chat_threads
    ADD COLUMN IF NOT EXISTS owner_id uuid NULL;

COMMENT ON COLUMN chat_threads.owner_id IS
    'Supabase auth.users.id of the owner; NULL = legacy thread with no known owner (inaccessible via the API).';

-- Lists a user''s chats by most recent activity; also serves ownership lookups.
CREATE INDEX IF NOT EXISTS ix_chat_threads_owner_updated
    ON chat_threads (owner_id, updated_at);

COMMIT;

-- Recommended (review first): these tables live in the Supabase database, so
-- if they are in the exposed `public` schema, the Data API (anon/authenticated
-- keys from the browser) can read them unless Row Level Security is enabled.
-- The backend connects with DATABASE_URL as the table owner, which bypasses
-- RLS, so enabling it without policies blocks direct browser access while the
-- API keeps working. Confirm DATABASE_URL uses the owner role before running.
--
-- ALTER TABLE chat_threads ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE chat_messages ENABLE ROW LEVEL SECURITY;
