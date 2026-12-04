const configuredApiBaseUrl =
  globalThis.window?.LUMOSAI_API_BASE_URL ||
  globalThis.window?.AQUAAI_API_BASE_URL ||
  globalThis.document?.querySelector('meta[name="lumosai-api-base"]')?.content ||
  globalThis.document?.querySelector('meta[name="aquaai-api-base"]')?.content ||
  'http://localhost:8000';

const LOCAL_API_ORIGINS = new Set(['http://localhost:8000', 'http://127.0.0.1:8000']);

function normalizeApiBaseUrl(value) {
  let url;
  try {
    url = new URL(value);
  } catch (error) {
    throw new Error('The configured API URL is invalid.', { cause: error });
  }

  const isSameOriginHttps =
    url.protocol === 'https:' && url.origin === globalThis.window?.location?.origin;
  const isLocalApi = LOCAL_API_ORIGINS.has(url.origin);
  if (
    (!isSameOriginHttps && !isLocalApi) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  ) {
    throw new Error(
      'The API URL must use this origin over HTTPS or the local Docker API, ' +
        'and cannot include credentials or query data.',
    );
  }

  return `${url.origin}${url.pathname.replace(/\/+$/, '')}`;
}

export const API_BASE_URL = normalizeApiBaseUrl(configuredApiBaseUrl);

function runtimePositiveInteger(windowKeys, metaNames, fallback, maximum) {
  const rawValue =
    windowKeys.map((key) => globalThis.window?.[key]).find(Boolean) ||
    metaNames
      .map((name) => globalThis.document?.querySelector(`meta[name="${name}"]`)?.content)
      .find(Boolean);
  const value = Number(rawValue);
  return Number.isSafeInteger(value) && value > 0 && value <= maximum ? value : fallback;
}

export const DEFAULT_AI_MODEL_SLUG =
  globalThis.window?.LUMOSAI_AI_MODEL_SLUG ||
  globalThis.window?.AQUAAI_AI_MODEL_SLUG ||
  globalThis.document?.querySelector('meta[name="lumosai-ai-model-slug"]')?.content ||
  globalThis.document?.querySelector('meta[name="aquaai-ai-model-slug"]')?.content ||
  'pulse-fast-2x';

export const MAX_IMAGE_DIMENSION_PX = runtimePositiveInteger(
  ['LUMOSAI_MAX_IMAGE_DIMENSION_PX', 'AQUAAI_MAX_IMAGE_DIMENSION_PX'],
  ['lumosai-max-image-dimension-px', 'aquaai-max-image-dimension-px'],
  512,
  512,
);

export const MAX_FILE_SIZE_BYTES = runtimePositiveInteger(
  ['LUMOSAI_MAX_FILE_SIZE_BYTES', 'AQUAAI_MAX_FILE_SIZE_BYTES'],
  ['lumosai-max-file-size-bytes', 'aquaai-max-file-size-bytes'],
  5 * 1024 * 1024,
  5 * 1024 * 1024,
);

export const MAX_RESULT_SIZE_BYTES = 50 * 1024 * 1024;

export const CONTACT_LINKS = {
  softwareEngineer: '',
  phdStudent: '',
};
