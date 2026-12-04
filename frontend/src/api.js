import { API_BASE_URL, DEFAULT_AI_MODEL_SLUG, MAX_RESULT_SIZE_BYTES } from './config.js';

const API_TIMEOUT_MS = 15_000;
const UPLOAD_TIMEOUT_MS = 120_000;
const ERROR_BODY_MAX_BYTES = 16 * 1024;

function apiUrl(path) {
  return new URL(path, API_BASE_URL).toString();
}

function jobTokenHeaders(token) {
  return { 'X-Job-Access-Token': token };
}

export class ApiError extends Error {
  constructor(message, { status = 0, payload = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.payload = payload;
  }
}

async function fetchWithTimeout(url, options = {}, timeoutMs = API_TIMEOUT_MS) {
  const signal = AbortSignal.timeout(timeoutMs);
  try {
    return await fetch(url, { ...options, signal });
  } catch (error) {
    if (signal.aborted) {
      throw new ApiError('The request timed out. Please try again.', { status: 408 });
    }
    throw error;
  }
}

function messageFromValue(value) {
  if (typeof value === 'string' && value.trim()) return value.trim();
  if (Array.isArray(value)) {
    return value.map(messageFromValue).filter(Boolean).join(' ');
  }
  if (value && typeof value === 'object') {
    const preferred = value.message || value.detail || value.error;
    if (preferred) return messageFromValue(preferred);
    return Object.entries(value)
      .map(([field, messages]) => {
        const message = messageFromValue(messages);
        if (!message) return '';
        return field === 'non_field_errors' ? message : `${field}: ${message}`;
      })
      .filter(Boolean)
      .join(' ');
  }
  return '';
}

async function responseText(response, maximumBytes) {
  if (!response.body?.getReader) {
    return (await response.text()).slice(0, maximumBytes);
  }

  const reader = response.body.getReader();
  const chunks = [];
  let totalBytes = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    totalBytes += value.byteLength;
    if (totalBytes > maximumBytes) {
      await reader.cancel();
      throw new ApiError('The server response was too large to process.', {
        status: response.status,
      });
    }
    chunks.push(value);
  }
  const combined = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(combined);
}

async function responsePayload(response) {
  const text = await responseText(response, ERROR_BODY_MAX_BYTES);
  if (!text) return {};
  try {
    return JSON.parse(text);
  } catch {
    return { error: 'The server returned an invalid response.' };
  }
}

async function parseJsonResponse(response) {
  if (!response.ok) {
    if (response.status >= 500) {
      throw new ApiError('The service is temporarily unavailable. Please try again.', {
        status: response.status,
      });
    }
    const payload = await responsePayload(response);
    throw new ApiError(messageFromValue(payload) || 'The request failed.', {
      status: response.status,
      payload,
    });
  }

  const text = await responseText(response, ERROR_BODY_MAX_BYTES);
  try {
    return text ? JSON.parse(text) : {};
  } catch {
    throw new ApiError('The server returned an invalid response.', {
      status: response.status,
    });
  }
}

export async function createJob({ file, aiModelSlug = DEFAULT_AI_MODEL_SLUG, parameters = {} }) {
  const formData = new FormData();
  formData.append('ai_model_slug', aiModelSlug);
  formData.append('file', file);
  if (Object.keys(parameters).length) {
    formData.append('parameters_json', JSON.stringify(parameters));
  }

  const response = await fetchWithTimeout(
    apiUrl('/api/jobs/'),
    {
      method: 'POST',
      body: formData,
    },
    UPLOAD_TIMEOUT_MS,
  );

  return parseJsonResponse(response);
}

export async function getJobDetail(jobId, token) {
  const response = await fetchWithTimeout(apiUrl(`/api/jobs/${jobId}/`), {
    headers: jobTokenHeaders(token),
  });
  return parseJsonResponse(response);
}

export async function cancelJob(jobId, token) {
  const response = await fetchWithTimeout(apiUrl(`/api/jobs/${jobId}/cancel/`), {
    method: 'POST',
    headers: jobTokenHeaders(token),
  });
  return parseJsonResponse(response);
}

export function buildDownloadUrl(downloadUrl) {
  const baseUrl = new URL(API_BASE_URL);
  const url = new URL(downloadUrl, API_BASE_URL);
  if (url.origin !== baseUrl.origin) {
    throw new Error('The result download URL is not on the configured API host.');
  }
  return url.toString();
}

export async function fetchJobImage(downloadUrl, token) {
  const response = await fetchWithTimeout(
    buildDownloadUrl(downloadUrl),
    {
      headers: jobTokenHeaders(token),
    },
    30_000,
  );
  if (!response.ok) {
    if (response.status >= 500) {
      throw new ApiError('The result image is temporarily unavailable.', {
        status: response.status,
      });
    }
    const payload = await responsePayload(response);
    throw new ApiError(messageFromValue(payload) || 'The result image is unavailable.', {
      status: response.status,
      payload,
    });
  }

  const contentType = response.headers.get('content-type') || '';
  const normalizedType = contentType.split(';', 1)[0].trim().toLowerCase();
  if (!['image/jpeg', 'image/png'].includes(normalizedType)) {
    throw new ApiError('The server did not return an image result.', {
      status: response.status,
    });
  }

  const contentLength = Number(response.headers.get('content-length'));
  if (Number.isFinite(contentLength) && contentLength > MAX_RESULT_SIZE_BYTES) {
    throw new ApiError('The result image is too large to download safely.', {
      status: response.status,
    });
  }

  let blob;
  if (response.body?.getReader) {
    const reader = response.body.getReader();
    const chunks = [];
    let totalBytes = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      totalBytes += value.byteLength;
      if (totalBytes > MAX_RESULT_SIZE_BYTES) {
        await reader.cancel();
        throw new ApiError('The result image is too large to download safely.', {
          status: response.status,
        });
      }
      chunks.push(value);
    }
    blob = new Blob(chunks, { type: normalizedType });
  } else {
    blob = await response.blob();
    if (blob.size > MAX_RESULT_SIZE_BYTES) {
      throw new ApiError('The result image is too large to download safely.', {
        status: response.status,
      });
    }
  }

  const signature = new Uint8Array(await blob.slice(0, 8).arrayBuffer());
  const isPng =
    signature.length >= 8 &&
    signature[0] === 0x89 &&
    signature[1] === 0x50 &&
    signature[2] === 0x4e &&
    signature[3] === 0x47 &&
    signature[4] === 0x0d &&
    signature[5] === 0x0a &&
    signature[6] === 0x1a &&
    signature[7] === 0x0a;
  const isJpeg =
    signature.length >= 3 &&
    signature[0] === 0xff &&
    signature[1] === 0xd8 &&
    signature[2] === 0xff;
  if ((normalizedType === 'image/png' && !isPng) || (normalizedType === 'image/jpeg' && !isJpeg)) {
    throw new ApiError('The server returned an invalid image result.', {
      status: response.status,
    });
  }
  return blob;
}
