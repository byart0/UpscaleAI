import { API_BASE_URL, DEFAULT_AI_MODEL_ID } from './config.js';

function apiUrl(path) {
  return new URL(path, API_BASE_URL).toString();
}

async function parseJsonResponse(response) {
  const text = await response.text();
  let payload = {};
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch (_error) {
      payload = { error: text };
    }
  }

  if (!response.ok) {
    const message = payload.message || payload.error || payload.detail || 'The request failed.';
    throw new Error(message);
  }

  return payload;
}

export async function createJob({ file, aiModelId = DEFAULT_AI_MODEL_ID, parameters = {} }) {
  const formData = new FormData();
  formData.append('ai_model_id', String(aiModelId));
  formData.append('file', file);
  if (Object.keys(parameters).length) {
    formData.append('parameters_json', JSON.stringify(parameters));
  }

  const response = await fetch(apiUrl('/api/jobs/'), {
    method: 'POST',
    body: formData,
  });

  return parseJsonResponse(response);
}

export async function getJobDetail(jobId, token) {
  const response = await fetch(apiUrl(`/api/jobs/${jobId}/?token=${encodeURIComponent(token)}`));
  return parseJsonResponse(response);
}

export async function cancelJob(jobId, token) {
  const response = await fetch(apiUrl(`/api/jobs/${jobId}/cancel/?token=${encodeURIComponent(token)}`), {
    method: 'POST',
  });
  return parseJsonResponse(response);
}

export function buildDownloadUrl(downloadUrl, token) {
  const url = new URL(downloadUrl, API_BASE_URL);
  url.searchParams.set('token', token);
  return url.toString();
}
