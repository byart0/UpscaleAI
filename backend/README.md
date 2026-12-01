# UpscaleAI Backend

Django REST API for an asynchronous AI photo-upscaling workflow. The backend accepts image uploads, creates processing jobs, dispatches work to Celery workers, stores temporary outputs, and exposes token-protected status/download endpoints for the frontend.

The UpscaleAI frontend is maintained in a separate repository.

## What It Does

- Accepts JPEG/PNG uploads through a REST API.
- Validates image type, size, resolution, and output safety limits.
- Creates a private job access token for each upload.
- Upscales images asynchronously with the PULSE Fast 2x ONNX model through ONNX Runtime CPU.
- Preserves the input aspect ratio and returns images at exactly twice the width and height.
- Rejects inputs with either dimension greater than `PULSE_MAX_INPUT_RESOLUTION` (512 pixels by default); it does not silently resize.
- Uses three processing workers by default and one ONNX intra-op and inter-op thread each.
- Verifies the bundled model against its expected SHA-256 checksum before loading it.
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
- ONNX Runtime CPU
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
|-- docker-compose.yml       Local multi-service stack
|-- models/pulse/            PULSE Fast 2x ONNX model and license notices
|-- Dockerfile               Backend image
|-- manage.py
`-- requirements.txt
```

## Local Setup

### 1. Configure Environment

Copy `.env.example` to `.env`. Generate three independent values locally and
replace the placeholders: `SECRET_KEY` must be at least 50 characters;
`DB_PASSWORD` must be at least 16 characters; and `REDIS_PASSWORD` must be at
least 24 characters. Use hexadecimal output for Redis credentials to avoid
URL-escaping issues.
The example's localhost database and Redis URLs are for running Django outside
Docker; the Redis URL password must match `REDIS_PASSWORD`. Compose overrides
these connection URLs to use the private service network.

```env
DJANGO_SETTINGS_MODULE=config.settings.base
DEBUG=False
SECRET_KEY=<unique-secret-of-at-least-50-characters>
DB_NAME=upscaleai_db
DB_USER=postgres
DB_PASSWORD=<unique-database-password>
REDIS_PASSWORD=<unique-redis-password>
CACHE_KEY_PREFIX=upscaleai
PULSE_MODEL_PATH=models/pulse/2x_pulse_fast.onnx
PULSE_MAX_INPUT_RESOLUTION=512
PULSE_INTRA_OP_NUM_THREADS=1
PULSE_INTER_OP_NUM_THREADS=1
GLOBAL_ACTIVE_JOB_LIMIT=6
CELERY_PROCESSING_WORKER_CONCURRENCY=3
```

Docker Compose passes authenticated Redis URLs to the application. PostgreSQL
and Redis are not published on host ports; only the API is available on
`127.0.0.1:8000`. Keep the same database credentials for an existing Docker
database volume: changing `POSTGRES_PASSWORD` in `.env` does not rotate the
password stored inside an already initialized volume.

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

Docker Compose starts PostgreSQL, authenticated Redis, a non-root Gunicorn API,
the Celery workers, and Celery Beat. Application containers use a read-only
root filesystem and a Docker-managed media volume.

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
docker compose exec backend python manage.py register_pulse_model
docker compose exec backend python manage.py createsuperuser
```

`register_pulse_model` is a repeatable, migration-free management command. It
creates or activates the public `PULSE Fast 2x` record with stable slug
`pulse-fast-2x`; clients should select it by slug instead of a database ID.
When an existing PULSE record has a different slug, preserve and promote that
same record with `python manage.py register_pulse_model --source-slug <current-slug>`.
The command refuses to overwrite a record with the stable slug if it belongs
to an incompatible task type.

## Workers

Run these in separate terminals when working without Docker:

```bash
celery -A config worker -Q processing -c 3 --prefetch-multiplier=1 -l info
celery -A config worker -Q cleanup -c 1 --prefetch-multiplier=1 -l info
celery -A config beat -l info
```

Queues:

| Queue | Purpose |
| --- | --- |
| `processing` | Image enhancement jobs |
| `cleanup` | Expiration, file cleanup, and periodic anonymous queue metrics |

Celery Beat collects queue metrics every 60 seconds. Each snapshot reports
current queued/processing counts and aggregates for the preceding 60 minutes.
The cleanup worker task performs a single read-only database aggregate query,
checks the legacy default broker queue for unrouted tasks, writes the snapshot
to the cleanup worker log, and does not persist snapshots or Celery task results.
If the legacy queue contains tasks, the task logs a warning on each collection.
Queue metadata on newly created image jobs identifies the `processing` queue.

## API Overview

Base path:

```text
/api/
```

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health/` | Health check |
| `POST` | `/api/jobs/` | Create an image processing job |
| `GET` | `/api/jobs/{id}/` | Get private job status (token header required) |
| `POST` | `/api/jobs/{id}/cancel/` | Cancel a queued or processing job (token header required) |
| `GET` | `/api/jobs/{id}/download/` | Download completed output (token header required) |

There is no public job listing endpoint. Job detail, cancel, and download
requests require the `access_token` returned by the create-job response in the
`X-Job-Access-Token` header. Tokens in query strings are rejected. Uploads are
limited to 10 requests per hour per source IP and a global admission limit of
six active or queued jobs. Excess global workload gets HTTP 503 with
`Retry-After`; rejected uploads create no job or stored file.

### Create a Job

```bash
curl -X POST http://localhost:8000/api/jobs/ \
  -F "ai_model_slug=pulse-fast-2x" \
  -F "file=@example.png" \
  -F 'parameters_json={"scale":2}'
```

The legacy `ai_model_id` upload field is still accepted for existing clients,
but the stable slug is preferred for new integrations.

Example response:

```json
{
  "id": 1,
  "status": "queued",
  "access_token": "job-specific-token",
  "expires_at": "2026-06-28T11:53:00Z",
  "status_url": "/api/jobs/1/",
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
5. The worker passes the image to the PULSE processor using ONNX Runtime's CPU execution provider.
6. The processor validates the exact 2x output dimensions; the result is then validated, size-limited, and saved as an output file.
7. The job becomes `completed` only after successful model inference and output validation.
8. A queued job must start within `JOB_QUEUE_TIMEOUT_SECONDS` (default `180` seconds). Once processing starts, that queue deadline no longer applies.
9. After successful processing, the output remains available for `JOB_EXPIRATION_MINUTES` (default `10` minutes) from `completed_at`; cleanup removes expired outputs and files for failed or cancelled jobs after processing has stopped.
10. Processing tasks use late acknowledgement and are requeued if a worker process is lost. An atomic queued-to-processing transition prevents duplicate inference; jobs left processing after a crash are marked failed after the hard task timeout plus recovery grace, rather than automatically retried.

## Main Environment Variables

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Django secret key |
| `DEBUG` | Development debug mode |
| `ALLOWED_HOSTS` | Comma-separated allowed hosts |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | PostgreSQL connection |
| `REDIS_URL` | Redis URL for Celery broker/result backend |
| `REDIS_CACHE_URL` | Redis cache used for throttling |
| `CORS_ALLOWED_ORIGINS` | Allowed frontend origins |
| `CSRF_TRUSTED_ORIGINS` | Trusted frontend origins |
| `GLOBAL_ACTIVE_JOB_LIMIT` | Maximum active and queued jobs shared across all clients (default `6`) |
| `GLOBAL_ADMISSION_UPLOAD_LEASE_SECONDS` | Recovery lease for upload and queued reservations (default `300` seconds) |
| `JOB_METADATA_RETENTION_DAYS` | Minimum terminal-record retention after file cleanup (default `30` days) |
| `MAX_REQUEST_BODY_BYTES` | Maximum request body size, including multipart overhead |
| `REDIS_PASSWORD` | Required Redis authentication secret for Docker Compose |
| `RATE_LIMIT_UPLOADS` | Anonymous upload throttle, for example `10/hour` |
| `MAX_FILE_SIZE` | Maximum upload size in bytes |
| `MAX_RESOLUTION` | General image validation width/height limit |
| `PULSE_MODEL_PATH` | Path to the bundled PULSE Fast 2x ONNX model |
| `PULSE_MAX_INPUT_RESOLUTION` | Maximum input width or height for PULSE (default `512`) |
| `PULSE_INTRA_OP_NUM_THREADS` | ONNX Runtime intra-op CPU threads (default `1`) |
| `PULSE_INTER_OP_NUM_THREADS` | ONNX Runtime inter-op CPU threads (default `1`) |
| `CELERY_PROCESSING_WORKER_CONCURRENCY` | Processing queue concurrency (Docker Compose default `3`) |
| `CELERY_WORKER_PREFETCH_MULTIPLIER` | Celery worker prefetch multiplier (default `1`) |
| `JOB_QUEUE_TIMEOUT_SECONDS` | Maximum time a queued job may wait before processing starts (default `180`) |
| `JOB_EXPIRATION_MINUTES` | Download lifetime after successful completion (default `10`) |

## Model and Attribution

This application bundles `2x_pulse_fast.onnx` from [Phips/PULSE](https://huggingface.co/Phips/PULSE), used under the MIT License. The original license and required attribution are in [`models/pulse/LICENSE`](models/pulse/LICENSE) and [`models/pulse/ATTRIBUTION.md`](models/pulse/ATTRIBUTION.md). The model was benchmarked using Python 3.12 and ONNX Runtime CPU; image quality is intended for light, clean 2x upscaling rather than heavy restoration.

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

## License

Proprietary. All rights reserved.
