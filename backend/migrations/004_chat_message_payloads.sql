-- Persist the structured parts of an assistant turn so a reload renders the
-- same plan, budget, warnings, sources and language that the live reply had.
ALTER TABLE chat_messages
    ADD COLUMN IF NOT EXISTS trip_plan JSONB,
    ADD COLUMN IF NOT EXISTS budget_summary JSONB,
    ADD COLUMN IF NOT EXISTS warnings JSONB,
    ADD COLUMN IF NOT EXISTS citations JSONB,
    ADD COLUMN IF NOT EXISTS response_language TEXT;
