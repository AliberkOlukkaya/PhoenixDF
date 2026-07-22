# PhoenixDF

PhoenixDF is an AI-assisted learning workspace that turns PDF documents into structured
summaries, flashcards, quizzes, searchable analysis, and source-aware conversations.
It combines a Flask API and retrieval pipeline with a responsive Next.js interface.

> Portfolio project: the repository is designed to demonstrate full-stack development,
> practical RAG architecture, background document processing, and production-minded UX.

## Features

- Secure registration and session-based authentication with CSRF protection
- Asynchronous PDF extraction, chunking, embedding, and indexing
- Detailed, configurable document summaries
- Generated flashcards and multiple-choice quizzes
- Hybrid semantic and keyword retrieval with document-scoped citations
- General and document-aware AI chat sessions
- Learning profiles, study plans, analytics, and progress tracking
- Responsive light/dark interface with fixed navigation and AI workspace panels
- Graceful loading, empty, failure, and retry states

## Technology stack

| Area | Technologies |
| --- | --- |
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS, TanStack Query, Zustand |
| Backend | Python, Flask, SQLite, Gunicorn/Waitress |
| AI | OpenAI-compatible API, Sentence Transformers, FAISS, BM25 |
| Documents | pypdf, background processing, persisted vector indexes |
| Delivery | Docker, Docker Compose, environment-based configuration |

## Architecture

```text
Next.js UI
    │  session cookie + CSRF
    ▼
Flask REST API ─── SQLite
    │
    ├─ PDF processing → chunks → embeddings → FAISS/BM25 indexes
    └─ AI services → summaries, learning material, chat and RAG answers
```

Runtime data is kept outside source files under `data/` and can be relocated with
environment variables.

## Installation

### Requirements

- Python 3.12+
- Node.js 22+
- An OpenAI-compatible API key

### Backend

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe app.py
```

Update `.env` with a strong `SECRET_KEY`, your provider key, and the correct frontend
origin. On macOS/Linux, activate `.venv/bin/activate` and use `python app.py`.

### Frontend

```powershell
cd frontend
Copy-Item .env.example .env.local
npm install
npm run dev
```

Open `http://localhost:3000`. The Flask API runs on `http://127.0.0.1:5000` by default.

### Docker

```bash
docker compose up --build
```

The Compose configuration stores documents, indexes, logs, and SQLite data in the
`phoenixdf-data` volume.

## Configuration

All supported settings are documented in [.env.example](.env.example). Important
deployment values include:

- `SECRET_KEY`
- `OPENROUTER_API_KEY`
- `FRONTEND_ORIGIN`
- `SESSION_COOKIE_SECURE`
- `DATA_DIR`, `DATABASE_PATH`, `UPLOAD_DIR`, `INDEX_DIR`, and `LOG_DIR`

Never commit `.env`, runtime databases, uploaded documents, logs, or generated indexes.

## Quality checks

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
cd frontend
npm run lint
npm run typecheck
npm run build
```

## Screenshots

| Login | Dashboard |
| --- | --- |
| ![PhoenixDF login screen](docs/screenshots/login.png) | ![PhoenixDF dashboard](docs/screenshots/dashboard.png) |

| Summary | Analysis |
| --- | --- |
| ![AI-generated document summary](docs/screenshots/summary.png) | ![Document analysis workspace](docs/screenshots/analiz.png) |

| Flashcards | Quiz |
| --- | --- |
| ![Interactive flashcards](docs/screenshots/flashcard.png) | ![Multiple-choice quiz](docs/screenshots/quiz.png) |

## Production notes

- Use HTTPS and set `SESSION_COOKIE_SECURE=true`.
- Replace the in-process background executor with a durable Redis-backed queue before
  scaling to multiple backend workers.
- Back up `data/database` and `data/indexes` together.
- Serve the frontend and API behind a reverse proxy on trusted origins.

## Future improvements

- Durable distributed document job queue
- PostgreSQL and object storage adapters for horizontal scaling
- Browser-level end-to-end test coverage
- Automated release and container publishing workflow

These are roadmap items only; the current repository intentionally keeps deployment
simple for local and portfolio use.

## License

This project is available under the [MIT License](LICENSE).
