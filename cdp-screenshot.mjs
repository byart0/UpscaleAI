import { writeFile } from 'node:fs/promises';

const targetUrl = 'http://127.0.0.1:4173/';

async function cdpRequest(path, options = {}) {
  const response = await fetch(`http://127.0.0.1:9222${path}`, options);
  if (!response.ok) {
    throw new Error(`${path} returned ${response.status}`);
  }
  return response.json();
}

const page = await cdpRequest(`/json/new?${encodeURIComponent(targetUrl)}`, {
  method: 'PUT',
});

const socket = new WebSocket(page.webSocketDebuggerUrl);
const pending = new Map();
let nextId = 1;

socket.addEventListener('message', (event) => {
  const message = JSON.parse(event.data);
  if (message.id && pending.has(message.id)) {
    const { resolve, reject } = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) reject(new Error(message.error.message));
    else resolve(message.result);
  }
});

await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});

function send(method, params = {}) {
  const id = nextId++;
  socket.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}

async function screenshot(sectionId, fileName) {
  await send('Runtime.evaluate', {
    expression: `document.getElementById(${JSON.stringify(sectionId)}).scrollIntoView({block: 'start'}); document.body.dataset.screen = String(Array.from(document.querySelectorAll('.section-screen')).findIndex((node) => node.id === ${JSON.stringify(sectionId)}));`,
    awaitPromise: true,
  });
  await new Promise((resolve) => setTimeout(resolve, 800));
  const result = await send('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: false,
  });
  await writeFile(fileName, Buffer.from(result.data, 'base64'));
}

await send('Page.enable');
await send('Runtime.enable');
await send('Emulation.setDeviceMetricsOverride', {
  width: 1366,
  height: 768,
  deviceScaleFactor: 1,
  mobile: false,
});
await send('Page.navigate', { url: targetUrl });
await new Promise((resolve) => setTimeout(resolve, 1500));

await screenshot('workflow', 'asset-check-workflow-cdp.png');
await screenshot('upload', 'asset-check-upload-cdp.png');
await screenshot('about', 'asset-check-about-cdp.png');

socket.close();
