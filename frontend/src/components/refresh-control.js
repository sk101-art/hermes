import { operationManager } from '../state/operation-manager.js';

/**
 * Renders a standardized, durable refresh control button and status message.
 * @param {HTMLElement} parentElement - Where to render the control
 * @param {string} scope - The operation scope ('daily_refresh', 'project_scan', etc.)
 * @param {Function} [onComplete] - Callback triggered when the refresh finishes successfully
 * @param {string} [label] - Button label (default "Sync Data"; e.g. "Run Daily Refresh")
 * @param {Object} [options] - Extra startRefresh options (e.g. { targetId } for project_scan)
 */
export function renderRefreshControl(parentElement, scope, onComplete = null, label = 'Sync Data', options = {}) {
  if (!parentElement) return () => {};

  const btnId = `btn-refresh-${scope}`;
  const statusId = `status-refresh-${scope}`;

  const initiallyActive = operationManager.isActive(scope);

  parentElement.innerHTML = `
    <div class="refresh-control-container flex items-center gap-4" style="display:inline-flex;align-items:center;flex-wrap:wrap;gap:var(--space-2);">
      <button type="button" id="${btnId}" class="btn btn-sm btn-primary sync-btn" aria-label="${label}" ${initiallyActive ? 'disabled' : ''}>
        <svg class="sync-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
        <span class="refresh-label">${label}</span>
      </button>
      <span id="${statusId}" class="refresh-status sync-status" role="status" aria-live="polite"></span>
    </div>
  `;

  const btn = parentElement.querySelector(`#${btnId}`);
  const statusEl = parentElement.querySelector(`#${statusId}`);

  let startedAt = null;
  let ticker = null;
  const fmt = (ms) => { const t = Math.max(0, Math.floor(ms / 1000)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`; };
  function setStatus(kind, text) {
    statusEl.className = `refresh-status sync-status sync-${kind}`;
    statusEl.textContent = text;
  }
  function startTicker(prefix) {
    if (!startedAt) startedAt = Date.now();
    clearInterval(ticker);
    const tick = () => setStatus('busy', `${prefix} · ${fmt(Date.now() - startedAt)}`);
    tick();
    ticker = setInterval(tick, 1000);
  }
  function stopTicker() { clearInterval(ticker); ticker = null; startedAt = null; }

  function updateStatus(state) {
    if (!statusEl || !btn) return;
    btn.classList.toggle('is-busy', ['queued', 'running', 'partial', 'reconnecting'].includes(state.status));

    if (state.status === 'queued') {
      btn.disabled = true;
      if (state.daemonWarning) {
        stopTicker();
        setStatus('warn', 'Waiting for a HERMES worker. Is the daemon running? (start.bat starts it)');
      } else {
        startTicker('Starting');
      }
    } else if (state.status === 'running' || state.status === 'partial') {
      btn.disabled = true;
      startTicker(state.status === 'partial' ? 'Syncing (partial)' : 'Syncing');
    } else if (state.status === 'reconnecting') {
      btn.disabled = true;
      stopTicker();
      setStatus('warn', state.message || 'Reconnecting to HERMES…');
    } else if (state.status === 'completed') {
      btn.disabled = false;
      stopTicker();
      setStatus('ok', 'Updated just now');
      setTimeout(() => { if (statusEl && statusEl.textContent === 'Updated just now') setStatus('idle', ''); }, 4000);
      if (onComplete) onComplete(state.operation);
    } else if (state.status === 'failed') {
      btn.disabled = false;
      stopTicker();
      setStatus('error', `Sync failed: ${state.error || 'unknown error'}`);
    } else {
      btn.disabled = false;
      stopTicker();
      setStatus('idle', '');
    }
  }

  const unsubscribe = operationManager.subscribe(scope, updateStatus);

  if (initiallyActive) {
    // Resume monitoring if it was paused by a route transition — the backend
    // operation kept running; we only re-attach polling here.
    operationManager.resumeMonitoring(scope);
    updateStatus({ status: 'running' });
  }

  btn.addEventListener('click', async () => {
    try {
      btn.disabled = true;
      await operationManager.startRefresh(scope, null, options);
    } catch (err) {
      console.error("Failed to start refresh:", err);
      updateStatus({ status: 'failed', error: err.message || String(err) });
    }
  });

  return () => {
    stopTicker();
    unsubscribe();
  };
}
