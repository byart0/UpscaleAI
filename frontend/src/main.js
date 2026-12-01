import { createJob, getJobDetail, cancelJob, buildDownloadUrl } from './api.js';
import { formatBytes, validateImageFile } from './validation.js';
import underwaterBackgroundUrl from './assets/underwater-background.jpeg';
import qoeLogoUrl from './assets/qoe-logo.png';
import cameraUploadSourceUrl from './assets/camera-upload-icon.jpeg';
import waveDownloadSourceUrl from './assets/wave-download-icon.jpeg';
import cameraUploadIconUrl from './assets/camera-upload-icon-transparent.png';
import waveDownloadIconUrl from './assets/wave-download-icon-transparent.png';
import googleDriveLogoUrl from './assets/google-drive-logo.png';
import aghLogoSourceUrl from './assets/agh-logo.jpg';
import aghLogoUrl from './assets/agh-logo-white.png';

const suppliedAssetUrls = [
  underwaterBackgroundUrl,
  qoeLogoUrl,
  cameraUploadSourceUrl,
  waveDownloadSourceUrl,
  googleDriveLogoUrl,
  aghLogoSourceUrl,
];

const imageAssets = {
  underwaterBackground: underwaterBackgroundUrl,
  qoeLogo: qoeLogoUrl,
  cameraUploadIcon: cameraUploadIconUrl,
  waveDownloadIcon: waveDownloadIconUrl,
  googleDriveLogo: googleDriveLogoUrl,
  aghLogo: aghLogoUrl,
};

const POLL_INTERVAL_MS = 2500;
const COMPLETE_STATES = ['completed', 'failed', 'cancelled', 'expired'];
const snapSections = Array.from(document.querySelectorAll('.section-screen'));
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

let activeSnapIndex = 0;
let wheelLocked = false;
let scrollTicking = false;

const state = {
  selectedFile: null,
  selectedObjectUrl: '',
  validation: null,
  currentJob: null,
  accessToken: '',
  pollTimer: null,
};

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

function preloadSuppliedAssets() {
  suppliedAssetUrls.forEach((url) => {
    const image = new Image();
    image.decoding = 'async';
    image.src = url;
  });
}

function applyBundledAssets() {
  preloadSuppliedAssets();
  document.documentElement.style.setProperty('--underwater-background-image', `url("${imageAssets.underwaterBackground}")`);
  document.querySelectorAll('[data-asset]').forEach((image) => {
    const key = image.dataset.asset;
    if (imageAssets[key]) image.src = imageAssets[key];
  });
}

function nearestSnapIndex() {
  const y = window.scrollY;
  let nearest = 0;
  let minDistance = Number.POSITIVE_INFINITY;

  snapSections.forEach((section, index) => {
    const distance = Math.abs(section.offsetTop - y);
    if (distance < minDistance) {
      minDistance = distance;
      nearest = index;
    }
  });

  return nearest;
}

function setActiveScreen(index) {
  activeSnapIndex = index;
  document.body.dataset.screen = String(index);
}

function snapToIndex(index) {
  const bounded = Math.max(0, Math.min(snapSections.length - 1, index));
  setActiveScreen(bounded);
  snapSections[bounded].scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
}

function scrollToSection(id) {
  const target = document.getElementById(id);
  if (!target) return;

  const index = snapSections.indexOf(target);
  if (index >= 0) {
    snapToIndex(index);
    return;
  }

  target.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
}

function setValidation(message, type = 'neutral') {
  elements.validationMessage.textContent = message;
  elements.validationMessage.dataset.type = type;
}

function resetPolling() {
  if (state.pollTimer) {
    window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
}

function showStatePanel() {
  elements.statePanel.hidden = false;
}

function setSelectedPreview(file, dimensions) {
  if (state.selectedObjectUrl) URL.revokeObjectURL(state.selectedObjectUrl);
  state.selectedObjectUrl = dimensions.url;
  elements.selectedPreview.src = dimensions.url;
  elements.selectedPreview.closest('.selected-preview-shell').style.display = 'block';
  elements.selectedPreview.hidden = false;
  elements.previewPlaceholder.hidden = true;
  elements.fileSummary.hidden = false;
  elements.fileSummary.textContent = `${file.name} / ${formatBytes(file.size)} / ${dimensions.width} x ${dimensions.height}`;
}

async function handleFile(file) {
  resetPolling();
  state.selectedFile = null;
  state.validation = null;
  elements.submitButton.disabled = true;
  elements.fileSummary.hidden = true;
  setValidation('Checking your image...', 'neutral');

  try {
    const result = await validateImageFile(file);
    if (!result.valid) {
      setValidation(result.message, 'error');
      return;
    }

    state.selectedFile = file;
    state.validation = result;
    setSelectedPreview(file, result.dimensions);
    elements.submitButton.disabled = false;
    setValidation('Image looks ready for enhancement.', 'success');
  } catch (error) {
    setValidation(error.message, 'error');
  }
}

function renderIdle() {
  elements.statePanel.hidden = true;
  elements.statePanel.innerHTML = `
    <p class="state-title">Ready when you are.</p>
    <p class="state-copy">Upload an underwater photo to start the AI enhancement flow.</p>
  `;
}

function renderProcessing(job) {
  showStatePanel();
  const canCancel = ['queued', 'processing'].includes(job.status);
  elements.statePanel.innerHTML = `
    <div class="loader" aria-hidden="true"></div>
    <p class="state-title">Enhancing your underwater image...</p>
    <p class="state-copy">Current status: <strong>${job.status}</strong></p>
    ${canCancel ? '<button class="secondary-pill" id="cancel-button" type="button">Cancel enhancement</button>' : ''}
  `;

  document.querySelector('#cancel-button')?.addEventListener('click', async () => {
    try {
      await cancelJob(state.currentJob.id, state.accessToken);
      resetPolling();
      await refreshJob();
    } catch (error) {
      renderError(`Cancel failed: ${error.message}`);
    }
  });
}

function renderCompleted(job) {
  showStatePanel();
  const downloadHref = job.download_url ? buildDownloadUrl(job.download_url, state.accessToken) : '';
  elements.statePanel.innerHTML = `
    <div class="comparison" data-before-after>
      <img class="comparison-image comparison-before" src="${state.selectedObjectUrl}" alt="Original uploaded underwater image">
      <div class="comparison-after">
        <img class="comparison-image" src="${downloadHref}" alt="aquAI enhanced underwater image">
      </div>
      <div class="comparison-label label-original">ORIGINAL</div>
      <div class="comparison-label label-enhanced">AQUAI ENHANCED</div>
      <div class="comparison-divider" aria-hidden="true">
        <span class="comparison-handle"></span>
      </div>
      <input class="comparison-slider" type="range" min="0" max="100" value="50" aria-label="Completed image comparison. Drag right to reveal more original image.">
    </div>
    <p class="state-title">Your enhanced photo is ready.</p>
    <div class="result-actions">
      <a class="download-link" href="${downloadHref}" download>Download enhanced photo</a>
      <button class="secondary-pill" id="another-button" type="button">Enhance another photo</button>
    </div>
  `;

  initBeforeAfterSliders(elements.statePanel);
  document.querySelector('#another-button').addEventListener('click', () => {
    resetPolling();
    state.currentJob = null;
    state.accessToken = '';
    renderIdle();
    scrollToSection('upload');
  });
}

function renderTerminal(job) {
  showStatePanel();
  const message = job.failure?.message || `The job ended with status: ${job.status}.`;
  elements.statePanel.innerHTML = `
    <p class="state-title">${job.status}</p>
    <p class="state-copy">${message}</p>
    <button class="secondary-pill" id="retry-button" type="button">Upload another image</button>
  `;
  document.querySelector('#retry-button').addEventListener('click', () => scrollToSection('upload'));
}

function renderError(message) {
  showStatePanel();
  elements.statePanel.innerHTML = `
    <p class="state-title">Something went wrong.</p>
    <p class="state-copy">${message}</p>
    <button class="secondary-pill" id="retry-button" type="button">Try another image</button>
  `;
  document.querySelector('#retry-button').addEventListener('click', () => scrollToSection('upload'));
}

function renderJob(job) {
  if (job.status === 'completed') {
    renderCompleted(job);
  } else if (['queued', 'processing'].includes(job.status)) {
    renderProcessing(job);
  } else if (COMPLETE_STATES.includes(job.status)) {
    renderTerminal(job);
  } else {
    renderProcessing(job);
  }
}

async function refreshJob() {
  const job = await getJobDetail(state.currentJob.id, state.accessToken);
  state.currentJob = job;
  renderJob(job);

  if (!COMPLETE_STATES.includes(job.status)) {
    state.pollTimer = window.setTimeout(refreshJob, POLL_INTERVAL_MS);
  }
}

async function submitUpload(event) {
  event.preventDefault();
  if (!state.selectedFile || !state.validation?.valid) return;

  resetPolling();
  showStatePanel();
  elements.submitButton.disabled = true;
  setValidation('Uploading...', 'neutral');
  elements.statePanel.innerHTML = `
    <div class="loader" aria-hidden="true"></div>
    <p class="state-title">Uploading your underwater image...</p>
    <p class="state-copy">Please keep this page open while aquAI starts the job.</p>
  `;
  scrollToSection('upload');

  try {
    const created = await createJob({ file: state.selectedFile });
    state.currentJob = { id: created.id, status: created.status };
    state.accessToken = created.access_token;
    setValidation('Upload complete. aquAI is processing your image.', 'success');
    await refreshJob();
  } catch (error) {
    elements.submitButton.disabled = false;
    setValidation(error.message, 'error');
    renderError(error.message);
  }
}

function setComparisonPosition(slider, value) {
  const bounded = Math.max(0, Math.min(100, Number(value)));
  slider.style.setProperty('--position', `${bounded}%`);
  slider.style.setProperty('--position-number', String(bounded || 0.001));
  const input = slider.querySelector('input[type="range"]');
  if (input) input.value = String(bounded);
}

function initBeforeAfterSliders(root = document) {
  root.querySelectorAll('[data-before-after]').forEach((slider) => {
    if (slider.dataset.ready === 'true') return;
    slider.dataset.ready = 'true';
    const input = slider.querySelector('input[type="range"]');
    if (!input) return;

    setComparisonPosition(slider, input.value);
    input.addEventListener('input', () => setComparisonPosition(slider, input.value));
  });
}

function initStepCarousel() {
  const carousel = document.querySelector('[data-step-carousel]');
  if (!carousel) return;

  const dots = Array.from(carousel.querySelectorAll('.pipeline-dots button'));
  const slides = Array.from(carousel.querySelectorAll('.pipeline-stage'));
  let activeIndex = 0;
  let touchStartX = 0;

  function setActiveStep(index) {
    activeIndex = Math.max(0, Math.min(slides.length - 1, index));
    carousel.style.setProperty('--step-index', String(activeIndex));
    dots.forEach((dot, dotIndex) => {
      const isActive = dotIndex === activeIndex;
      dot.classList.toggle('is-active', isActive);
      dot.setAttribute('aria-current', isActive ? 'true' : 'false');
    });
  }

  dots.forEach((dot, index) => {
    dot.addEventListener('click', () => setActiveStep(index));
  });

  carousel.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowRight') {
      event.preventDefault();
      setActiveStep(activeIndex + 1);
    }
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      setActiveStep(activeIndex - 1);
    }
  });

  carousel.addEventListener('touchstart', (event) => {
    touchStartX = event.changedTouches[0]?.clientX || 0;
  }, { passive: true });

  carousel.addEventListener('touchend', (event) => {
    const touchEndX = event.changedTouches[0]?.clientX || 0;
    const deltaX = touchEndX - touchStartX;
    if (Math.abs(deltaX) < 40) return;
    setActiveStep(activeIndex + (deltaX < 0 ? 1 : -1));
  }, { passive: true });

  setActiveStep(0);
}

function initNavigation() {
  document.querySelectorAll('[data-scroll-target]').forEach((button) => {
    button.addEventListener('click', () => scrollToSection(button.dataset.scrollTarget));
  });
}

function initUpload() {
  elements.fileInput.addEventListener('change', (event) => {
    const file = event.target.files?.[0];
    if (file) handleFile(file);
  });

  elements.dropZone.addEventListener('click', () => elements.fileInput.click());
  elements.dropZone.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      elements.fileInput.click();
    }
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
    if (file) handleFile(file);
  });

  elements.form.addEventListener('submit', submitUpload);
}

function initScreenSnap() {
  setActiveScreen(nearestSnapIndex());

  window.addEventListener('scroll', () => {
    if (scrollTicking) return;
    scrollTicking = true;
    window.requestAnimationFrame(() => {
      setActiveScreen(nearestSnapIndex());
      scrollTicking = false;
    });
  }, { passive: true });

  if (!reducedMotion && window.matchMedia('(pointer: fine)').matches) {
    window.addEventListener('wheel', (event) => {
      if (Math.abs(event.deltaY) < 12 || event.ctrlKey) return;
      event.preventDefault();
      if (wheelLocked) return;
      setActiveScreen(nearestSnapIndex());
      snapToIndex(activeSnapIndex + Math.sign(event.deltaY));
      wheelLocked = true;
      window.setTimeout(() => { wheelLocked = false; }, 720);
    }, { passive: false });
  }

  window.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) return;
    if (event.key === 'PageDown' || event.key === 'ArrowDown') {
      event.preventDefault();
      snapToIndex(nearestSnapIndex() + 1);
    }
    if (event.key === 'PageUp' || event.key === 'ArrowUp') {
      event.preventDefault();
      snapToIndex(nearestSnapIndex() - 1);
    }
    if (event.key === 'Home') {
      event.preventDefault();
      snapToIndex(0);
    }
    if (event.key === 'End') {
      event.preventDefault();
      snapToIndex(snapSections.length - 1);
    }
  });
}

applyBundledAssets();
initNavigation();
initUpload();
initBeforeAfterSliders();
initStepCarousel();
initScreenSnap();
renderIdle();
