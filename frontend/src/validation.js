export const MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024;
export const MAX_DIMENSION_PX = 1024;
export const ALLOWED_EXTENSIONS = ['jpg', 'jpeg', 'png'];
export const ALLOWED_MIME_TYPES = ['image/jpeg', 'image/png'];

export function formatBytes(bytes) {
  if (!Number.isFinite(bytes)) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function validateFileBasics(file) {
  if (!file) {
    return { valid: false, message: 'Choose an underwater photo first.' };
  }

  const extension = file.name.split('.').pop()?.toLowerCase() || '';
  if (!ALLOWED_EXTENSIONS.includes(extension) || !ALLOWED_MIME_TYPES.includes(file.type)) {
    return { valid: false, message: 'Please upload a JPG, JPEG, or PNG image.' };
  }

  if (file.size > MAX_FILE_SIZE_BYTES) {
    return { valid: false, message: 'The image is larger than 5 MB.' };
  }

  return { valid: true, message: '' };
}

export function readImageDimensions(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const image = new Image();

    image.onload = () => {
      const dimensions = { width: image.naturalWidth, height: image.naturalHeight, url };
      resolve(dimensions);
    };

    image.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error('The selected file could not be read as an image.'));
    };

    image.src = url;
  });
}

export async function validateImageFile(file) {
  const basic = validateFileBasics(file);
  if (!basic.valid) return basic;

  const dimensions = await readImageDimensions(file);
  if (dimensions.width > MAX_DIMENSION_PX || dimensions.height > MAX_DIMENSION_PX) {
    URL.revokeObjectURL(dimensions.url);
    return {
      valid: false,
      message: `The image is ${dimensions.width} x ${dimensions.height}. Maximum dimensions are 1024 x 1024.`,
    };
  }

  return { valid: true, message: '', dimensions };
}
