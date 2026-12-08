import assert from 'node:assert/strict';

import {
  ApiError,
  buildDownloadUrl,
  cancelJob,
  createJob,
  fetchJobImage,
  getJobDetail,
} from '../src/api.js';
import {
  ALLOWED_EXTENSIONS,
  ALLOWED_MIME_TYPES,
  MAX_DIMENSION_PX,
  MAX_FILE_SIZE_BYTES,
  formatBytes,
  validateFileBasics,
  validateImageFile,
} from '../src/validation.js';
import { createFileSelectionHandler } from '../src/file-selection.js';
import { createJobPoller } from '../src/job-poller.js';
import { clearProcessingUploadMessage } from '../src/job-message.js';
import { setupPointerGlow } from '../src/pointer-glow.js';

const tests = [];

function test(name, callback) {
  tests.push({ name, callback });
}

function pngHeader(width = 10, height = 10) {
  const bytes = new Uint8Array(24);
  bytes.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], 0);
  bytes.set([0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52], 8);
  const view = new DataView(bytes.buffer);
  view.setUint32(16, width);
  view.setUint32(20, height);
  return bytes;
}

function jpegHeader(width = 10, height = 10) {
  return new Uint8Array([
    0xff,
    0xd8,
    0xff,
    0xc0,
    0x00,
    0x07,
    0x08,
    (height >> 8) & 0xff,
    height & 0xff,
    (width >> 8) & 0xff,
    width & 0xff,
  ]);
}

function fileStub({
  name = 'photo.png',
  type = 'image/png',
  size = 1024,
  data = type === 'image/jpeg' ? jpegHeader() : pngHeader(),
} = {}) {
  return {
    name,
    type,
    size,
    slice(start, end) {
      return new Blob([data.slice(start, end)]);
    },
  };
}

function jsonResponse(payload, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (name) => (name.toLowerCase() === 'content-type' ? 'application/json' : null) },
    text: async () => JSON.stringify(payload),
    blob: async () => new Blob(['image-data'], { type: 'image/png' }),
  };
}

async function flushPromises() {
  for (let index = 0; index < 8; index += 1) await Promise.resolve();
}

function createFakeTimers() {
  const timers = [];
  return {
    timers,
    setTimer(callback, delay) {
      const timer = { callback, delay, cancelled: false };
      timers.push(timer);
      return timer;
    },
    clearTimer(timer) {
      timer.cancelled = true;
    },
    async runNext() {
      const timer = timers.find((candidate) => !candidate.cancelled);
      assert.ok(timer, 'expected a scheduled timer');
      timer.cancelled = true;
      timer.callback();
      await flushPromises();
    },
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

async function withMockedObjectUrl(callback) {
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;
  const revoked = [];
  let nextUrl = 0;
  URL.createObjectURL = () => `blob:test-${++nextUrl}`;
  URL.revokeObjectURL = (url) => revoked.push(url);

  try {
    await callback(revoked);
  } finally {
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
  }
}

test('frontend upload constraints match the backend defaults', () => {
  assert.equal(MAX_FILE_SIZE_BYTES, 5 * 1024 * 1024);
  assert.equal(MAX_DIMENSION_PX, 512);
  assert.deepEqual(ALLOWED_EXTENSIONS, ['jpg', 'jpeg', 'png']);
  assert.deepEqual(ALLOWED_MIME_TYPES, ['image/jpeg', 'image/png']);
});

test('processing upload message clears only when the job completes', () => {
  const messageElement = {
    textContent: 'Upload complete. Your image is being processed.',
    dataset: { type: 'success' },
  };

  clearProcessingUploadMessage('queued', messageElement);
  clearProcessingUploadMessage('processing', messageElement);
  assert.equal(messageElement.textContent, 'Upload complete. Your image is being processed.');
  assert.equal(messageElement.dataset.type, 'success');

  clearProcessingUploadMessage('completed', messageElement);
  assert.equal(messageElement.textContent, '');
  assert.equal(messageElement.dataset.type, 'neutral');

  for (const status of ['failed', 'cancelled', 'expired']) {
    messageElement.textContent = 'Existing terminal-state notice';
    messageElement.dataset.type = 'error';
    clearProcessingUploadMessage(status, messageElement);
    assert.equal(messageElement.textContent, 'Existing terminal-state notice');
    assert.equal(messageElement.dataset.type, 'error');
  }
});

test('runtime upload limit overrides are read from frontend configuration', async () => {
  const originalWindow = globalThis.window;
  globalThis.window = {
    AQUAAI_MAX_IMAGE_DIMENSION_PX: 256,
    AQUAAI_MAX_FILE_SIZE_BYTES: 2048,
  };
  try {
    const config = await import(`../src/config.js?override=${Date.now()}`);
    assert.equal(config.MAX_IMAGE_DIMENSION_PX, 256);
    assert.equal(config.MAX_FILE_SIZE_BYTES, 2048);
  } finally {
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  }
});

test('LumosAI runtime configuration takes precedence over legacy settings', async () => {
  const originalWindow = globalThis.window;
  globalThis.window = {
    LUMOSAI_MAX_IMAGE_DIMENSION_PX: 384,
    AQUAAI_MAX_IMAGE_DIMENSION_PX: 256,
    LUMOSAI_MAX_FILE_SIZE_BYTES: 4096,
  };
  try {
    const config = await import(`../src/config.js?lumosai=${Date.now()}`);
    assert.equal(config.MAX_IMAGE_DIMENSION_PX, 384);
    assert.equal(config.MAX_FILE_SIZE_BYTES, 4096);
  } finally {
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  }
});

test('runtime upload limits cannot exceed server defaults', async () => {
  const originalWindow = globalThis.window;
  globalThis.window = {
    LUMOSAI_MAX_IMAGE_DIMENSION_PX: 4096,
    LUMOSAI_MAX_FILE_SIZE_BYTES: 50 * 1024 * 1024,
  };
  try {
    const config = await import(`../src/config.js?bounded=${Date.now()}`);
    assert.equal(config.MAX_IMAGE_DIMENSION_PX, 512);
    assert.equal(config.MAX_FILE_SIZE_BYTES, 5 * 1024 * 1024);
  } finally {
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  }
});

test('runtime API URLs stay within the CSP origin allowlist', async () => {
  const originalWindow = globalThis.window;
  try {
    globalThis.window = { LUMOSAI_API_BASE_URL: 'http://attacker.example' };
    await assert.rejects(import(`../src/config.js?insecure=${Date.now()}`), /local Docker API/);
    globalThis.window = {
      LUMOSAI_API_BASE_URL: 'https://app.example.com/api',
      location: { origin: 'https://app.example.com' },
    };
    const sameOrigin = await import(`../src/config.js?same-origin=${Date.now()}`);
    assert.equal(sameOrigin.API_BASE_URL, 'https://app.example.com/api');
    globalThis.window = {
      LUMOSAI_API_BASE_URL: 'https://api.example.com',
      location: { origin: 'https://app.example.com' },
    };
    await assert.rejects(import(`../src/config.js?cross-origin=${Date.now()}`), /local Docker API/);
    globalThis.window = { LUMOSAI_API_BASE_URL: 'https://user:pass@example.com' };
    await assert.rejects(
      import(`../src/config.js?credentials=${Date.now()}`),
      /cannot include credentials/,
    );
  } finally {
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  }
});

test('pointer glow is animation-frame throttled and stays within its surface', () => {
  const listeners = new Map();
  const properties = new Map();
  const frames = [];
  const bounds = { left: 10, top: 20 };
  const element = {
    style: {
      setProperty: (name, value) => properties.set(name, value),
      removeProperty: (name) => properties.delete(name),
    },
    getBoundingClientRect: () => bounds,
    addEventListener: (name, callback) => listeners.set(name, callback),
    removeEventListener: (name) => listeners.delete(name),
  };
  const cleanup = setupPointerGlow([element], {
    matchMedia: (query) => ({ matches: query === '(pointer: fine)' }),
    requestFrame: (callback) => {
      frames.push(callback);
      return frames.length;
    },
    cancelFrame: () => {},
  });

  listeners.get('pointermove')({ pointerType: 'mouse', clientX: 40, clientY: 75 });
  listeners.get('pointermove')({ pointerType: 'mouse', clientX: 60, clientY: 100 });
  assert.equal(frames.length, 1);
  frames[0]();
  assert.equal(properties.get('--pointer-x'), '50px');
  assert.equal(properties.get('--pointer-y'), '80px');

  listeners.get('pointerleave')();
  assert.equal(properties.size, 0);
  cleanup();
  assert.equal(listeners.size, 0);
});

test('pointer glow is disabled for touch-only or reduced-motion environments', () => {
  let attached = false;
  const element = {
    addEventListener: () => {
      attached = true;
    },
  };
  const preferences = { finePointer: false, reducedMotion: false };
  const matchMedia = (query) => ({
    matches:
      query === '(prefers-reduced-motion: reduce)'
        ? preferences.reducedMotion
        : preferences.finePointer,
  });
  setupPointerGlow([element], {
    matchMedia,
    requestFrame: () => 1,
  });
  assert.equal(attached, false);

  preferences.finePointer = true;
  preferences.reducedMotion = true;
  setupPointerGlow([element], { matchMedia, requestFrame: () => 1 });
  assert.equal(attached, false);
});

test('accepts supported JPEG and PNG file basics and rejects unsupported formats', () => {
  assert.equal(validateFileBasics(fileStub({ name: 'photo.png' })).valid, true);
  assert.equal(
    validateFileBasics(fileStub({ name: 'photo.jpeg', type: 'image/jpeg' })).valid,
    true,
  );
  assert.equal(validateFileBasics(fileStub({ name: 'photo.jpg', type: 'image/jpeg' })).valid, true);
  assert.equal(validateFileBasics(fileStub({ name: 'photo.gif', type: 'image/gif' })).valid, false);
  assert.equal(validateFileBasics(fileStub({ name: 'photo.png', type: 'image/gif' })).valid, false);
});

test('rejects files larger than 5 MB and formats byte counts', () => {
  const result = validateFileBasics(fileStub({ size: MAX_FILE_SIZE_BYTES + 1 }));
  assert.equal(result.valid, false);
  assert.match(result.message, /larger than 5.00 MB/);
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(1536), '1.5 KB');
  assert.equal(formatBytes(5 * 1024 * 1024), '5.00 MB');
});

test('accepts input dimensions exactly at the 512-pixel per-side limit', async () => {
  await withMockedObjectUrl(async () => {
    const result = await validateImageFile(
      fileStub({
        data: pngHeader(512, 512),
      }),
    );
    assert.equal(result.valid, true);
    assert.deepEqual(
      { width: result.dimensions.width, height: result.dimensions.height },
      { width: 512, height: 512 },
    );
    assert.equal(result.dimensions.url, 'blob:test-1');
  });
});

test('rejects an image exceeding either 512-pixel side and releases its preview URL', async () => {
  await withMockedObjectUrl(async (revoked) => {
    const result = await validateImageFile(
      fileStub({
        data: pngHeader(512, 513),
      }),
    );
    assert.equal(result.valid, false);
    assert.match(result.message, /Maximum dimensions are 512 x 512/);
    assert.deepEqual(revoked, []);
  });
});

test('parses JPEG dimensions from the header without decoding the image', async () => {
  await withMockedObjectUrl(async () => {
    const result = await validateImageFile(
      fileStub({
        name: 'photo.jpg',
        type: 'image/jpeg',
        data: jpegHeader(256, 128),
      }),
    );
    assert.equal(result.valid, true);
    assert.deepEqual(
      { width: result.dimensions.width, height: result.dimensions.height },
      { width: 256, height: 128 },
    );
  });
});

test('rejects an image with invalid magic bytes before creating a preview URL', async () => {
  await withMockedObjectUrl(async (revoked) => {
    const result = await validateImageFile(
      fileStub({
        data: new Uint8Array([0x00, 0x01, 0x02]),
      }),
    );
    assert.equal(result.valid, false);
    assert.match(result.message, /not a valid PNG/);
    assert.deepEqual(revoked, []);
  });
});

test('latest file selection wins and stale validation results are disposed', async () => {
  const validations = new Map();
  const selected = [];
  const disposed = [];
  const handle = createFileSelectionHandler({
    validate: (file) => {
      const request = deferred();
      validations.set(file.name, request);
      return request.promise;
    },
    onStart: () => {},
    onValid: (file) => selected.push(file.name),
    onInvalid: () => assert.fail('both test files are valid'),
    onError: (error) => assert.fail(error.message),
    disposeResult: (result) => disposed.push(result.dimensions.url),
  });

  const first = handle(fileStub({ name: 'first.png' }));
  const second = handle(fileStub({ name: 'second.png' }));
  validations.get('second.png').resolve({
    valid: true,
    dimensions: { url: 'blob:second' },
  });
  await second;
  validations.get('first.png').resolve({
    valid: true,
    dimensions: { url: 'blob:first' },
  });
  await first;

  assert.deepEqual(selected, ['second.png']);
  assert.deepEqual(disposed, ['blob:first']);
});

test('model configuration defaults to a stable slug, not a database ID', async () => {
  const config = await import('../src/config.js');
  assert.equal(config.DEFAULT_AI_MODEL_SLUG, 'pulse-fast-2x');
  assert.equal('DEFAULT_AI_MODEL_ID' in config, false);
});

test('job upload submits the configured model slug and does not send a numeric ID', async () => {
  const originalFetch = globalThis.fetch;
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return jsonResponse({ id: 8, access_token: 'secret', status: 'queued' }, 201);
  };
  try {
    const response = await createJob({ file: new Blob(['image'], { type: 'image/png' }) });
    assert.equal(response.id, 8);
    assert.equal(request.options.body.get('ai_model_slug'), 'pulse-fast-2x');
    assert.equal(request.options.body.has('ai_model_id'), false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('job access tokens are sent in headers, never in status or cancel URLs', async () => {
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, options = {}) => {
    requests.push({ url, options });
    return jsonResponse({ id: 8, status: 'queued' });
  };
  try {
    await getJobDetail(8, 'private-token');
    await cancelJob(8, 'private-token');
    assert.deepEqual(
      requests.map(({ url }) => url),
      ['http://localhost:8000/api/jobs/8/', 'http://localhost:8000/api/jobs/8/cancel/'],
    );
    for (const { options } of requests) {
      assert.equal(options.headers['X-Job-Access-Token'], 'private-token');
    }
    assert.ok(requests.every(({ url }) => !new URL(url).searchParams.has('token')));
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('DRF field validation errors are converted into actionable text with status preserved', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    jsonResponse(
      {
        file: ['Image dimensions 512x513 exceed the PULSE processing limit.'],
        ai_model_slug: ['Invalid or unavailable AI model.'],
      },
      400,
    );
  try {
    await assert.rejects(
      createJob({ file: new Blob(['image'], { type: 'image/png' }) }),
      (error) => {
        assert.ok(error instanceof ApiError);
        assert.equal(error.status, 400);
        assert.match(error.message, /file: Image dimensions 512x513/);
        assert.match(error.message, /ai_model_slug: Invalid or unavailable AI model/);
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('protected download URLs do not expose tokens and reject other hosts', () => {
  const url = buildDownloadUrl('/api/jobs/42/download/');
  assert.equal(url, 'http://localhost:8000/api/jobs/42/download/');
  assert.throws(
    () => buildDownloadUrl('https://attacker.example/file.png'),
    /not on the configured API host/,
  );
});

test('result image fetch uses the protected URL and returns image data', async () => {
  const originalFetch = globalThis.fetch;
  let requestedUrl;
  let requestOptions;
  globalThis.fetch = async (url, options) => {
    requestedUrl = url;
    requestOptions = options;
    return {
      ok: true,
      status: 200,
      headers: { get: () => 'image/png' },
      blob: async () => new Blob([pngHeader()], { type: 'image/png' }),
    };
  };
  try {
    const blob = await fetchJobImage('/api/jobs/42/download/', 'download-token');
    assert.equal(blob.type, 'image/png');
    assert.equal(requestedUrl, 'http://localhost:8000/api/jobs/42/download/');
    assert.equal(requestOptions.headers['X-Job-Access-Token'], 'download-token');
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('server errors are replaced with a non-sensitive message', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: false,
    status: 500,
    headers: { get: () => 'text/html' },
    text: async () => '<html>private path C:\\secret\\traceback</html>',
  });
  try {
    await assert.rejects(getJobDetail(8, 'private-token'), (error) => {
      assert.equal(error.status, 500);
      assert.equal(error.message, 'The service is temporarily unavailable. Please try again.');
      assert.doesNotMatch(error.message, /secret|traceback/);
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('result downloads reject oversized and content-type-spoofed bodies', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: true,
    status: 200,
    headers: {
      get: (name) =>
        name.toLowerCase() === 'content-type' ? 'image/png' : String(60 * 1024 * 1024),
    },
    blob: async () => new Blob([pngHeader()], { type: 'image/png' }),
  });
  try {
    await assert.rejects(
      fetchJobImage('/api/jobs/42/download/', 'download-token'),
      /too large to download safely/,
    );

    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'image/png' },
      blob: async () => new Blob(['not an image'], { type: 'image/png' }),
    });
    await assert.rejects(
      fetchJobImage('/api/jobs/42/download/', 'download-token'),
      /invalid image result/,
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('expired result responses remain distinguishable for recovery UI', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    jsonResponse(
      {
        error: 'This result has expired. Please upload the image again.',
      },
      410,
    );
  try {
    await assert.rejects(fetchJobImage('/api/jobs/42/download/', 'download-token'), (error) => {
      assert.equal(error.status, 410);
      assert.match(error.message, /expired/);
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('job polling retries transient failures with bounded backoff then recovers', async () => {
  const fakeTimers = createFakeTimers();
  const retries = [];
  const statuses = [];
  let attempts = 0;
  const poller = createJobPoller({
    fetchStatus: async () => {
      attempts += 1;
      if (attempts <= 2) throw new TypeError('Network unavailable');
      return { status: 'completed' };
    },
    onStatus: (job) => statuses.push(job.status),
    onRetry: (_error, attempt, total, delay) => retries.push({ attempt, total, delay }),
    onExhausted: () => assert.fail('the poller should recover before exhausting retries'),
    onFatal: (error) => assert.fail(error.message),
    isTerminal: (job) => job.status === 'completed',
    retryDelaysMs: [100, 200],
    setTimer: fakeTimers.setTimer,
    clearTimer: fakeTimers.clearTimer,
  });

  poller.start();
  await flushPromises();
  assert.equal(retries.length, 1);
  assert.equal(fakeTimers.timers[0].delay, 100);
  await fakeTimers.runNext();
  assert.equal(retries.length, 2);
  assert.equal(fakeTimers.timers[1].delay, 200);
  await fakeTimers.runNext();
  assert.equal(attempts, 3);
  assert.deepEqual(statuses, ['completed']);
});

test('polling stops after its retry budget and allows a manual recovery retry', async () => {
  const fakeTimers = createFakeTimers();
  let attempts = 0;
  let exhausted = 0;
  const poller = createJobPoller({
    fetchStatus: async () => {
      attempts += 1;
      if (attempts <= 3) throw new TypeError('Network unavailable');
      return { status: 'cancelled' };
    },
    onStatus: () => {},
    onRetry: () => {},
    onExhausted: () => {
      exhausted += 1;
    },
    onFatal: (error) => assert.fail(error.message),
    isTerminal: (job) => job.status === 'cancelled',
    retryDelaysMs: [10, 20],
    setTimer: fakeTimers.setTimer,
    clearTimer: fakeTimers.clearTimer,
  });

  poller.start();
  await flushPromises();
  await fakeTimers.runNext();
  await fakeTimers.runNext();
  assert.equal(exhausted, 1);
  assert.equal(fakeTimers.timers.filter((timer) => !timer.cancelled).length, 0);

  poller.retry();
  await flushPromises();
  assert.equal(attempts, 4);
});

test('non-retryable job polling errors stop immediately', async () => {
  const fakeTimers = createFakeTimers();
  let fatalStatus = null;
  const poller = createJobPoller({
    fetchStatus: async () => {
      throw new ApiError('Job not found', { status: 404 });
    },
    onStatus: () => {},
    onRetry: () => assert.fail('404 should not be retried'),
    onExhausted: () => assert.fail('404 should not exhaust transient retries'),
    onFatal: (error) => {
      fatalStatus = error.status;
    },
    isTerminal: () => false,
    setTimer: fakeTimers.setTimer,
    clearTimer: fakeTimers.clearTimer,
  });

  poller.start();
  await flushPromises();
  assert.equal(fatalStatus, 404);
  assert.equal(fakeTimers.timers.length, 0);
});

test('stopping a poller ignores an in-flight status response', async () => {
  const response = deferred();
  const statuses = [];
  const fakeTimers = createFakeTimers();
  const poller = createJobPoller({
    fetchStatus: () => response.promise,
    onStatus: (job) => statuses.push(job.status),
    onRetry: () => {},
    onExhausted: () => {},
    onFatal: () => {},
    isTerminal: () => false,
    setTimer: fakeTimers.setTimer,
    clearTimer: fakeTimers.clearTimer,
  });

  poller.start();
  poller.stop();
  response.resolve({ status: 'processing' });
  await flushPromises();
  assert.deepEqual(statuses, []);
});

for (const { name, callback } of tests) {
  try {
    await callback();
    console.log(`PASS ${name}`);
  } catch (error) {
    console.error(`FAIL ${name}`);
    throw error;
  }
}

console.log(`All ${tests.length} frontend tests passed.`);
