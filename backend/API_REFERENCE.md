# API Reference

## Health Check

### GET /api/health/

Check if the API is running.

**Response:** `200 OK`
```json
{
  "status": "ok"
}
```

## Jobs

### GET /api/jobs/

Public job listing is disabled.

**Response:** `405 Method Not Allowed`

### POST /api/jobs/

Create a new job with file upload. This is the only response that returns `access_token`; the frontend must store it for status, cancel, and download requests.

**Request Headers:**
```text
Content-Type: multipart/form-data
```

**Request Body:**
```text
ai_model_id: 1
file: <PNG or JPEG binary>
parameters_json: {"param1": "value1"} optional
```

**Response:** `201 Created`
```json
{
  "id": 1,
  "status": "queued",
  "access_token": "token-from-create-response",
  "expires_at": "2026-05-08T10:15:00Z",
  "status_url": "/api/jobs/1/?token=token-from-create-response",
  "created_at": "2026-05-08T10:05:00Z"
}
```

### GET /api/jobs/{job_id}/?token={access_token}

Get job details. The token is required as a query parameter and comes from the original `POST /api/jobs/` response.

**Response:** `200 OK`
```json
{
  "id": 1,
  "ai_model": 1,
  "ai_model_name": "Image Enhancement",
  "status": "completed",
  "input_filename": "uploads/abc123.png",
  "output_filename": "outputs/abc123_enhanced.png",
  "display_output_name": "abc123_enhanced.png",
  "parameters_json": {},
  "error_message": null,
  "queue_name": "processing",
  "processing_time_ms": 5234,
  "started_at": "2026-05-08T10:05:10Z",
  "completed_at": "2026-05-08T10:05:15Z",
  "finished_at": null,
  "expires_at": "2026-05-08T10:15:00Z",
  "download_url": "/api/jobs/1/download/",
  "created_at": "2026-05-08T10:05:00Z",
  "updated_at": "2026-05-08T10:05:15Z"
}
```

**Download URL token handling:** `download_url` is intentionally tokenless. Do not expect the GET job-detail response to embed the token. The frontend must append the token it saved from the create response:

```text
GET /api/jobs/1/download/?token=token-from-create-response
```

### POST /api/jobs/{job_id}/cancel/?token={access_token}

Cancel a queued or processing job.

**Response:** `200 OK`
```json
{
  "message": "Job cancelled successfully.",
  "job": {
    "id": 1,
    "status": "cancelled",
    "error_message": "Job cancelled by user",
    "download_url": null
  }
}
```

### GET /api/jobs/{job_id}/download/?token={access_token}

Download the completed output image. The token is required and must be appended by the frontend.

**Response:** `200 OK`

Binary image response with `Content-Disposition: attachment`.

## Errors

- `400 Bad Request` - Invalid input, wrong state, or unsupported file type.
- `403 Forbidden` - Missing or invalid access token.
- `404 Not Found` - Job or output file not found.
- `405 Method Not Allowed` - Unsupported method, including `GET /api/jobs/`.
- `410 Gone` - Result expired.
- `429 Too Many Requests` - Upload rate limit exceeded.

## File Upload Constraints

- Max upload size is configured by `MAX_FILE_SIZE`.
- Allowed types: `image/jpeg`, `image/png`.
- Anonymous uploads are rate limited by `RATE_LIMIT_UPLOADS`.
- Upload throttling uses the Django cache backend. Production must use a shared cache such as Redis so counters are shared across Django/Gunicorn workers and containers.

## Production Cache For Rate Limiting

`LocMemCache` is only per Python process. In multi-worker production, each Gunicorn worker or container would keep its own throttle counters, so users could exceed the intended upload rate by spreading requests across workers.

Use Redis-backed cache for production:

```python
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.getenv("REDIS_CACHE_URL", "redis://localhost:6379/2"),
        "KEY_PREFIX": os.getenv("CACHE_KEY_PREFIX", "aghapp"),
        "TIMEOUT": 300,
    }
}
```

Environment:

```text
REDIS_CACHE_URL=redis://redis:6379/2
CACHE_KEY_PREFIX=aghapp
CACHE_DEFAULT_TIMEOUT=300
```
