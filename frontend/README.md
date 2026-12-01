# AquaAI Frontend

AquaAI Frontend is a Vite-powered static web app for enhancing underwater photographs with an AI backend. It provides a polished upload flow, client-side image validation, job status polling, cancellation, before/after preview, and secure token-based download handling.

## Features

- Underwater image upload with drag-and-drop and file picker support
- Client-side validation for file type, file size, and image dimensions
- AI enhancement job creation through the AquaAI backend API
- Live job polling for queued, processing, completed, failed, cancelled, and expired states
- Job cancellation while processing
- Interactive before/after comparison slider
- Token-aware result download URL generation
- Bundled visual assets served through Vite

## Tech Stack

- Vite 5
- Vanilla JavaScript modules
- CSS
- Node.js test runner script using `node:assert`

## Requirements

- Node.js 18 or newer
- npm
- Running AquaAI backend API, defaulting to `http://localhost:8000`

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

The frontend reads runtime configuration from `window` variables first, then from HTML meta tags, then falls back to defaults.

Default values:

```text
API base URL: http://localhost:8000
AI model id: 1
```

Configure with globals before `src/main.js` is loaded:

```html
<script>
  window.AQUAAI_API_BASE_URL = "http://localhost:8000";
  window.AQUAAI_AI_MODEL_ID = 1;
</script>
```

Or configure with meta tags:

```html
<meta name="aquaai-api-base" content="http://localhost:8000">
<meta name="aquaai-ai-model-id" content="1">
```

The related defaults live in `src/config.js`.

## Upload Rules

The frontend validates images before sending them to the backend:

- Allowed extensions: `.jpg`, `.jpeg`, `.png`
- Allowed MIME types: `image/jpeg`, `image/png`
- Maximum file size: 5 MB
- Maximum image dimensions: 1024 x 1024

Validation logic is implemented in `src/validation.js` and covered by `npm test`.

## Backend API Contract

The frontend expects the backend to expose these endpoints:

| Action | Method | Endpoint |
| --- | --- | --- |
| Create enhancement job | `POST` | `/api/jobs/` |
| Get job detail | `GET` | `/api/jobs/{id}/?token=...` |
| Cancel job | `POST` | `/api/jobs/{id}/cancel/?token=...` |
| Download result | `GET` | URL returned in `download_url`, with `?token=...` appended by the frontend |

### Create Job Request

`POST /api/jobs/` uses `multipart/form-data` with these fields:

| Field | Required | Description |
| --- | --- | --- |
| `ai_model_id` | Yes | AI model id. Defaults to `1`. |
| `file` | Yes | Uploaded underwater image. |
| `parameters_json` | No | JSON string for optional model parameters. |

### Create Job Response

The frontend expects a response that includes:

```json
{
  "id": 42,
  "status": "queued",
  "access_token": "token-value"
}
```

The `access_token` is stored only in browser memory for the current session.

### Job Detail Response

The polling UI supports statuses such as:

```text
queued, processing, completed, failed, cancelled, expired
```

When a job is completed, the frontend expects `download_url` in the detail payload.

## Project Structure

```text
.
|-- index.html
|-- public/
|   |-- assets/
|-- src/
|   |-- api.js
|   |-- config.js
|   |-- main.js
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

Deploy the generated `dist/` directory to any static hosting provider. Make sure the deployed page configures the correct backend API base URL through the `window.AQUAAI_API_BASE_URL` global or the `aquaai-api-base` meta tag.

## Development Notes

- Keep backend and frontend upload constraints aligned.
- Keep the result access token out of persistent storage unless the backend contract changes.
- Add or update tests when changing validation rules or API URL handling.
- Supplied image assets are imported through Vite from `src/assets/` and mirrored under `public/assets/` for source/derived asset organization.
