/**
 * HERMES Reusable UI States
 * Standardized presentation for loading, empty, offline, degraded, and error states.
 * 
 * Rules:
 * - Empty states must NOT imply error or failure.
 * - Offline states must distinguish browser/network failure from HERMES backend degradation.
 * - Degraded states surface actionable diagnostic information.
 */

import { hMark } from '../icons/index.js';
import { getIcon } from '../icons/index.js';
import { escapeHtml } from '../utils/adapters.js';

/**
 * Render a Loading State Container.
 * @param {string} [message='Connecting to local intelligence engine…']
 * @returns {string} HTML string
 */
export function renderLoadingState(message = 'Connecting to local intelligence engine…', headingTag = 'h1') {
  return `<div class="state-container state-loading" role="status" aria-live="polite">
    <div class="state-icon-wrapper">
      ${hMark(true)}
    </div>
    <${headingTag} class="state-title" style="font-size:var(--text-xl);margin:var(--space-2) 0;">Loading Intelligence</${headingTag}>
    <p class="state-description">${escapeHtml(message)}</p>
  </div>`;
}

/**
 * Render an Empty State Container.
 * Never implies system error.
 * @param {string} title 
 * @param {string} description 
 * @param {string} [actionHtml='']
 * @param {'h1'|'h2'|'h3'} [headingTag='h2']
 * @returns {string} HTML string
 */
export function renderEmptyState(title, description, actionHtml = '', headingTag = 'h2') {
  return `<div class="state-container state-empty" role="region" aria-label="${escapeHtml(title)}">
    <div class="state-icon-wrapper">
      ${getIcon('inbox')}
    </div>
    <${headingTag} class="state-title" style="font-size:var(--text-xl);margin:var(--space-2) 0;">${escapeHtml(title)}</${headingTag}>
    <p class="state-description">${escapeHtml(description)}</p>
    ${actionHtml ? `<div class="state-actions">${actionHtml}</div>` : ''}
  </div>`;
}

/**
 * Render an Offline State Container.
 * Clearly explains that the local API / backend is unreachable.
 * @param {string} [apiUrl='http://127.0.0.1:8765']
 * @param {string} [errorDetail='']
 * @param {'h1'|'h2'} [headingTag='h1']
 * @returns {string} HTML string
 */
export function renderOfflineState(apiUrl = 'http://127.0.0.1:8765', errorDetail = '', headingTag = 'h1') {
  return `<div class="state-container state-offline error-boundary-card" data-testid="error-boundary" role="alert" aria-live="assertive">
    <div class="state-icon-wrapper">
      ${getIcon('wifiOff')}
    </div>
    <${headingTag} class="state-title error-boundary-heading" style="font-size:var(--text-xl);margin:var(--space-2) 0;">HERMES is not running</${headingTag}>
    <p class="state-description error-boundary-message">
      This page is open, but the HERMES program behind it is not answering at <code>${escapeHtml(apiUrl)}</code>.
      Double-click <b>start.bat</b> in the hermes folder and keep the window named "HERMES Backend API" open.
      This page connects by itself as soon as HERMES is up. If it does not, the last lines in that window say why.
    </p>
    ${errorDetail ? `<p class="state-description" style="font-size:12px;color:#be4f30;background:#f7e5df;padding:6px 12px;border-radius:6px;">${escapeHtml(errorDetail)}</p>` : ''}
    <div class="state-actions error-boundary-actions">
      <button class="btn btn-secondary btn-sm btn-retry-view" id="retry-btn" data-testid="btn-retry-view">
        ${getIcon('refresh')} Try again now
      </button>
    </div>
  </div>`;
}

/**
 * Render an API Error State Container.
 * @param {string} title 
 * @param {string} errorMessage 
 * @param {'h1'|'h2'} [headingTag='h1']
 * @returns {string} HTML string
 */
export function renderErrorState(title, errorMessage, headingTag = 'h1') {
  return `<div class="state-container state-error error-boundary-card" data-testid="error-boundary" role="alert" aria-live="assertive">
    <div class="state-icon-wrapper">
      ${getIcon('alertTriangle')}
    </div>
    <${headingTag} class="state-title error-boundary-heading" style="font-size:var(--text-xl);margin:var(--space-2) 0;">${escapeHtml(title)}</${headingTag}>
    <p class="state-description error-boundary-message">${escapeHtml(errorMessage)}</p>
    <div class="state-actions error-boundary-actions">
      <button class="btn btn-secondary btn-sm btn-retry-view" id="retry-btn" data-testid="btn-retry-view">
        ${getIcon('refresh')} Try Again
      </button>
    </div>
  </div>`;
}

/**
 * Render a Degraded Backend State Container.
 * @param {string} title 
 * @param {string} details 
 * @param {'h1'|'h2'} [headingTag='h1']
 * @returns {string} HTML string
 */
export function renderDegradedState(title, details, headingTag = 'h1') {
  return `<div class="state-container state-degraded" role="region" aria-label="${escapeHtml(title)}">
    <div class="state-icon-wrapper">
      ${getIcon('alertCircle')}
    </div>
    <${headingTag} class="state-title" style="font-size:var(--text-xl);margin:var(--space-2) 0;">${escapeHtml(title)}</${headingTag}>
    <p class="state-description">${escapeHtml(details)}</p>
    <div class="state-actions">
      <button class="btn btn-secondary btn-sm" id="retry-btn">
        ${getIcon('refresh')} Refresh Status
      </button>
    </div>
  </div>`;
}
