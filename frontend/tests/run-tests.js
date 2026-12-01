import assert from 'node:assert/strict';

import { buildDownloadUrl } from '../src/api.js';
import {
  ALLOWED_EXTENSIONS,
  ALLOWED_MIME_TYPES,
  MAX_DIMENSION_PX,
  MAX_FILE_SIZE_BYTES,
  formatBytes,
  validateFileBasics,
} from '../src/validation.js';

function fileStub({ name = 'reef.png', type = 'image/png', size = 1024 } = {}) {
  return { name, type, size };
}

function run(name, testFn) {
  try {
    testFn();
    console.log(`PASS ${name}`);
  } catch (error) {
    console.error(`FAIL ${name}`);
    throw error;
  }
}

run('validation constants match backend/frontend contract', () => {
  assert.equal(MAX_FILE_SIZE_BYTES, 5 * 1024 * 1024);
  assert.equal(MAX_DIMENSION_PX, 1024);
  assert.deepEqual(ALLOWED_EXTENSIONS, ['jpg', 'jpeg', 'png']);
  assert.deepEqual(ALLOWED_MIME_TYPES, ['image/jpeg', 'image/png']);
});

run('accepts png and jpeg file basics', () => {
  assert.equal(validateFileBasics(fileStub({ name: 'reef.png', type: 'image/png' })).valid, true);
  assert.equal(validateFileBasics(fileStub({ name: 'reef.jpeg', type: 'image/jpeg' })).valid, true);
  assert.equal(validateFileBasics(fileStub({ name: 'reef.jpg', type: 'image/jpeg' })).valid, true);
});

run('rejects unsupported extension or mime type', () => {
  assert.equal(validateFileBasics(fileStub({ name: 'reef.gif', type: 'image/gif' })).valid, false);
  assert.equal(validateFileBasics(fileStub({ name: 'reef.png', type: 'image/gif' })).valid, false);
});

run('rejects files over 5 MB', () => {
  const result = validateFileBasics(fileStub({ size: MAX_FILE_SIZE_BYTES + 1 }));
  assert.equal(result.valid, false);
  assert.match(result.message, /larger than 5 MB/);
});

run('formats bytes for UI display', () => {
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(1536), '1.5 KB');
  assert.equal(formatBytes(5 * 1024 * 1024), '5.00 MB');
});

run('download URL appends token', () => {
  const url = buildDownloadUrl('/api/jobs/42/download/', 'secret token');
  assert.equal(url, 'http://localhost:8000/api/jobs/42/download/?token=secret+token');
});

console.log('All frontend tests passed.');
