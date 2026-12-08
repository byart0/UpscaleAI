import { createJob, getJobDetail, cancelJob, fetchJobImage } from './api.js';
import {
  formatBytes,
  MAX_DIMENSION_PX,
  MAX_FILE_SIZE_BYTES,
  validateImageFile,
} from './validation.js';
import { createFileSelectionHandler } from './file-selection.js';
import { createJobPoller } from './job-poller.js';
import { clearProcessingUploadMessage } from './job-message.js';
import { setupPointerGlow } from './pointer-glow.js';

const POLL_INTERVAL_MS = 2500;
const COMPLETE_STATES = ['completed', 'failed', 'cancelled', 'expired'];
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const state = {
  selectedFile: null,
  selectedObjectUrl: '',
  validation: null,
  currentJob: null,
  accessToken: '',
  resultObjectUrl: '',
  uploading: false,
};

let jobPoller = null;

const elements = {
  fileInput: document.querySelector('#file-input'),
  dropZone: document.querySelector('#drop-zone'),
  form: document.querySelector('#upload-form'),
  fileSummary: document.querySelector('#file-summary'),
  validationMessage: document.querySelector('#validation-message'),
  submitButton: document.querySelector('#submit-button'),
  selectedPreview: document.querySelector('#selected-preview'),
  previewPlaceholder: document.querySelector('#preview-placeholder'),
  statePanel: document.querySelector('#state-panel'),
};

function scrollToSection(id) {
  const target = document.getElementById(id);
  if (!target) return;
  target.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
}

function setValidation(message, type = 'neutral') {
  elements.validationMessage.textContent = message;
  elements.validationMessage.dataset.type = type;
}

function resetPolling() {
  jobPoller?.stop();
}

function showStatePanel() {
  elements.statePanel.hidden = false;
}

function setSelectedPreview(file, dimensions) {
  state.selectedObjectUrl = dimensions.url;
  elements.selectedPreview.src = dimensions.url;
  elements.selectedPreview.closest('.selected-preview-shell').style.display = 'block';
  elements.selectedPreview.hidden = false;
  elements.previewPlaceholder.hidden = true;
  elements.fileSummary.hidden = false;
  elements.fileSummary.textContent = `${file.name} / ${formatBytes(file.size)} / ${dimensions.width} x ${dimensions.height}`;
}

function clearSelectedPreview() {
  if (state.selectedObjectUrl) URL.revokeObjectURL(state.selectedObjectUrl);
  state.selectedObjectUrl = '';
  elements.selectedPreview.removeAttribute('src');
  elements.selectedPreview.hidden = true;
  elements.selectedPreview.closest('.selected-preview-shell').style.display = 'none';
  elements.previewPlaceholder.hidden = false;
  elements.fileSummary.hidden = true;
}

function releaseResultPreview() {
  if (state.resultObjectUrl) URL.revokeObjectURL(state.resultObjectUrl);
  state.resultObjectUrl = '';
}

function createTextElement(tagName, className, text) {
  const element = document.createElement(tagName);
  if (className) element.className = className;
  element.textContent = text;
  return element;
}

function createActionButton(label, onClick, className = 'secondary-pill') {
  const button = createTextElement('button', className, label);
  button.type = 'button';
  button.addEventListener('click', onClick);
  return button;
}

function setPanelContent(...children) {
  elements.statePanel.replaceChildren(...children);
  showStatePanel();
}

function clearActiveJob() {
  resetPolling();
  state.currentJob = null;
  state.accessToken = '';
  releaseResultPreview();
  clearSelectedPreview();
  state.selectedFile = null;
  state.validation = null;
  elements.submitButton.disabled = true;
  setValidation('', 'neutral');
  renderIdle();
  scrollToSection('upload');
}

function renderIdle() {
  setPanelContent(
    createTextElement('p', 'state-kicker', 'YOUR RESULT'),
    createTextElement('p', 'state-title', 'Your photo will appear here.'),
    createTextElement(
      'p',
      'state-copy',
      'Choose an image to get started. Your job status and download will show in this panel.',
    ),
  );
}

function updateUploadConstraints() {
  const uploadHelp = document.querySelector('#upload-help');
  const dimensionGuidance = document.querySelector('[data-upload-dimensions]');
  if (uploadHelp) {
    uploadHelp.textContent = `JPG, JPEG or PNG / Maximum ${formatBytes(MAX_FILE_SIZE_BYTES)} / ${MAX_DIMENSION_PX} px per side`;
  }
  if (dimensionGuidance) {
    dimensionGuidance.textContent = `Maximum image dimensions: ${MAX_DIMENSION_PX} x ${MAX_DIMENSION_PX}`;
  }
}

function renderProcessing(job) {
  const canCancel = ['queued', 'processing'].includes(job.status);
  const loader = document.createElement('div');
  loader.className = 'loader';
  loader.setAttribute('aria-hidden', 'true');
  const status = createTextElement('strong', '', job.status);
  const statusCopy = createTextElement('p', 'state-copy', 'Current status: ');
  statusCopy.append(status);
  const children = [
    loader,
    createTextElement('p', 'state-title', 'Upscaling your image...'),
    statusCopy,
  ];

  if (canCancel) {
    children.push(
      createActionButton('Cancel job', async (event) => {
        event.currentTarget.disabled = true;
        event.currentTarget.textContent = 'Cancelling...';
        resetPolling();
        try {
          const response = await cancelJob(state.currentJob.id, state.accessToken);
          if (response.job) {
            state.currentJob = response.job;
            await renderJob(response.job);
          } else {
            refreshJob();
          }
        } catch (error) {
          appendPanelNotice(`Cancellation failed: ${error.message}`);
          jobPoller.start();
        }
      }),
    );
  }
  setPanelContent(...children);
}

function appendPanelNotice(message) {
  let notice = elements.statePanel.querySelector('.state-notice');
  if (!notice) {
    notice = createTextElement('p', 'state-copy state-notice', '');
    elements.statePanel.append(notice);
  }
  notice.textContent = message;
}

function renderResultUnavailable(error, job) {
  const message =
    error.status === 410
      ? 'This result has expired. Upload the image again to create a new result.'
      : error.status === 404
        ? 'The result image could not be found. Upload the image again to create a new result.'
        : error.status === 403
          ? 'Access to this result was denied. Start a new job to continue.'
          : error.message || 'The result image could not be loaded.';
  const children = [
    createTextElement('p', 'state-title', 'Result unavailable'),
    createTextElement('p', 'state-copy', message),
  ];

  if (!error.status || error.status === 408 || error.status === 429 || error.status >= 500) {
    children.push(createActionButton('Retry loading result', () => renderCompleted(job)));
  }
  children.push(createActionButton('Upload another image', clearActiveJob));
  setPanelContent(...children);
}

async function renderCompleted(job) {
  if (!job.download_url) {
    renderResultUnavailable({ status: 404 }, job);
    return;
  }

  const loader = document.createElement('div');
  loader.className = 'loader';
  loader.setAttribute('aria-hidden', 'true');
  setPanelContent(
    loader,
    createTextElement('p', 'state-title', 'Preparing your upscaled image...'),
    createTextElement('p', 'state-copy', 'Loading the protected result.'),
  );

  try {
    const imageBlob = await fetchJobImage(job.download_url, state.accessToken);
    if (state.currentJob?.id !== job.id || state.currentJob.status !== 'completed') return;

    releaseResultPreview();
    state.resultObjectUrl = URL.createObjectURL(imageBlob);
    const enhanced = document.createElement('img');
    enhanced.className = 'result-preview';
    enhanced.src = state.resultObjectUrl;
    enhanced.alt = 'Your upscaled photo';
    const previewFrame = document.createElement('div');
    previewFrame.className = 'result-preview-frame';
    previewFrame.append(enhanced);

    const actions = document.createElement('div');
    actions.className = 'result-actions';
    const download = createTextElement('a', 'download-link', 'Download upscaled photo');
    download.href = state.resultObjectUrl;
    download.download = job.display_output_name || 'upscaled-image.png';
    const another = createActionButton('Upscale another photo', clearActiveJob);
    actions.append(download, another);

    const children = [
      createTextElement('p', 'state-kicker', 'UPSCALE COMPLETE'),
      previewFrame,
      createTextElement('p', 'state-title', 'Your photo is ready to download.'),
    ];
    if (job.output_width && job.output_height) {
      children.push(
        createTextElement(
          'p',
          'state-copy',
          `Output size: ${job.output_width} x ${job.output_height} px`,
        ),
      );
    }
    children.push(actions);
    setPanelContent(...children);
  } catch (error) {
    if (state.currentJob?.id === job.id) renderResultUnavailable(error, job);
  }
}

function renderTerminal(job) {
  const message = job.failure?.message || `The job ended with status: ${job.status}.`;
  setPanelContent(
    createTextElement('p', 'state-title', `Job ${job.status}`),
    createTextElement('p', 'state-copy', message),
    createActionButton('Upload another image', clearActiveJob),
  );
}

function renderError(message) {
  setPanelContent(
    createTextElement('p', 'state-title', 'Something went wrong.'),
    createTextElement('p', 'state-copy', message),
    createActionButton('Choose another image', () => scrollToSection('upload')),
  );
}

function renderPollingRecovery(error) {
  setPanelContent(
    createTextElement('p', 'state-title', 'We lost the connection.'),
    createTextElement(
      'p',
      'state-copy',
      `Automatic status checks paused after several attempts. ${error.message}`,
    ),
    createActionButton('Check job status again', () => jobPoller.retry()),
    createActionButton('Upload another image', clearActiveJob),
  );
}

function renderPollingError(error) {
  if (error.status === 410) {
    renderTerminal({ ...state.currentJob, status: 'expired' });
    return;
  }

  const message =
    error.status === 403
      ? 'Access to this job was denied. The saved access token may no longer be valid.'
      : error.status === 404
        ? 'This job could not be found. It may have expired or been removed.'
        : error.message || 'The job status could not be retrieved.';
  renderError(message);
}

async function renderJob(job) {
  clearProcessingUploadMessage(job.status, elements.validationMessage);

  if (job.status === 'completed') {
    await renderCompleted(job);
  } else if (['queued', 'processing'].includes(job.status)) {
    renderProcessing(job);
  } else if (COMPLETE_STATES.includes(job.status)) {
    renderTerminal(job);
  } else {
    renderError(`The server returned an unknown job status: ${job.status}`);
  }
}

function refreshJob() {
  jobPoller.start();
}

async function submitUpload(event) {
  event.preventDefault();
  if (state.uploading || !state.selectedFile || !state.validation?.valid) return;

  state.uploading = true;
  resetPolling();
  releaseResultPreview();
  state.currentJob = null;
  state.accessToken = '';
  showStatePanel();
  elements.submitButton.disabled = true;
  setValidation('Uploading...', 'neutral');
  const loader = document.createElement('div');
  loader.className = 'loader';
  loader.setAttribute('aria-hidden', 'true');
  setPanelContent(
    loader,
    createTextElement('p', 'state-title', 'Uploading your image...'),
    createTextElement('p', 'state-copy', 'Please keep this page open while the job is created.'),
  );
  scrollToSection('upload');

  try {
    const created = await createJob({ file: state.selectedFile });
    if (!created.id || !created.access_token) {
      throw new Error('The server response did not include a job ID and access token.');
    }
    state.currentJob = { id: created.id, status: created.status };
    state.accessToken = created.access_token;
    setValidation('Upload complete. Your image is being processed.', 'success');
    refreshJob();
  } catch (error) {
    elements.submitButton.disabled = false;
    setValidation(error.message, 'error');
    renderError(error.message);
  } finally {
    state.uploading = false;
  }
}

function initUpload() {
  elements.fileInput.addEventListener('change', (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (file) selectNewFile(file);
  });

  ['dragenter', 'dragover'].forEach((eventName) => {
    elements.dropZone.addEventListener(eventName, (event) => {
      event.preventDefault();
      elements.dropZone.classList.add('is-dragging');
    });
  });

  ['dragleave', 'drop'].forEach((eventName) => {
    elements.dropZone.addEventListener(eventName, (event) => {
      event.preventDefault();
      elements.dropZone.classList.remove('is-dragging');
    });
  });

  elements.dropZone.addEventListener('drop', (event) => {
    const file = event.dataTransfer.files?.[0];
    if (file) selectNewFile(file);
  });

  elements.form.addEventListener('submit', submitUpload);
}

const handleFile = createFileSelectionHandler({
  validate: validateImageFile,
  onStart: () => {
    if (state.currentJob && COMPLETE_STATES.includes(state.currentJob.status)) {
      resetPolling();
      state.currentJob = null;
      state.accessToken = '';
      releaseResultPreview();
      renderIdle();
    }
    state.selectedFile = null;
    state.validation = null;
    clearSelectedPreview();
    elements.submitButton.disabled = true;
    setValidation('Checking your image...', 'neutral');
  },
  onValid: (file, result) => {
    state.selectedFile = file;
    state.validation = result;
    setSelectedPreview(file, result.dimensions);
    elements.submitButton.disabled = false;
    setValidation('Image looks ready to upscale.', 'success');
  },
  onInvalid: (result) => setValidation(result.message, 'error'),
  onError: (error) => setValidation(error.message, 'error'),
  disposeResult: (result) => {
    if (result?.dimensions?.url) URL.revokeObjectURL(result.dimensions.url);
  },
});

function selectNewFile(file) {
  const activeJob = state.currentJob && !COMPLETE_STATES.includes(state.currentJob.status);
  if (state.uploading || activeJob) {
    setValidation(
      'Wait for the current job to finish or cancel it before choosing another image.',
      'error',
    );
    return;
  }
  handleFile(file);
}

jobPoller = createJobPoller({
  fetchStatus: () => getJobDetail(state.currentJob.id, state.accessToken),
  onStatus: async (job) => {
    state.currentJob = job;
    await renderJob(job);
  },
  onRetry: (_error, attempt, total, delay) => {
    appendPanelNotice(
      `Connection interrupted. Retrying status check ${attempt} of ${total} in ${Math.ceil(delay / 1000)} seconds.`,
    );
  },
  onExhausted: renderPollingRecovery,
  onFatal: renderPollingError,
  isTerminal: (job) => COMPLETE_STATES.includes(job.status),
  intervalMs: POLL_INTERVAL_MS,
});

window.addEventListener('pagehide', (event) => {
  if (event.persisted) return;
  resetPolling();
  if (state.selectedObjectUrl) URL.revokeObjectURL(state.selectedObjectUrl);
  releaseResultPreview();
});

window.addEventListener('pageshow', (event) => {
  if (event.persisted && state.currentJob && !COMPLETE_STATES.includes(state.currentJob.status)) {
    jobPoller.start();
  }
});

updateUploadConstraints();
initUpload();
setupPointerGlow(document.querySelectorAll('.hero, .workspace-card'));
renderIdle();
