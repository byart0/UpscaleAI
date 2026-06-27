export const API_BASE_URL =
  globalThis.window?.AQUAAI_API_BASE_URL ||
  globalThis.document?.querySelector('meta[name="aquaai-api-base"]')?.content ||
  'http://localhost:8000';

export const DEFAULT_AI_MODEL_ID =
  Number(globalThis.window?.AQUAAI_AI_MODEL_ID) ||
  Number(globalThis.document?.querySelector('meta[name="aquaai-ai-model-id"]')?.content) ||
  1;

export const CONTACT_LINKS = {
  softwareEngineer: '',
  phdStudent: '',
};
