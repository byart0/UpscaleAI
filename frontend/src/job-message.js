export function clearProcessingUploadMessage(status, messageElement) {
  if (status !== 'completed') return;

  messageElement.textContent = '';
  messageElement.dataset.type = 'neutral';
}
