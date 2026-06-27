# AquaAI Frontend

Vite-based static frontend for the AquaAI backend.

## Run Locally

```bash
cd frontend
npm install
npm run dev
```

Open:

```text
http://localhost:5173
```

## Configuration

The frontend defaults to:

```text
API base: http://localhost:8000
AI model id: 1
```

Override before `src/main.js` loads:

```html
<script>
  window.AQUAAI_API_BASE_URL = "http://localhost:8000";
  window.AQUAAI_AI_MODEL_ID = 1;
</script>
```

or with meta tags:

```html
<meta name="aquaai-api-base" content="http://localhost:8000">
<meta name="aquaai-ai-model-id" content="1">
```

## Backend Contract

- Upload: `POST /api/jobs/`
- Multipart fields: `ai_model_id`, `file`, optional `parameters_json`
- Create response returns `access_token`; stored in memory only
- Detail: `GET /api/jobs/{id}/?token=...`
- Cancel: `POST /api/jobs/{id}/cancel/?token=...`
- Download URL from job detail is tokenless; frontend appends `?token=...`
