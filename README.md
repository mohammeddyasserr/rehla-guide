# Rehla Guide

Full-stack travel planning application with a React frontend and FastAPI backend.

## Run locally

### Backend

```bash
python -m pip install -r backend/requirements.txt
python -m uvicorn main:app --app-dir backend --reload --port 8000
```

The API is available at `http://localhost:8000`.

Configure `GROQ_API_KEY`, `DATABASE_URL`, and `SUPABASE_URL` in the backend environment before starting the API. `DATABASE_URL` stores chat records; `SUPABASE_URL` is the PostgreSQL connection string used by the LangGraph checkpointer.

### Chat API

- `POST /chats` starts a chat or continues one when `chat_id` is provided. Request body: `{"message": "...", "chat_id": null}`. The response includes the generated `chat_id`.
- `GET /chats/{chat_id}/messages` returns persisted user and assistant messages. The optional `limit` query parameter defaults to 100 and is capped at 500.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.