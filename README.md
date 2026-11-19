# Rehla Guide

Full-stack travel planning application with a React frontend and FastAPI backend.

## Run locally

### Backend

```bash
python -m pip install -r backend/requirements.txt
python -m uvicorn backend.main:app --reload --port 8000
```

The API is available at `http://localhost:8000/api`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.