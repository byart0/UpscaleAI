# UpscaleAI

UpscaleAI is a single repository for the asynchronous image-processing backend and web frontend.

## Repository layout

- `backend/` — Django REST API, PostgreSQL, Redis, Celery workers, and Docker Compose configuration.
- `frontend/` — web application and its tests/build tooling.

## Local development

Keep local credentials in `backend/.env` and `frontend/.env`; use the checked-in `.env.example` files as templates. The backend ONNX model, media uploads, database files, and generated assets are local runtime data and are intentionally excluded from Git.

Run the backend tests with the isolated SQLite and in-memory-cache settings. The upload-throttle concurrency test also requires a disposable Redis service; point its Redis URLs at that test service, never at the running application's Redis:

```powershell
cd backend
python manage.py test --settings=config.settings.test
```

Run the frontend checks:

```powershell
cd frontend
npm ci
npm test
npm run build
```

## Docker Compose

From the repository root, validate the Compose configuration without starting services:

```powershell
docker compose --env-file backend/.env -f backend/docker-compose.yml config
```

Compose paths are resolved relative to `backend/docker-compose.yml`. The existing deployment uses named PostgreSQL and Redis volumes; retain those volumes when operating an existing installation. Do not use `docker compose down -v`.

The local model file is expected at `backend/models/pulse/2x_pulse_fast.onnx` and is ignored by the current working tree. The preserved backend history contains a previously committed copy of this 615 KB model; keeping the original history means that historical object remains reachable. Keep the local model in place when building or running the backend.
