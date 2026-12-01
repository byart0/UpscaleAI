const DEFAULT_RETRY_DELAYS_MS = [2500, 5000, 10000, 20000];

export function isRetryablePollingError(error) {
  return !error?.status || error.status === 408 || error.status === 429 || error.status >= 500;
}

export function createJobPoller({
  fetchStatus,
  onStatus,
  onRetry,
  onExhausted,
  onFatal,
  isTerminal,
  intervalMs = 2500,
  retryDelaysMs = DEFAULT_RETRY_DELAYS_MS,
  setTimer = (callback, delay) => globalThis.setTimeout(callback, delay),
  clearTimer = (timer) => globalThis.clearTimeout(timer),
}) {
  let generation = 0;
  let timer = null;
  let active = false;
  let retryIndex = 0;

  function stop() {
    active = false;
    generation += 1;
    if (timer !== null) {
      clearTimer(timer);
      timer = null;
    }
  }

  function schedule(ticket, delay) {
    timer = setTimer(() => {
      timer = null;
      void poll(ticket);
    }, delay);
  }

  async function poll(ticket) {
    if (!active || ticket !== generation) return;

    try {
      const value = await fetchStatus();
      if (!active || ticket !== generation) return;

      retryIndex = 0;
      await onStatus(value);
      if (!active || ticket !== generation) return;

      if (isTerminal(value)) {
        stop();
        return;
      }
      schedule(ticket, intervalMs);
    } catch (error) {
      if (!active || ticket !== generation) return;

      if (isRetryablePollingError(error) && retryIndex < retryDelaysMs.length) {
        const delay = retryDelaysMs[retryIndex];
        retryIndex += 1;
        onRetry(error, retryIndex, retryDelaysMs.length, delay);
        schedule(ticket, delay);
        return;
      }

      active = false;
      if (isRetryablePollingError(error)) {
        onExhausted(error);
      } else {
        onFatal(error);
      }
    }
  }

  function start() {
    stop();
    active = true;
    retryIndex = 0;
    const ticket = generation;
    void poll(ticket);
  }

  return { start, retry: start, stop };
}
