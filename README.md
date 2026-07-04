# TaskFlow Backend

FastAPI backend for the TaskFlow app. It provides the REST API, authentication, PostgreSQL persistence, and Socket.IO realtime updates.

## Prerequisites

- Python 3.12+
- PostgreSQL
- A database created for TaskFlow

## Environment setup

This app reads its configuration from `backend/.env`.

1. Copy the example file:

```bash
cp .env.example .env
```

2. Update these variables before running the API:

- `APP_NAME`: FastAPI application name
- `ENVIRONMENT`: `development`, `test`, or `production`
- `API_PREFIX`: API route prefix
- `FRONTEND_URL`: allowed frontend origin for CORS
- `DATABASE_URL`: SQLAlchemy database connection string
- `SECRET_KEY`: signing key for access and refresh tokens
- `ACCESS_TOKEN_EXPIRE_MINUTES`: access token lifetime
- `REFRESH_TOKEN_EXPIRE_DAYS`: refresh token lifetime
- `ACCESS_TOKEN_AUDIENCE`: JWT audience for access tokens
- `REFRESH_TOKEN_AUDIENCE`: JWT audience for refresh tokens
- `PASSWORD_MIN_LENGTH`: minimum allowed password length
- `COOKIE_DOMAIN`: optional cookie domain, leave blank for local development
- `SECURE_COOKIES`: set to `true` in HTTPS environments
- `SOCKET_PATH`: Socket.IO path served by the backend

## Install dependencies

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Run migrations

```bash
.venv/bin/alembic upgrade head
```

Use `upgrade head` to apply the latest migration. If you only want to inspect the latest revision name, use:

```bash
.venv/bin/alembic heads
```

`alembic head` is not a valid Alembic subcommand.

## Seed demo data

```bash
.venv/bin/python scripts/seed.py
```

## Run the backend

```bash
.venv/bin/python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## Run tests

```bash
.venv/bin/pytest
```

## Key directories

- `app/api/`: route handlers and dependencies
- `app/core/`: settings and security helpers
- `app/db/`: database session and base metadata
- `app/models/`: SQLAlchemy models
- `app/services/`: realtime socket handling and service logic
- `alembic/`: schema migrations
- `tests/`: backend test coverage

## Notes

- Backend config is loaded from `backend/.env`, not from the repository root.
- URLs, token settings, cookie behavior, and socket path are all controlled through environment variables now.
