/**
 * HERMES Claim Court View
 * Live Hype Ledger: AI release claims audited every daily cycle (and on Sync Data),
 * shown as stamped verdicts with cited evidence and the skeptic checklist.
 */

import { api } from '../api/endpoints.js';
import {
  renderLoadingState,
  renderEmptyState,
  renderErrorState,
  renderOfflineState,
} from '../components/ui-states.js';
import { escapeHtml, ensureArray, formatDate } from '../utils/adapters.js';
import { renderSurfaceControls } from '../components/surface-controls.js';

export const COURT_LABELS = Object.freeze({
  supported: 'Supported',
  overstated: 'Overstated',
  contradicted: 'Contradicted',
  unsupported: 'Unsupported',
  needs_review: 'Needs review',
});

const STANCE_LABELS = { supports: 'supports', contradicts: 'contradicts', narrows: 'narrows the claim' };
const LABEL_ORDER = ['contradicted', 'overstated', 'needs_review', 'unsupported', 'supported'];

export function courtLabel(label) {
  return COURT_LABELS[label] || 'Unrecognized verdict';
}

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return url || ''; }
}

/** Turn "[ev:abc, ev:def]" citations in a rationale into numbered links. */
export function renderRationale(rationale, numbering, cardIndex) {
  const safe = escapeHtml(rationale || '');
  return safe
    .replace(/\s*\[((?:ev:[\w-]+)(?:\s*,\s*ev:[\w-]+)*)\]/g, (_, group) => group.split(',')
      .map((id) => id.trim())
      .filter((id) => numbering.has(id))
      .map((id) => `<sup><a class="court-cite" href="#court-ev-${cardIndex}-${numbering.get(id)}" data-card="${cardIndex}">${numbering.get(id)}</a></sup>`)
      .join(''))
    .replace(/[:\s]+$/, '');
}

/** Render one verdict card. Pure function (unit tested). */
export function renderCourtCard(v, index = 0) {
  const label = COURT_LABELS[v.label] ? v.label : 'unsupported';
  const claim = v.claim || {};
  const src = String(claim.source_url || '').trim();
  const used = ensureArray(v.evidence).filter((e) => e && e.stance !== 'neutral');
  const numbering = new Map(used.map((e, i) => [e.id, i + 1]));
  const conf = Math.max(0, Math.min(1, Number(v.confidence) || 0));

  const evidence = used.length
    ? used.map((e) => {
      const vendor = e.party === 'vendor';
      return `<li class="court-ev court-ev-${escapeHtml(e.stance)}${vendor ? ' is-vendor' : ''}" id="court-ev-${index}-${numbering.get(e.id)}">
          <span class="court-num">${numbering.get(e.id)}</span>
          <span class="court-pill">${escapeHtml(STANCE_LABELS[e.stance] || e.stance)}</span>
          <span class="court-party">${vendor ? 'vendor · not counted' : escapeHtml(e.party)}</span>
          <a href="${escapeHtml(e.url || '#')}" target="_blank" rel="noopener noreferrer">${escapeHtml(e.title || e.id)}</a>
          ${e.quote ? `<q>${escapeHtml(e.quote)}</q>` : ''}
        </li>`;
    }).join('')
    : '<li class="court-ev is-empty">No independent or artifact evidence was found.</li>';

  const checks = ensureArray(v.checks).map((c) => `
      <li class="court-check court-check-${escapeHtml(c.status)}">
        <i aria-hidden="true"></i><b>${escapeHtml(String(c.check || '').replace(/_/g, ' '))}</b><span>${escapeHtml(c.note)}</span>
      </li>`).join('');

  const BY = { llm: 'agent', guard: 'guard', plan: 'safety net' };
  const steps = ensureArray(v.tool_trace);
  const trace = steps.length ? `
      <h3>How the agent investigated</h3>
      <ol class="court-trace">${steps.map((t) => `
        <li class="court-step court-step-${escapeHtml(t.by)}">
          <span class="court-step-by">${escapeHtml(BY[t.by] || t.by)}</span>
          <code>${escapeHtml(t.tool)}${t.arg ? `(${escapeHtml(t.arg)})` : ''}</code>
          <span class="court-step-found">${t.tool === 'finish' || t.tool === 'stop' ? '' : `${Number(t.found) || 0} found`}</span>
          ${t.why ? `<small>${escapeHtml(t.why)}</small>` : ''}
          ${ensureArray(t.leads).length ? `<small class="court-leads">found: ${ensureArray(t.leads).map((l) => escapeHtml(l)).join(' · ')}</small>` : ''}
        </li>`).join('')}</ol>` : '';
  const kind = String(claim.kind || '').replace('ClaimKind.', '').toLowerCase();
  return `
  <article class="court-card" data-label="${label}" data-testid="court-card" style="--i:${index};--conf:${conf.toFixed(2)}">
    <div class="court-card-top">
      <span class="court-subject">${escapeHtml(claim.subject)}</span>
      ${kind ? `<span class="court-kind">${escapeHtml(kind)}</span>` : ''}
    </div>
    <div class="court-stamp court-stamp-${label}" role="img" aria-label="Verdict: ${courtLabel(label)}"><span>${courtLabel(label)}</span></div>
    <h2 class="court-claim">&ldquo;${escapeHtml(claim.text)}&rdquo;</h2>
    <p class="court-source">Claimed at ${src ? `<a href="${escapeHtml(src)}" target="_blank" rel="noopener noreferrer">${escapeHtml(hostOf(src))}</a>` : 'unknown source'}</p>
    <p class="court-why">${renderRationale(v.rationale, numbering, index)}</p>
    <div class="court-meter" aria-label="Evidence strength ${Math.round(conf * 100)}%" title="How much independent evidence the verdict stands on">
      <span class="court-meter-label">Evidence</span>
      <div class="court-meter-track"><div class="court-meter-fill"></div></div><span>${strengthWord(conf)}</span>
    </div>
    <button type="button" class="court-toggle" aria-expanded="false" aria-controls="court-drawer-${index}">
      <span>Evidence &amp; checklist</span><em>${used.length} source${used.length === 1 ? '' : 's'}</em><i aria-hidden="true"></i>
    </button>
    <div class="court-drawer" id="court-drawer-${index}"><div class="court-drawer-inner">
      <h3>Evidence</h3><ul class="court-evs">${evidence}</ul>
      <h3>Skeptic checklist</h3><ul class="court-checks">${checks}</ul>
      ${trace}
    </div></div>
  </article>`;
}

export function strengthWord(conf) {
  if (conf >= 0.7) return 'Strong';
  if (conf >= 0.45) return 'Moderate';
  if (conf >= 0.25) return 'Weak';
  return 'None found';
}

export function summarizeVerdicts(verdicts) {
  const counts = {};
  verdicts.forEach((v) => { counts[v.label] = (counts[v.label] || 0) + 1; });
  return {
    total: verdicts.length,
    counts,
    flagged: (counts.overstated || 0) + (counts.contradicted || 0),
  };
}

function prefersReducedMotion() {
  return typeof window !== 'undefined' && window.matchMedia
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function countUp(el, reduce) {
  const to = Number(el.dataset.count) || 0;
  if (reduce || !to || typeof requestAnimationFrame !== 'function') { el.textContent = String(to); return; }
  const t0 = performance.now();
  const dur = 900 + to * 40;
  const step = (t) => {
    const p = Math.min(1, (t - t0) / dur);
    el.textContent = String(Math.round(to * (1 - Math.pow(1 - p, 4))));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

/** Wire reveal, drawers, citations and FLIP filtering. Returns a cleanup function. */
function animateLedger(root) {
  const reduce = prefersReducedMotion();
  const cards = Array.from(root.querySelectorAll('.court-card'));
  const cleanups = [];

  let io = null;
  if (!reduce && typeof IntersectionObserver === 'function') {
    let batch = 0;
    let timer = null;
    io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        const card = entry.target;
        card.style.setProperty('--d', `${batch * 90}ms`);
        batch += 1;
        card.classList.add('is-in');
        io.unobserve(card);
      });
      clearTimeout(timer);
      timer = setTimeout(() => { batch = 0; }, 120);
    }, { threshold: 0.1, rootMargin: '0px 0px -6% 0px' });
    cards.forEach((c) => io.observe(c));
    cleanups.push(() => io && io.disconnect());
  } else {
    cards.forEach((c) => c.classList.add('is-in'));
  }

  root.querySelectorAll('[data-count]').forEach((el) => countUp(el, reduce));

  const onClick = (event) => {
    const toggle = event.target.closest('.court-toggle');
    if (toggle) {
      const open = toggle.getAttribute('aria-expanded') !== 'true';
      toggle.setAttribute('aria-expanded', String(open));
      const drawer = root.querySelector(`#${toggle.getAttribute('aria-controls')}`);
      if (drawer) drawer.classList.toggle('is-open', open);
      return;
    }
    const cite = event.target.closest('.court-cite');
    if (cite) {
      event.preventDefault();
      const card = cite.closest('.court-card');
      const t = card && card.querySelector('.court-toggle');
      if (t && t.getAttribute('aria-expanded') !== 'true') t.click();
      const target = root.querySelector(cite.getAttribute('href'));
      if (target) {
        setTimeout(() => {
          target.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' });
          target.classList.add('is-flash');
          setTimeout(() => target.classList.remove('is-flash'), 1400);
        }, reduce ? 0 : 420);
      }
      return;
    }
    const filter = event.target.closest('.court-filter');
    if (filter) {
      const want = filter.dataset.filter;
      root.querySelectorAll('.court-filter').forEach((f) => {
        const on = f === filter;
        f.classList.toggle('is-on', on);
        f.setAttribute('aria-pressed', String(on));
      });
      const first = new Map(cards.filter((c) => !c.hidden).map((c) => [c, c.getBoundingClientRect()]));
      cards.forEach((c) => { c.hidden = !(want === 'all' || c.dataset.label === want); });
      const live = root.querySelector('#court-live-region');
      if (live) live.textContent = `${cards.filter((c) => !c.hidden).length} verdicts shown`;
      if (reduce || typeof Element.prototype.animate !== 'function') return;
      cards.forEach((c) => {
        if (c.hidden) return;
        const a = first.get(c);
        const b = c.getBoundingClientRect();
        if (a) {
          const dx = a.left - b.left;
          const dy = a.top - b.top;
          if (dx || dy) c.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'none' }], { duration: 560, easing: 'cubic-bezier(.22,1,.36,1)' });
        } else {
          c.classList.add('is-in');
          c.animate([{ opacity: 0, transform: 'translateY(18px) scale(.97)' }, { opacity: 1, transform: 'none' }], { duration: 520, easing: 'cubic-bezier(.22,1,.36,1)' });
          const stamp = c.querySelector('.court-stamp');
          if (stamp) stamp.animate([{ opacity: 0, transform: 'rotate(-20deg) scale(2)' }, { opacity: 1, transform: 'rotate(-6deg) scale(.92)' }, { transform: 'rotate(-8deg) scale(1)' }], { duration: 520, delay: 160, easing: 'cubic-bezier(.34,1.56,.64,1)', fill: 'both' });
        }
      });
    }
  };
  root.addEventListener('click', onClick);
  cleanups.push(() => root.removeEventListener('click', onClick));
  return () => cleanups.forEach((fn) => fn());
}

function renderLastRun(run, verdicts = []) {
  if (!run) {
    const newest = verdicts.map((v) => v.created_at).filter(Boolean).sort().pop();
    return newest
      ? `Last updated ${formatDate(newest)} · audits run with every daily refresh`
      : 'Audits run automatically with every daily refresh. Press Sync Data to run one now.';
  }
  const when = formatDate(run.finished_at || run.started_at);
  const parts = [`Last audit ${when}`, `${run.audited || 0} audited`];
  if (run.skipped_fresh) parts.push(`${run.skipped_fresh} still fresh`);
  if (run.failed) parts.push(`${run.failed} failed`);
  if (run.status && run.status !== 'completed') parts.push(`status: ${run.status}`);
  return parts.join(' · ');
}

export async function renderCourtView(container, store) {
  container.innerHTML = `
    <div class="court-view">
      <div class="page-header-container court-header">
        <div>
          <span class="eyebrow">Agentic claim auditing</span>
          <h1>Claim Court</h1>
          <p class="lead">AI release claims from today's intelligence, checked against the artifacts and independent evidence. Vendor statements never count as proof.</p>
        </div>
        <div class="page-header-meta" style="display:flex; flex-direction:column; align-items:flex-end; gap:var(--space-2);">
          <div id="court-refresh-container"></div>
          <span class="court-lastrun" id="court-lastrun">—</span>
        </div>
      </div>
      <div id="court-content-region">${renderLoadingState('Loading Claim Court verdicts…', 'h2')}</div>
    </div>`;

  const refreshContainer = container.querySelector('#court-refresh-container');
  let controlsCleanup = () => {};
  if (refreshContainer) {
    controlsCleanup = renderSurfaceControls(refreshContainer, {
      scope: 'court_audit',
      onRefresh: () => renderCourtView(container, store),
      onSyncComplete: () => renderCourtView(container, store),
      syncLabel: 'Sync Data',
    });
  }
  container._viewCleanup = controlsCleanup;

  try {
    const [list, summary] = await Promise.all([api.getCourtVerdicts({ limit: 200 }), api.getCourtSummary()]);
    const verdicts = ensureArray(list && list.verdicts)
      .slice()
      .sort((a, b) => LABEL_ORDER.indexOf(a.label) - LABEL_ORDER.indexOf(b.label));
    store.setViewData('court', verdicts);
    store.setConnection('healthy');

    const lastRunEl = container.querySelector('#court-lastrun');
    if (lastRunEl) lastRunEl.textContent = renderLastRun(summary && summary.last_run, verdicts);

    const region = container.querySelector('#court-content-region');
    if (!region) return;
    if (!verdicts.length) {
      region.innerHTML = renderEmptyState(
        'No verdicts yet',
        'Claim Court audits checkable AI claims (scores, speed-ups, open weights) from each daily refresh. Press Sync Data to run it now.',
      );
      return;
    }

    const s = summarizeVerdicts(verdicts);
    const filters = [`<button type="button" class="court-filter is-on" data-filter="all" aria-pressed="true">All <b>${s.total}</b></button>`]
      .concat(LABEL_ORDER.filter((k) => s.counts[k]).map((k) => `
        <button type="button" class="court-filter court-filter-${k}" data-filter="${k}" aria-pressed="false"><i aria-hidden="true"></i>${courtLabel(k)} <b>${s.counts[k]}</b></button>`))
      .join('');

    region.innerHTML = `
      <div id="court-live-region" class="sr-only" aria-live="polite"></div>
      <div class="court-stats">
        <div class="court-stat"><b data-count="${s.total}">0</b><span>claims audited</span></div>
        <div class="court-stat is-hot"><b data-count="${s.flagged}">0</b><span>overstated or contradicted</span></div>
        <div class="court-stat"><b data-count="${s.counts.supported || 0}">0</b><span>held up</span></div>
      </div>
      <div class="court-filters" role="toolbar" aria-label="Filter verdicts">${filters}</div>
      <section class="court-grid" aria-label="Verdicts">${verdicts.map((v, i) => renderCourtCard(v, i)).join('')}</section>`;

    const animCleanup = animateLedger(region);
    // Auto-refresh quietly every 2 minutes while the page is visible and nothing is expanded.
    const auto = setInterval(() => {
      if (typeof document === 'undefined' || document.hidden) return;
      if (region.querySelector('.court-drawer.is-open')) return;
      if (!document.body.contains(container) || store.getState().view !== 'court') return;
      renderCourtView(container, store);
    }, 120000);
    container._viewCleanup = () => { clearInterval(auto); controlsCleanup(); animCleanup(); };
  } catch (err) {
    if (err && err.isAborted && !err.isTimeout) return;
    const region = container.querySelector('#court-content-region');
    if (err && err.isNetworkError) {
      store.setConnection('offline', err.message);
      const html = renderOfflineState(undefined, err.message, 'h2');
      if (region) region.innerHTML = html; else container.innerHTML = html;
    } else {
      store.setConnection('degraded', err && err.message);
      const html = renderErrorState('Failed to Load Claim Court', err && err.message);
      if (region) region.innerHTML = html; else container.innerHTML = html;
    }
  }
}
