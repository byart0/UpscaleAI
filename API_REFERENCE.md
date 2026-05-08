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

List all jobs.

**Query Parameters:**
- `status` - Filter by job status (queued, processing, completed, failed, expired)
- `ai_model` - Filter by AI model ID

**Response:** `200 OK`
```json
[
  {
    "id": 1,
    "ai_model": 1,
    "ai_model_name": "Image Enhancement",
    "status": "queued",
    "input_filename": "uploads/abc123.png",
    "output_filename": null,
    "display_output_name": "abc123_enhanced.png",
    "parameters_json": {},
    "error_message": null,
    "queue_name": "default",
    "processing_time_ms": null,
    "started_at": null,
    "finished_at": null,
    "expires_at": "2026-05-08T10:15:00Z",
    "created_at": "2026-05-08T10:05:00Z",
    "updated_at": "2026-05-08T10:05:00Z"
  }
]
```

### POST /api/jobs/

Create a new job with file upload.

**Request Headers:**
```
Content-Type: multipart/form-data
```

**Request Body:**
```
ai_model_id: 1 (integer, required)
file: <binary file data> (required, max 5 MB)
parameters_json: {"param1": "value1"} (optional, JSON object)
```

**Response:** `201 Created`
```json
{
  "id": 1,
  "ai_model": 1,
  "ai_model_name": "Image Enhancement",
  "status": "queued",
  "input_filename": "uploads/abc123.png",
  "output_filename": null,
  "display_output_name": "abc123_enhanced.png",
  "parameters_json": {},
  "error_message": null,
  "queue_name": "default",
  "processing_time_ms": null,
  "started_at": null,
  "finished_at": null,
  "expires_at": "2026-05-08T10:15:00Z",
  "created_at": "2026-05-08T10:05:00Z",
  "updated_at": "2026-05-08T10:05:00Z"
}
```

**Errors:**
- `400 Bad Request` - Invalid input, file too large, or unsupported file type
- `500 Internal Server Error` - Server error

### GET /api/jobs/{job_id}/

Get job details.

**Path Parameters:**
- `job_id` - Job ID (integer, required)

**Response:** `200 OK`
```json
{
  "id": 1,
  "ai_model": 1,
  "ai_model_name": "Image Enhancement",
  "status": "completed",
  "input_filename": "uploads/abc123.png",
  "output_filename": "outputs/abc123_output.png",
  "display_output_name": "abc123_enhanced.png",
  "parameters_json": {},
  "error_message": null,
  "queue_name": "processing",
  "processing_time_ms": 5234,
  "started_at": "2026-05-08T10:05:10Z",
  "finished_at": "2026-05-08T10:05:15Z",
  "expires_at": "2026-05-08T10:15:00Z",
  "created_at": "2026-05-08T10:05:00Z",
  "updated_at": "2026-05-08T10:05:15Z"
}
```

**Errors:**
- `404 Not Found` - Job not found

### POST /api/jobs/{job_id}/cancel/

Cancel a queued or processing job.

**Path Parameters:**
- `job_id` - Job ID (integer, required)

**Response:** `200 OK`
```json
{
  "message": "Job cancelled successfully.",
  "job": {
    "id": 1,
    "ai_model": 1,
    "ai_model_name": "Image Enhancement",
    "status": "failed",
    "input_filename": "uploads/abc123.png",
    "output_filename": null,
    "display_output_name": "abc123_enhanced.png",
    "parameters_json": {},
    "error_message": "Job cancelled by user",
    "queue_name": "processing",
    "processing_time_ms": null,
    "started_at": null,
    "finished_at": "2026-05-08T10:05:20Z",
    "expires_at": "2026-05-08T10:15:00Z",
    "created_at": "2026-05-08T10:05:00Z",
    "updated_at": "2026-05-08T10:05:20Z"
  }
}
```

**Errors:**
- `400 Bad Request` - Job cannot be cancelled (wrong status)
- `404 Not Found` - Job not found

## Job Status Flow

```
QUEUED -> PROCESSING -> COMPLETED
         -> FAILED (on error)
         -> EXPIRED (if expires_at is reached)
```

## Error Response Format

All error responses follow this format:

```json
{
  "error": "Error message describing what went wrong",
  "detail": "Additional details if available"
}
```

## File Upload Constraints

- **Max Size:** 5 MB
- **Allowed Types:** `image/jpeg`, `image/png`
- **Content-Type:** Automatically detected from file extension

## Rate Limiting

No rate limiting configured yet. Should be added for production.

## Authentication

No authentication required. Should be added for production.

## CORS

CORS is enabled. Configure `CORS_ALLOWED_ORIGINS` in settings for production.
