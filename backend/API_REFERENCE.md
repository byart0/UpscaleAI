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

Create a new job with file upload. This is the only response that returns `access_token`; the client must keep it in memory and send it in the `X-Job-Access-Token` header for status, cancel, and download requests. Do not put the token in URLs.

**Request Headers:**
```text
Content-Type: multipart/form-data
```

**Request Body:**
```text
ai_model_slug: pulse-fast-2x
file: <PNG or JPEG binary>
parameters_json: {"param1": "value1"} optional
```

Use the stable slug to select a model independently of database-specific IDs.
The legacy `ai_model_id` field remains supported for existing clients; provide
exactly one of `ai_model_slug` or `ai_model_id`.

**Response:** `201 Created`
```json
{
  "id": 1,
  "status": "queued",
  "access_token": "token-from-create-response",
  "expires_at": "2026-05-08T10:08:00Z",
  "status_url": "/api/jobs/1/",
  "created_at": "2026-05-08T10:05:00Z"
}
```

While a job is queued, `expires_at` is its 3-minute queue deadline. Processing
must start before that deadline. If processing starts in time, the queue
deadline no longer applies; after successful completion, `expires_at` is reset
to 10 minutes after `completed_at`.

### GET /api/jobs/{job_id}/

Get job details. The token from the original `POST /api/jobs/` response is required in this header:

```text
X-Job-Access-Token: token-from-create-response
```

Access tokens are accepted only in `X-Job-Access-Token`. Tokens in query
strings are rejected because URLs can be written to browser history, referrer
data, and server access logs. Missing and invalid tokens return the same
not-found response as an unknown job ID.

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
  "finished_at": "2026-05-08T10:05:15Z",
  "expires_at": "2026-05-08T10:15:15Z",
  "download_url": "/api/jobs/1/download/",
  "created_at": "2026-05-08T10:05:00Z",
  "updated_at": "2026-05-08T10:05:15Z"
}
```

**Download URL token handling:** `download_url` is intentionally tokenless. Do not expect the GET job-detail response to embed the token. Send the token in the `X-Job-Access-Token` request header:

```text
GET /api/jobs/1/download/
X-Job-Access-Token: token-from-create-response
```

### POST /api/jobs/{job_id}/cancel/

Cancel a queued or processing job. Send the `X-Job-Access-Token` header.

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

### GET /api/jobs/{job_id}/download/

Download the completed output image. The token is required in the `X-Job-Access-Token` header.

**Response:** `200 OK`

Binary image response with `Content-Disposition: attachment`.

## Errors

- `400 Bad Request` - Invalid input, wrong state, or unsupported file type.
- `404 Not Found` - Unknown job, missing/invalid token, or output file not found.
- `405 Method Not Allowed` - Unsupported method, including `GET /api/jobs/`.
- `410 Gone` - Result expired.
- `429 Too Many Requests` - Upload rate limit exceeded.
- `503 Service Unavailable` - Global active-job capacity or Redis admission is unavailable. A `Retry-After` header provides retry guidance.

## File Upload Constraints

- Max upload size is configured by `MAX_FILE_SIZE`.
- Total request size, including multipart overhead, is bounded by `MAX_REQUEST_BODY_BYTES`.
- Allowed types: `image/jpeg`, `image/png`.
- Anonymous uploads are rate limited by `RATE_LIMIT_UPLOADS`.
- A Redis-backed atomic admission limit defaults to six total queued and processing jobs, allowing up to three workers plus a small queue. Capacity is shared across IP addresses and returns `503` rather than accepting unlimited jobs.
- Status, cancellation, and download endpoints also have configurable per-IP request limits. The default status allowance is high enough for the frontend's 2.5-second polling.

## Shared Rate Limiting and Admission

The Docker configuration uses authenticated Redis for shared DRF throttle
counters and global job reservations. Admission fails closed if Redis or the
database cannot verify capacity. The global limit is reconciled against
current database jobs to recover reservations after Redis restarts.
