# UpscaleAI

[![UpscaleAI CI](https://github.com/byart0/UpscaleAI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/byart0/UpscaleAI/actions/workflows/ci.yml)

## Project Overview

UpscaleAI is a locally runnable, AI-powered image upscaling application. It accepts an image in a browser, creates an asynchronous job, and uses the PULSE Fast 2× model to double the input image's width and height.

The application runs as a set of local Docker services. Images are processed by the project's own backend and are not sent to a third-party inference API. Job-specific tokens protect status and download requests, while uploaded and generated files are temporary. This is a privacy-focused architecture, not a formal security or privacy certification.

## Key Features

- JPEG and PNG upload validation, including file content and image dimensions.
- AI-powered 2× image upscaling with CPU inference.
- Asynchronous job processing and browser status polling.
- Cancellation for queued or processing jobs.
- Per-job access token authorization for status, cancellation, and downloads.
- Automatic file expiration and cleanup.
- Redis-backed upload rate limiting and global job admission control.

## Technology Stack

| Area             | Technologies                                                                                             |
| ---------------- | -------------------------------------------------------------------------------------------------------- |
| Frontend         | Vanilla JavaScript ES modules, Vite 6.4.6, ESLint 10.16.0, Prettier 3.10.2                               |
| Backend          | Python 3.12, Django 5.2.12, Django REST Framework 3.16.1, Gunicorn 23.0.0                                |
| Database         | PostgreSQL 16 (`postgres:16` Docker image)                                                               |
| Broker and cache | Redis server 7 (`redis:7-alpine`); Python Redis client 7.4.0                                             |
| Background jobs  | Celery 5.6.3                                                                                             |
| Image inference  | ONNX Runtime 1.23.2 CPU provider, NumPy 2.2.6, Pillow 11.0.0                                             |
| Containers       | Docker and Docker Compose                                                                                |
| Tests and CI     | Node.js 22 custom test harness (built-in assertions), Django tests, Ruff, GitHub Actions on Ubuntu 24.04 |

The versions above come from the dependency manifests and CI/runtime configuration; PostgreSQL and Redis Docker tags specify major versions, not pinned patch releases.

## System Architecture

```mermaid
flowchart LR
    Browser["Browser"]
    Vite["Vite frontend<br/>Vanilla JavaScript"]

    subgraph Compose["Docker Compose — 6 services"]
        Backend["Backend service<br/>Gunicorn: 2 workers × 2 threads<br/>Django REST API"]
        subgraph AppNetwork["app-network — internal"]
            PostgreSQL[("PostgreSQL 16<br/>Persistent job metadata")]
            Redis[("Redis 7<br/>Broker · task results · cache")]
            Processing["Celery processing worker<br/>Concurrency: 3"]
            Cleanup["Celery cleanup worker<br/>Concurrency: 1"]
            Beat["Celery Beat<br/>Periodic scheduler"]
        end
        Media[("Shared media storage<br/>./media bind mount")]
        subgraph Inference["Inference components inside processing worker"]
            ONNX["ONNX Runtime<br/>CPUExecutionProvider"]
            PULSE["PULSE Fast 2× ONNX model"]
        end
    end

    Browser -->|loads UI| Vite
    Vite -->|HTTP via host-published 127.0.0.1:8000| Backend
    Backend -->|job metadata| PostgreSQL
    Backend -->|enqueue image task; cache and admission control| Redis
    Backend -->|save uploaded image| Media
    Redis -->|processing queue| Processing
    Beat -->|enqueue periodic maintenance tasks| Redis
    Redis -->|cleanup queue| Cleanup
    Processing -->|load and run model| ONNX
    ONNX -->|executes| PULSE
    Processing -->|update job state| PostgreSQL
    Processing -->|read input; write result| Media
    Cleanup -->|read and update metadata| PostgreSQL
    Cleanup -->|delete expired files| Media
```

The frontend runs outside Docker Compose. The backend is published only on host loopback at `127.0.0.1:8000` and joins both Docker networks: the internal `app-network` and the bridge `api-network`. PostgreSQL, Redis, both Celery workers, and Celery Beat join only `app-network`; PostgreSQL and Redis have no host-published ports. The backend, processing worker, and cleanup worker share the `./media` bind mount. ONNX Runtime and the PULSE model are application components in the processing worker, not separate Compose services.

The Compose stack has **6 services**, **2 dedicated task queues** (`processing` and `cleanup`), and **2 Celery worker instances**. Their configured concurrency is **3 processing slots** and **1 cleanup slot**—**4 execution slots total**, of which 3 are for image processing. Celery also defines a default queue for unrouted tasks. These configuration values are not benchmarked performance or concurrent-user capacity.

## Image Processing Workflow

1. The browser checks the selected file's extension, MIME type, header, size, and dimensions, then submits it as multipart data.
2. The API enforces the upload throttle and reserves global job capacity. It validates the image again, checks its content against the declared type, and strips image metadata before storing it.
3. Django creates the job and file records, saves the temporary input, and publishes a task to Redis for the Celery processing queue.
4. A processing worker verifies the model checksum, runs CPU inference, validates that the output is exactly 2× in each dimension, removes output metadata, and saves the temporary result.
5. The browser polls job status using the job's access token. A queued or processing job can be cancelled using the same token.
6. Once completed, the browser downloads the result through the protected API endpoint. The token is sent in an HTTP header, not a URL.
7. Results expire after the configured retention period. Celery Beat schedules expiry checks and cleanup; the cleanup worker removes expired files and eligible job metadata.

## AI Model

UpscaleAI uses `2x_pulse_fast.onnx` from [Phips/PULSE](https://huggingface.co/Phips/PULSE). Its documented input is a dynamic-size RGB `float32` tensor in `[0, 1]`, shaped `[1, 3, H, W]`; the 2× model returns `[1, 3, 2H, 2W]`. The upstream model card describes PULSE Fast as a compact convolutional model with a fixed Magic Kernel Sharp 2013 (MKS2013) base and PixelShuffle upscaling. This project runs it with ONNX Runtime's CPU execution provider.

The model and upstream code/weights are MIT-licensed. Attribution, the model license copy, and the MKS2013 reference are documented in [`backend/models/pulse/ATTRIBUTION.md`](backend/models/pulse/ATTRIBUTION.md) and [`backend/models/pulse/LICENSE`](backend/models/pulse/LICENSE). The upstream model card identifies Phips / Philip Hofmann and contributors and states that released weights were trained on CC0/public-domain images. See the [official model card](https://huggingface.co/Phips/PULSE) for the upstream details.

The ONNX binary is excluded from Git to keep a generated/third-party model artifact out of source history. The backend verifies its SHA-256 before loading it. Download the official model file from PowerShell before building:

```powershell
New-Item -ItemType Directory -Force backend\models\pulse | Out-Null
Invoke-WebRequest `
  -Uri "https://huggingface.co/Phips/PULSE/resolve/main/onnx/2x_pulse_fast.onnx?download=true" `
  -OutFile "backend\models\pulse\2x_pulse_fast.onnx"
$expected = "66c8905a7671901623a1f74333a259c39e4b6238069b1fc2c64036672d8421fc"
$actual = (Get-FileHash backend\models\pulse\2x_pulse_fast.onnx -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected) { throw "PULSE model checksum mismatch." }
```

The file is ignored by Git but included in the backend Docker build context. Do not commit the model.

## Security and Privacy

- The API checks allowed extensions and MIME types against detected JPEG/PNG content, validates images with Pillow, and treats decompression-bomb warnings as errors.
- Uploads are limited by file size, request-body size, and per-side model dimensions. Upload metadata is stripped before storage.
- Job access tokens are returned at creation and required in the `X-Job-Access-Token` header for status, cancellation, and download. The backend compares tokens in constant time; tokens are not accepted in query strings.
- Redis backs the per-IP upload throttle and global admission control. When capacity cannot be safely verified, the API rejects the upload rather than bypassing those controls.
- Temporary input and output files are removed by normal processing or expiration cleanup.
- The backend image runs as UID/GID `10001:10001`. Application containers use a read-only root filesystem, bounded `tmpfs` for temporary files, dropped Linux capabilities, `no-new-privileges`, and PID limits.
- PostgreSQL and Redis are on an internal Compose network; passwords and Django settings are supplied through environment variables. Local `.env` files are ignored by Git and excluded from the Docker build context.
- CI verifies that environment and media files are absent from the built image. Repository/history secret scanning was performed during final verification within its documented scope; the workflow does not currently run a history-wide secret scanner automatically.

## System Limits

These are configured application limits, **not measured user capacity or performance guarantees**.

| Limit                            |                        Configured value |
| -------------------------------- | --------------------------------------: |
| Maximum uploaded file            |                                   5 MiB |
| Maximum request body             |  5.25 MiB, including multipart overhead |
| Maximum input dimensions         | 512 × 512 pixels (each side is checked) |
| Upscaling factor                 |                                      2× |
| Completed-result retention       |                              10 minutes |
| Upload rate                      |                     10 requests/hour/IP |
| Global active/queued job limit   |                                       6 |
| Processing worker concurrency    |                                       3 |
| Cleanup worker concurrency       |                                       1 |
| ONNX intra-op / inter-op threads |                                   1 / 1 |
| Queue start timeout              |                             180 seconds |
| Maximum output file              |                                  50 MiB |

The Compose backend healthcheck uses a 3-second HTTP request timeout and a 10-second Docker probe timeout. A larger timeout does not imply higher processing capacity.

## Getting Started

### Prerequisites

- Windows 10/11 with Docker Desktop using its WSL 2 backend.
- Git.
- Node.js 22 with npm.
- Python 3 available for generating local secrets and checking the model hash; Python is not required to run the backend in Docker.

### Clone and configure

```powershell
git clone https://github.com/byart0/UpscaleAI.git
Set-Location UpscaleAI
Copy-Item backend\.env.example backend\.env
```

Edit `backend\.env` locally. Replace every placeholder with unique values; do not commit this file. Generate random hexadecimal values locally (run separately for the Django secret, database password, and Redis password):

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Use a Django secret of at least 50 characters, a database password of at least 16 characters, and a Redis password of at least 24 characters. Keep the Redis password as hexadecimal so it can safely be embedded in the Compose Redis URLs. Set the example's `REDIS_URL` password to the same Redis password if you use that URL outside Compose; Compose supplies its own service hostnames and authenticated Redis URLs to containers.

### Install the model and start the backend

Download and verify the ONNX file using the PowerShell commands in [AI Model](#ai-model). Then build and start the local backend stack:

```powershell
docker compose --env-file backend\.env -f backend\docker-compose.yml --project-directory backend build
docker compose --env-file backend\.env -f backend\docker-compose.yml --project-directory backend up -d
docker compose --env-file backend\.env -f backend\docker-compose.yml --project-directory backend exec backend python manage.py migrate --noinput
docker compose --env-file backend\.env -f backend\docker-compose.yml --project-directory backend exec backend python manage.py register_pulse_model
```

The stack starts PostgreSQL, Redis, Gunicorn, the processing and cleanup workers, and Celery Beat. The migration and model-registration commands prepare the database for uploads.

### Start the frontend

In a second PowerShell window:

```powershell
Set-Location UpscaleAI\frontend
npm ci
npm run dev
```

Open the Vite URL shown in the terminal (normally `http://localhost:5173`). The backend health endpoint is `http://127.0.0.1:8000/api/health/`.

To stop the local stack without removing named data volumes:

```powershell
docker compose --env-file backend\.env -f backend\docker-compose.yml --project-directory backend down
```

Do not add `-v` when stopping an installation whose database data should be preserved.

## API Endpoints

Job-specific operations use the `X-Job-Access-Token` request header. The token is returned only when a job is created.

| Method | Endpoint                   | Purpose                             | Token required |
| ------ | -------------------------- | ----------------------------------- | -------------- |
| `GET`  | `/api/health/`             | Health probe                        | No             |
| `POST` | `/api/jobs/`               | Upload an image and create a job    | No             |
| `GET`  | `/api/jobs/{id}/`          | Read job status and result metadata | Yes            |
| `POST` | `/api/jobs/{id}/cancel/`   | Cancel a queued or processing job   | Yes            |
| `GET`  | `/api/jobs/{id}/download/` | Download a completed image          | Yes            |

## Testing and Continuous Integration

GitHub Actions runs the workflow in [`.github/workflows/ci.yml`](.github/workflows/ci.yml) on pushes and pull requests to `main`. It installs frontend dependencies with `npm ci`, then runs ESLint, Prettier checks, frontend tests, and a Vite production build. The backend job runs Ruff lint and formatting checks and Django tests using PostgreSQL 16 and Redis 7.

A separate Docker verification job builds the backend image, checks the runtime UID/GID, and verifies that environment and media files are excluded. It starts disposable PostgreSQL and Redis services, waits for readiness, applies migrations, starts the backend, checks HTTP health, and runs database and Redis smoke tests. An `always()` cleanup step removes those CI containers, its temporary network, and health-check output.

The latest successful run was [GitHub Actions run #10](https://github.com/byart0/UpscaleAI/actions/runs/48011086658), completed on 2026-12-08 at 07:30:42 UTC for commit [`06c98f8b1f6fc50f2c2241ac9b57fca87b34c12b`](https://github.com/byart0/UpscaleAI/commit/06c98f8b1f6fc50f2c2241ac9b57fca87b34c12b). It passed with **72 backend tests and 28 frontend tests (100 total)**. The Docker verification job also passed its image build, non-root and sensitive-file checks, PostgreSQL/Redis readiness, migrations, backend HTTP health check, database/cache smoke tests, and CI resource cleanup. CI does not perform real ONNX inference.

Run frontend checks locally:

```powershell
Set-Location frontend
npm ci
npm run lint
npm run format:check
npm test
npm run build
```

For backend tests and Ruff commands, see [`backend/README.md`](backend/README.md). Backend tests should use the documented isolated test configuration and disposable services, not a live application's database or Redis.

## Known Limitations

### Local Testing Environment Constraints

The current project scope provides CPU-only ONNX inference through `CPUExecutionProvider`; GPU acceleration is not implemented. Single-image PNG and JPG inference tests succeeded locally. CI validates automated tests, service startup, and smoke checks, but does not run ONNX inference. Comprehensive concurrency and load testing was deferred because of limited local hardware resources and intermittent Docker Desktop healthcheck timeouts, despite the approved timeout increase from 5 to 10 seconds. The timeouts' exact cause and long-term healthcheck stability remain unverified.

Configured worker concurrency and admission limits are not benchmarked concurrent-user capacity. No maximum concurrent-user capacity has been established.

- The application has not been publicly deployed. Any public deployment would require HTTPS/TLS and appropriately secured production infrastructure.

## License and Attribution

### UpscaleAI Project

**Proprietary — All Rights Reserved.** Copyright (c) 2026 Başak Yaralı.

The project is publicly available for portfolio and professional review purposes only. Unauthorized use, modification, redistribution, or commercial use of the proprietary project code is prohibited, subject to applicable law and GitHub's Terms of Service. Public availability does not grant general usage rights or an open-source license. See the root [`LICENSE`](LICENSE) for the full notice.

### Third-Party Components

The PULSE Fast 2× model and its upstream code/weights are separately licensed under MIT; the project notice does not restrict rights granted by that license. Model attribution and the model license copy are available in [`backend/models/pulse/ATTRIBUTION.md`](backend/models/pulse/ATTRIBUTION.md) and [`backend/models/pulse/LICENSE`](backend/models/pulse/LICENSE). Other third-party dependencies and components remain subject to their respective licenses; this project's copyright notice does not claim ownership of them.
