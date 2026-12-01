# UpscaleAI Frontend

UpscaleAI is a Vite-powered static web app for uploading photos to the Django API, tracking asynchronous Celery jobs, previewing the real 2× model output, and downloading results using the job access token.

## Features

- Image upload with drag-and-drop and file picker support
- Client-side validation for file type, file size, and image dimensions
- PULSE Fast 2× job creation using the stable `pulse-fast-2x` model slug
- Live job polling for queued, processing, completed, failed, cancelled, and expired states
- Job cancellation while processing
- A simple result preview and protected download when processing completes
- Token-protected result preview and download
- Responsive dark interface with accessible pointer lighting and reduced-motion support

## Tech Stack

- Vite 5
- Vanilla JavaScript modules
- CSS
- Node.js test runner script using `node:assert`

## Requirements

- Node.js 18 or newer
- npm
- Running UpscaleAI backend API, defaulting to `http://localhost:8000`

## Getting Started

Install dependencies:

```bash
npm install
```

Start the development server:

```bash
npm run dev
```

Open the app at:

```text
http://localhost:5173
```

## Available Scripts

```bash
npm run dev
```

Starts the Vite development server on `0.0.0.0:5173`.

```bash
npm run build
```

Builds the production bundle into `dist/`.

```bash
npm run preview
```

Serves the production build locally on `0.0.0.0:4173`.

```bash
npm test
```

Runs the frontend unit checks in `tests/run-tests.js`.

## Configuration

The frontend reads runtime configuration from `window` variables first, then from HTML meta tags, then falls back to defaults. Use the `LUMOSAI_*` globals and `lumosai-*` meta tags for new deployments. Existing `AQUAAI_*` globals and `aquaai-*` meta tags remain supported for backwards compatibility.

Default values:

```text
API base URL: http://localhost:8000
AI model slug: pulse-fast-2x
Maximum image dimensions: 512 x 512 pixels
Maximum file size: 5 MiB
```

The API base URL must be the page's HTTPS origin or one of the local Docker
API origins (`http://localhost:8000` and `http://127.0.0.1:8000`). This keeps
runtime configuration aligned with the restrictive `connect-src` policy in
`index.html`. For a separately hosted API, use a same-origin reverse proxy or
update both the URL allowlist in `src/config.js` and the CSP to the exact API
origin; do not use a wildcard `connect-src`.

The CSP blocks inline scripts, so prefer the meta tags below. If a global is
required, put it in a same-origin JavaScript file loaded before `src/main.js`:

```html
<script src="/runtime-config.js"></script>
```

Contents of `/runtime-config.js`:

```js
  window.LUMOSAI_API_BASE_URL = "http://localhost:8000";
  window.LUMOSAI_AI_MODEL_SLUG = "pulse-fast-2x";
  window.LUMOSAI_MAX_IMAGE_DIMENSION_PX = 512;
  window.LUMOSAI_MAX_FILE_SIZE_BYTES = 5242880;
```

Or configure with meta tags:

```html
<meta name="lumosai-api-base" content="http://localhost:8000">
<meta name="lumosai-ai-model-slug" content="pulse-fast-2x">
<meta name="lumosai-max-image-dimension-px" content="512">
<meta name="lumosai-max-file-size-bytes" content="5242880">
```

The related defaults live in `src/config.js`.

## Upload Rules

The frontend validates images before sending them to the backend:

- Allowed extensions: `.jpg`, `.jpeg`, `.png`
- Allowed MIME types: `image/jpeg`, `image/png`
- Maximum file size: 5 MB
- Maximum image dimensions: 512 x 512

The front end defaults match the backend defaults (`MAX_FILE_SIZE` and
`PULSE_MAX_INPUT_RESOLUTION`). If either backend setting is customized, set
the corresponding frontend runtime global or meta value to the same value.
The browser rejects images exceeding either dimension; it does not resize them.

Validation logic is implemented in `src/validation.js` and covered by `npm test`.

## Backend API Contract

The frontend expects the backend to expose these endpoints:

| Action | Method | Endpoint |
| --- | --- | --- |
| Create enhancement job | `POST` | `/api/jobs/` |
| Get job detail | `GET` | `/api/jobs/{id}/` |
| Cancel job | `POST` | `/api/jobs/{id}/cancel/` |
| Download result | `GET` | URL returned in `download_url` |

For status, cancellation, and result requests, the client sends the in-memory
job token using `X-Job-Access-Token`. The backend still accepts `?token=...`
for existing clients, but new integrations must not place access tokens in
URLs where browser history, referrers, or server access logs can expose them.

### Create Job Request

`POST /api/jobs/` uses `multipart/form-data` with these fields:

| Field | Required | Description |
| --- | --- | --- |
| `ai_model_slug` | Yes | Stable public model slug. Defaults to `pulse-fast-2x`. |
| `file` | Yes | Uploaded JPG, JPEG, or PNG image. |
| `parameters_json` | No | JSON string for optional model parameters. |

The backend continues to support `ai_model_id` for legacy clients, but new
clients should use `ai_model_slug` so configuration does not depend on
database-specific numeric IDs. The backend must have an active, public model
record with the configured slug.

### Create Job Response

The frontend expects a response that includes:

```json
{
  "id": 42,
  "status": "queued",
  "access_token": "token-value"
}
```

The `access_token` is stored only in browser memory for the current page
session. It is sent in the `X-Job-Access-Token` header only to the API's
status, cancellation, and protected download requests; it is not persisted in
local or session storage. The
protected output is fetched with that token and then previewed/downloaded from
a temporary browser object URL.

### Job Detail Response

The polling UI supports statuses such as:

```text
queued, processing, completed, failed, cancelled, expired
```

When a job is completed, the frontend expects `download_url` in the detail payload.
Transient status-check failures are retried with bounded backoff. If the retry
budget is exhausted, the user can manually resume polling without losing the
in-memory job ID or access token.

## Project Structure

```text
.
|-- index.html
|-- public/
|   |-- assets/
|-- src/
|   |-- api.js
|   |-- config.js
|   |-- file-selection.js
|   |-- job-poller.js
|   |-- main.js
|   |-- pointer-glow.js
|   |-- styles.css
|   |-- validation.js
|   |-- assets/
|-- tests/
|   |-- run-tests.js
|-- package.json
|-- vite.config.ts
```

## Deployment

Build the static app:

```bash
npm run build
```

Deploy the generated `dist/` directory to a static hosting provider. Configure
the API through the `lumosai-api-base` meta tag or a same-origin JavaScript
file. The API must be same-origin HTTPS unless the exact API origin is added to
both `src/config.js` and the CSP `connect-src` directive before building.

## Development Notes

- Keep backend and frontend upload constraints aligned.
- Keep the result access token out of persistent storage unless the backend contract changes.
- Add or update tests when changing validation rules or API URL handling.
- Pointer glow is limited to the hero and upload card, disabled on touch and for reduced-motion preferences, and never intercepts input.
