# RehlaAI — Egypt AI Tourism Guide 🇪🇬

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white)
![Groq](https://img.shields.io/badge/LLM-Groq-F55036?logo=groq&logoColor=white)

Full-stack AI tourism guide for Egypt, with a React frontend and FastAPI backend.

## Run locally

### Backend

```bash
python -m pip install -r backend/requirements.txt
python -m uvicorn main:app --app-dir backend --reload --port 8000
```

The API is available at `http://localhost:8000`.

Configure these in `backend/.env` using `backend/.env.example` as a template:

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY` | API key for LLM-backed planning. |
| `DATABASE_URL` | PostgreSQL connection string for the Supabase database. Stores chat records and LangGraph checkpoints. |
| `SUPABASE_URL` | Supabase project URL (`https://<project-ref>.supabase.co`), used by backend Auth and Storage operations. This is not a Postgres connection string. Required for auth token verification. |
| `SUPABASE_ANON_KEY` | Public Supabase key used by the backend to sign users in. |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only key used for account creation and privileged Storage operations. Never expose it to the frontend. |
| `SUPABASE_JWT_SECRET` | Optional. Needed only for projects using legacy HS256-signed tokens. Newer asymmetric signing keys are fetched from `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`. |
| `DOCS` | Public URL of the Supabase Storage bucket used for place documents. Required for document listing and uploads. |
| `CORS_ORIGINS` | Optional comma-separated list of allowed frontend origins. Defaults to `http://localhost:5173`. |

Keep all Supabase keys and `SUPABASE_JWT_SECRET` in the backend environment. The frontend talks to the backend API and does not need Supabase credentials.

### Authentication and roles

Every chat endpoint requires `Authorization: Bearer <Supabase access token>` (the `access_token` of the signed-in user's Supabase session).

- The token is verified against Supabase Auth: signature, expiry, issuer (`<SUPABASE_URL>/auth/v1`), audience (`authenticated`), a user id in `sub`, and Supabase's `role` claim `authenticated`. Missing or invalid tokens get **401**.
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

### Admin place API

Both endpoints require an access token whose verified `app_metadata.role` is `admin`. Create a place with `POST /admin/places` using a JSON request body. Upload one or more PDFs separately with `POST /admin/places/{place_id}/documents` using multipart form data and repeated `files` fields. The upload endpoint stores each PDF in Supabase Storage, indexes it, and appends its filename to the place's `documents` field. Omit closed weekdays from `opening_hours`.

Example `place_data` value:

```json
{
  "name": "Cairo Tower",
  "description": "Observation tower overlooking Cairo.",
  "city": "Cairo",
  "address": "Zamalek, Cairo",
  "category": {"main": "Entertainment", "subcategories": ["Landmark", "Observation Deck"]},
  "latitude": 30.0454,
  "longitude": 31.2247,
  "ticket_price": {"egyptian_adult": {"amount": 100, "currency": "EGP"}},
  "opening_hours": {"monday": {"open": "09:00", "close": "17:00"}},
  "is_active": true,
  "average_visit": 60
}
```

Place creation does not upload documents. For a document upload, the place's filenames are committed only after every supplied PDF has uploaded and indexed. On failure, the API rolls back the database transaction and attempts to remove completed uploads and index entries.

### Database migration (chat ownership)

The project has no migration tool; chat tables live in the Supabase database behind `DATABASE_URL`. Apply `backend/migrations/001_chat_thread_owner.sql` once in the Supabase SQL editor (or with `psql "$DATABASE_URL" -f backend/migrations/001_chat_thread_owner.sql`). It is idempotent and:

- adds a nullable `chat_threads.owner_id uuid` (the Supabase `auth.users.id` of the owner);
- adds the index `ix_chat_threads_owner_updated (owner_id, updated_at)`.

Existing chats keep `owner_id = NULL`: they are preserved but no user can see or continue them. Assign an owner only from a trustworthy mapping (`UPDATE chat_threads SET owner_id = '<user-uuid>' WHERE thread_id = '<chat-id>';`).

The script also contains a commented, recommended step that enables Row Level Security on the chat tables so the browser's Supabase keys can't read them through the Data API. Review it before running.

### Frontend

```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

The example leaves `VITE_API_URL` empty so Vite proxies API requests to `http://localhost:8000` during development. Set it to the backend's base URL when the frontend and API are deployed separately. Open `http://localhost:5173`.
