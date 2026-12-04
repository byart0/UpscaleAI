import { MAX_FILE_SIZE_BYTES, MAX_IMAGE_DIMENSION_PX } from './config.js';

export { MAX_FILE_SIZE_BYTES };
export const MAX_DIMENSION_PX = MAX_IMAGE_DIMENSION_PX;
export const ALLOWED_EXTENSIONS = ['jpg', 'jpeg', 'png'];
export const ALLOWED_MIME_TYPES = ['image/jpeg', 'image/png'];
const MAX_IMAGE_HEADER_BYTES = 256 * 1024;
const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
const JPEG_START_OF_FRAME_MARKERS = new Set([
  0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf,
]);

export function formatBytes(bytes) {
  if (!Number.isFinite(bytes)) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function validateFileBasics(file) {
  if (!file) {
    return { valid: false, message: 'Choose an image first.' };
  }

  const extension = file.name.split('.').pop()?.toLowerCase() || '';
  if (!ALLOWED_EXTENSIONS.includes(extension) || !ALLOWED_MIME_TYPES.includes(file.type)) {
    return { valid: false, message: 'Please upload a JPG, JPEG, or PNG image.' };
  }

  if (file.size > MAX_FILE_SIZE_BYTES) {
    return {
      valid: false,
      message: `The image is larger than ${formatBytes(MAX_FILE_SIZE_BYTES)}.`,
    };
  }

  return { valid: true, message: '' };
}

function parsePngDimensions(bytes) {
  if (
    bytes.length < 24 ||
    !PNG_SIGNATURE.every((byte, index) => bytes[index] === byte) ||
    String.fromCharCode(...bytes.slice(12, 16)) !== 'IHDR'
  ) {
    throw new Error('The selected file is not a valid PNG image.');
  }

  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {
    width: view.getUint32(16),
    height: view.getUint32(20),
  };
}

function parseJpegDimensions(bytes) {
  if (bytes.length < 4 || bytes[0] !== 0xff || bytes[1] !== 0xd8) {
    throw new Error('The selected file is not a valid JPEG image.');
  }

  let offset = 2;
  while (offset < bytes.length) {
    if (bytes[offset] !== 0xff) {
      throw new Error('The selected JPEG has an invalid image header.');
    }
    while (bytes[offset] === 0xff) offset += 1;
    const marker = bytes[offset];
    offset += 1;

    if (marker === 0xd9 || marker === 0xda) break;
    if (marker === 0x01 || (marker >= 0xd0 && marker <= 0xd8)) continue;
    if (offset + 2 > bytes.length) break;

    const segmentLength = (bytes[offset] << 8) | bytes[offset + 1];
    if (segmentLength < 2 || offset + segmentLength > bytes.length) break;
    if (JPEG_START_OF_FRAME_MARKERS.has(marker)) {
      if (segmentLength < 7) {
        throw new Error('The selected JPEG has an invalid image header.');
      }
      return {
        height: (bytes[offset + 3] << 8) | bytes[offset + 4],
        width: (bytes[offset + 5] << 8) | bytes[offset + 6],
      };
    }
    offset += segmentLength;
  }

  throw new Error('The selected JPEG dimensions could not be verified safely.');
}

export async function readImageDimensions(file) {
  const header = new Uint8Array(
    await file.slice(0, Math.min(file.size, MAX_IMAGE_HEADER_BYTES)).arrayBuffer(),
  );
  const dimensions =
    file.type === 'image/png'
      ? parsePngDimensions(header)
      : file.type === 'image/jpeg'
        ? parseJpegDimensions(header)
        : null;

  if (!dimensions || dimensions.width < 1 || dimensions.height < 1) {
    throw new Error('The selected file could not be verified as a supported image.');
  }
  return dimensions;
}

export async function validateImageFile(file) {
  const basic = validateFileBasics(file);
  if (!basic.valid) return basic;

  let dimensions;
  try {
    dimensions = await readImageDimensions(file);
  } catch (error) {
    return { valid: false, message: error.message };
  }
  if (dimensions.width > MAX_DIMENSION_PX || dimensions.height > MAX_DIMENSION_PX) {
    return {
      valid: false,
      message: `The image is ${dimensions.width} x ${dimensions.height}. Maximum dimensions are ${MAX_DIMENSION_PX} x ${MAX_DIMENSION_PX}.`,
    };
  }

  return {
    valid: true,
    message: '',
    dimensions: { ...dimensions, url: URL.createObjectURL(file) },
  };
}
