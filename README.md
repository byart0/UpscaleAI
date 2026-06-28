# AghApp Backend

Django REST API for AghApp's asynchronous image-enhancement workflow. The backend accepts image uploads, creates processing jobs, dispatches work to Celery workers, talks to an external GPU service, stores temporary outputs, and exposes token-protected status/download endpoints for the frontend.

Frontend repository: https://github.com/byart0/AghApp-frontend

## What It Does

- Accepts JPEG/PNG uploads through a REST API.
- Validates image type, size, resolution, and output safety limits.
- Creates a private job access token for each upload.
- Processes jobs asynchronously with Celery and Redis.
- Sends images to a GPU inference service at `GPU_SERVICE_URL`.
- Stores output files temporarily under `media/outputs/`.
- Expires jobs and removes temporary files after the configured retention window.
- Keeps job metadata and metrics for admin/analysis use.

## Tech Stack

- Python 3.12 recommended
- Django 5.2
- Django REST Framework
- PostgreSQL 16
- Redis 7
- Celery
- Pillow
- Docker / Docker Compose

## Repository Structure

```text
backend/
|-- config/                  Django settings, URLs, Celery app
|-- jobs/                    Job API, models, serializers, workers, services
|-- jobs/management/         Cleanup management commands
|-- media/                   Local uploads and generated outputs
|-- API_REFERENCE.md         Detailed API notes
|-- WORKER_SETUP.md          Worker and queue details
|-- docker-compose.yml       Local multi-service stack
|-- Dockerfile               Backend image
|-- manage.py
|-- requirements.txt
`-- .env.example
```

## Local Setup

### 1. Create Environment File

```bash
cp .env.example .env
```

For local development, make sure these values point to your local services:

```env
DJANGO_SETTINGS_MODULE=config.settings.local
DEBUG=True
DB_NAME=aghapp_db
DB_USER=postgres
DB_PASSWORD=1234
DB_HOST=localhost
DB_PORT=5432
REDIS_URL=redis://localhost:6379/0
REDIS_CACHE_URL=redis://localhost:6379/2
GPU_SERVICE_URL=http://localhost:9000
```

### 2. Install Dependencies

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

On Windows PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Run Database Migrations

```bash
python manage.py migrate
python manage.py createsuperuser
```

### 4. Start the API

```bash
python manage.py runserver
```

The API will be available at:

```text
http://localhost:8000/
```

## Docker Setup

Docker Compose starts PostgreSQL, Redis, the Django backend, Celery workers, and Celery Beat.

```bash
docker compose up --build
```

Useful commands:

```bash
docker compose logs -f backend
docker compose logs -f celery-worker-processing
docker compose down
```

After the containers are running, apply migrations:

```bash
docker compose exec backend python manage.py migrate
docker compose exec backend python manage.py createsuperuser
```

## Workers

Run these in separate terminals when working without Docker:

```bash
celery -A config worker -Q default -c 4 -l info
celery -A config worker -Q processing -c 2 -l info
celery -A config worker -Q cleanup -c 1 -l info
celery -A config beat -l info
```

Queues:

| Queue | Purpose |
| --- | --- |
| `default` | General async work |
| `processing` | Image enhancement jobs |
| `cleanup` | Expiration and file cleanup |

## API Overview

Base path:

```text
/api/
```

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health/` | Health check |
| `POST` | `/api/jobs/` | Create an image processing job |
| `GET` | `/api/jobs/{id}/?token={access_token}` | Get private job status |
| `POST` | `/api/jobs/{id}/cancel/?token={access_token}` | Cancel a queued or processing job |
| `GET` | `/api/jobs/{id}/download/?token={access_token}` | Download completed output |

There is no public job listing endpoint. Job detail, cancel, and download requests require the `access_token` returned by the create-job response.

### Create a Job

```bash
curl -X POST http://localhost:8000/api/jobs/ \
  -F "ai_model_id=1" \
  -F "file=@example.png" \
  -F 'parameters_json={"scale":2}'
```

Example response:

```json
{
  "id": 1,
  "status": "queued",
  "access_token": "job-specific-token",
  "expires_at": "2026-06-28T12:00:00Z",
  "status_url": "/api/jobs/1/?token=job-specific-token",
  "failure": null,
  "created_at": "2026-06-28T11:50:00Z"
}
```

Store the token on the client. The token is intentionally not repeated in normal job status responses.

## Processing Flow

1. The frontend uploads an image to `POST /api/jobs/`.
2. The backend validates the image and strips metadata.
3. A `Job` and input `JobFile` are created.
4. Celery dispatches `jobs.tasks.process_job_task` to the `processing` queue.
5. The worker sends the image to `GPU_SERVICE_URL/process`.
6. The GPU result is validated and saved as an output file.
7. The job becomes `completed`, and the frontend can download it with the token.
8. Cleanup tasks expire old jobs and remove temporary files.

## Main Environment Variables

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Django secret key |
| `DEBUG` | Development debug mode |
| `ALLOWED_HOSTS` | Comma-separated allowed hosts |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | PostgreSQL connection |
| `REDIS_URL` | Redis URL for Celery broker/result backend |
| `REDIS_CACHE_URL` | Redis cache used for throttling |
| `GPU_SERVICE_URL` | External GPU service base URL |
| `GPU_SERVICE_TIMEOUT` | GPU request timeout in seconds |
| `CORS_ALLOWED_ORIGINS` | Allowed frontend origins |
| `CSRF_TRUSTED_ORIGINS` | Trusted frontend origins |
| `RATE_LIMIT_UPLOADS` | Anonymous upload throttle, for example `10/hour` |
| `MAX_FILE_SIZE` | Maximum upload size in bytes |
| `MAX_RESOLUTION` | Maximum image width/height |
| `JOB_EXPIRATION_MINUTES` | Temporary result lifetime |

See [.env.example](.env.example) for the full list.

## Admin

Create a superuser, then open:

```text
http://localhost:8000/admin/
```

The admin panel exposes jobs, uploaded/generated files, AI model definitions, statuses, timestamps, and processing metadata.

## Useful Commands

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py cleanup_expired_files
python manage.py test jobs
celery -A config inspect active
celery -A config inspect active_queues
```

## Related Docs

- [API_REFERENCE.md](API_REFERENCE.md)
- [WORKER_SETUP.md](WORKER_SETUP.md)
- [SECURITY_AUDIT.md](SECURITY_AUDIT.md)

## License

Proprietary. All rights reserved.
