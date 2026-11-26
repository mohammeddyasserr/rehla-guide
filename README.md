# Rehla Guide

Full-stack travel planning application with a React frontend and FastAPI backend.

## Run locally

### Backend

```bash
python -m pip install -r backend/requirements.txt
python -m uvicorn main:app --app-dir backend --reload --port 8000
```

The API is available at `http://localhost:8000`.

Configure these in the backend environment (`backend/.env`, see `backend/.env.example`) before starting the API:

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY` | LLM access. |
| `DATABASE_URL` | PostgreSQL connection string (Supabase database). Stores chat records **and** is used by the LangGraph checkpointer. |
| `SUPABASE_PROJECT_URL` | Supabase **project URL** (`https://<project-ref>.supabase.co`) used to verify Auth access tokens. Not a Postgres connection string. Required: the API refuses to start without it. |
| `SUPABASE_JWT_SECRET` | Optional. Only for projects that still sign tokens with the legacy shared JWT secret (HS256). Projects using asymmetric JWT signing keys (default for new projects) don't need it; keys are fetched from `<SUPABASE_PROJECT_URL>/auth/v1/.well-known/jwks.json`. |
| `SUPABASE_URL` | Supabase project URL used by knowledge-base document uploads (`rag/ingestion`). |

Never put a Supabase service-role key or `SUPABASE_JWT_SECRET` in frontend code or `VITE_*` variables. The frontend only needs the project URL and the public anon key to sign users in.

### Authentication and roles

Every chat endpoint requires `Authorization: Bearer <Supabase access token>` (the `access_token` of the signed-in user's Supabase session).

- The token is verified against Supabase Auth: signature, expiry, issuer (`<SUPABASE_PROJECT_URL>/auth/v1`), audience (`authenticated`), a user id in `sub`, and Supabase's `role` claim `authenticated`. Missing or invalid tokens get **401**.
- Access also requires the **application role `user`**, read only from the verified `app_metadata.role` claim. Accounts without it get **403**. `user_metadata` (editable by the user), request fields, and Supabase's built-in `role` claim (always `authenticated` for signed-in users) are never used as the application role.

Required Supabase configuration: `app_metadata` can only be written with the service role / admin API, so assign the role server-side. In the Supabase SQL editor:

```sql
-- Grant the chat role to an existing account
UPDATE auth.users
SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || '{"role": "user"}'::jsonb
WHERE id = '<user-uuid>';

-- Optional: give every new sign-up the "user" role
CREATE OR REPLACE FUNCTION public.assign_default_app_role()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  NEW.raw_app_meta_data := COALESCE(NEW.raw_app_meta_data, '{}'::jsonb) || '{"role": "user"}'::jsonb;
  RETURN NEW;
END;
$$;

CREATE TRIGGER assign_default_app_role
BEFORE INSERT ON auth.users
FOR EACH ROW EXECUTE FUNCTION public.assign_default_app_role();
```

The role is embedded in the access token when it is issued, so role changes apply after the user's session refreshes (at most one access-token lifetime).

### Chat API

All endpoints need a valid token and the `user` application role. Chats belong to the user who created them; another user's chat, or a chat that doesn't exist, returns **404**.

- `POST /chats` starts a chat or continues one when `chat_id` is provided. Request body: `{"message": "...", "chat_id": null}`. A new chat is owned by the authenticated user and gets a server-generated `chat_id` (returned in the response). When continuing, ownership is checked before the assistant runs.
- `GET /chats` lists the authenticated user's chats, most recently updated first: `chat_id`, `created_at`, `updated_at`, `last_message_role`, and `last_message_preview` (first 200 characters). Optional `limit`: default 20, max 100.
- `GET /chats/{chat_id}/messages` returns the chat's persisted user and assistant messages in chronological order. The optional `limit` returns the most recent messages; default 100, max 500.

The owner is always taken from the verified token, never from the request.

### Database migration (chat ownership)

The project has no migration tool; chat tables live in the Supabase database behind `DATABASE_URL`. Apply `backend/migrations/001_chat_thread_owner.sql` once in the Supabase SQL editor (or with `psql "$DATABASE_URL" -f backend/migrations/001_chat_thread_owner.sql`). It is idempotent and:

- adds a nullable `chat_threads.owner_id uuid` (the Supabase `auth.users.id` of the owner);
- adds the index `ix_chat_threads_owner_updated (owner_id, updated_at)`.

Existing chats keep `owner_id = NULL`: they are preserved but no user can see or continue them. Assign an owner only from a trustworthy mapping (`UPDATE chat_threads SET owner_id = '<user-uuid>' WHERE thread_id = '<chat-id>';`).

The script also contains a commented, recommended step that enables Row Level Security on the chat tables so the browser's Supabase keys can't read them through the Data API. Review it before running.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.
