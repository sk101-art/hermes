/**
 * HERMES v2 companion views: Daily Brief, Project health, Radar, Ask, Agent trace.
 * Pure render functions (unit tested) + thin mount functions that fetch data.
 * Every card follows the contract: severity word, your project, found, why it
 * matters, do this, evidence, effort. No naked percentages anywhere.
 */
import { api } from '../api/endpoints.js';
import { ensureSessionToken } from '../api/client.js';
import { renderLoadingState, renderErrorState, renderOfflineState } from '../components/ui-states.js';
import { escapeHtml, ensureArray } from '../utils/adapters.js';
import { chartBlock, mountCharts } from '../components/charts.js';
import { renderTopology } from '../components/topology.js';
import { rateAgentSpeed, rateLlmLoad, rateDependencyHealth, ratingChip } from '../utils/ratings.js';

export const SEVERITY_WORDS = Object.freeze({ critical: 'Critical', high: 'High', plan: 'Plan', fyi: 'FYI' });
const KIND_WORDS = { security: 'Security', maintenance: 'Maintenance', license: 'License', impact: 'Upgrade impact', match: 'Projects like yours', quality: 'Quality' };

function sevWord(s) { return SEVERITY_WORDS[s] || 'Plan'; }

function relDays(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const days = Math.floor((Date.now() - d.getTime()) / 86400000);
  if (days <= 0) return 'new today';
  return `open for ${days} day${days === 1 ? '' : 's'}`;
}

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; }
}

/** Pure: "How HERMES checked this" - the proof trail, built only from the card's own fields. */
export function renderProofTrail(c) {
  const f = c.facts || {};
  const steps = [];
  const pk = ensureArray(f.packages);
  if (pk.length) steps.push(`Read your project's package list and found ${pk.slice(0, 3).join(', ')}${pk.length > 3 ? ` and ${pk.length - 3} more` : ''}.`);
  const srcs = [...new Set(ensureArray(c.evidence).map((e) => e.source || hostOf(e.url)).filter(Boolean))];
  if (ensureArray(c.evidence).length) steps.push(`Looked up ${ensureArray(c.evidence).length} public record${ensureArray(c.evidence).length === 1 ? '' : 's'} (${srcs.join(', ')}) for the exact version you use.`);
  if (c.exposure === 'shipped' && ensureArray(c.call_sites).length) steps.push(`Found the code in your project that loads it: ${ensureArray(c.call_sites)[0]}.`);
  else if (c.exposure === 'dev') steps.push('Checked where it is used: only by build or test tools, not by your running app.');
  const rc = (f.call_check && typeof f.call_check === "object" && !Array.isArray(f.call_check)) ? f.call_check : {};
  const fnName = ensureArray(f.vulnerable_symbols).slice(0, 2).join(', ');
  if (rc.outcome === 'called') {
    const path = ensureArray(f.reach_path).filter((x) => x !== 'module top level');
    steps.push(`Read your code${rc.method === 'python-ast' ? ' line by line' : ''}: it calls the vulnerable function${fnName ? ` (${fnName})` : ''}${path.length ? `, and a user can reach it through ${path.join(' → ')}` : ''}.`);
  } else if (rc.outcome === 'not_called') {
    steps.push(`Read every file that loads it: none call the vulnerable function${fnName ? ` (${fnName})` : ''}, so the urgency was lowered one level.`);
  } else if (rc.outcome === 'unknown') {
    steps.push(`Tried to check whether your code calls the vulnerable function, but could not be sure: ${rc.why || 'the code looks names up dynamically'}.`);
  }
  if (f.exploitation) steps.push(`Checked the US government list of flaws being exploited (CISA KEV) and the EPSS likelihood score: ${f.exploitation}.`);
  if (f.impact_summary) steps.push(`Read the release notes up to the safe version: ${f.impact_summary}.`);
  steps.push('A separate checker (the Critic) confirmed every number and claim shown here comes from those records.');
  return `<details class="v2-proof"><summary>How HERMES checked this</summary><ol>${steps.map((x) => `<li>${escapeHtml(x)}</li>`).join('')}</ol></details>`;
}

const VERDICT_TONE = { 'Safe to merge': 'good', 'Review needed': 'fair', 'Breaks tests': 'poor' };

/** Pure: result of testing a card's fix in a private copy of the project. */
export function renderProof(p) {
  if (!p) return '';
  const t = (x) => (!x || x.passed === null || x.passed === undefined ? 'no tests' : `${x.passed} passed${x.failed ? `, ${x.failed} failed` : ''}`);
  const tone = VERDICT_TONE[p.verdict] || 'fair';
  return `<div class="v2-proofres v2-proofres-${tone}" role="status">
    <p><b class="v2-verdict">${escapeHtml(p.verdict || 'Review needed')}</b> ${escapeHtml(p.reason || '')}</p>
    ${p.ok ? `<p class="v2-muted">Tests: ${escapeHtml(t(p.tests_before))} before → ${escapeHtml(t(p.tests_after))} after · build ${escapeHtml(p.build_after || '')} · ${escapeHtml(String(p.seconds || ''))} s · your folder was not touched</p>` : ''}
    ${ensureArray(p.newly_failing).length ? `<p>Now failing: ${ensureArray(p.newly_failing).map((n) => `<code>${escapeHtml(n)}</code>`).join(' ')}</p>` : ''}
    ${p.log_tail ? `<details><summary>See the test output</summary><pre class="v2-log">${escapeHtml(p.log_tail)}</pre></details>` : ''}
  </div>`;
}

/** Pure: only the command part of an action ("Update x to 2: pip install -U x" -> "pip install -U x"). */
export function commandOf(doThis) {
  const t = String(doThis || '');
  const m = t.match(/:\s*((?:pip|npm|npx|yarn|pnpm|mvn|gradle|poetry|uv|cargo|go)\s.+)$/);
  if (m) return m[1].trim();
  const bt = t.match(/`([^`]+)`/);
  return bt ? bt[1] : t;
}

/** Pure: "Will updating break anything?" from a fix test result, else the release-note evidence, else nothing. */
export function upgradeRisk(c) {
  const p = c.proof;
  if (p && p.ok && p.tests_after && p.tests_after.passed !== null && p.tests_after.passed !== undefined) {
    return p.verdict === 'Breaks tests' ? `Tested: ${p.tests_after.failed || 0} of your tests fail after the update.`
      : `Tested: your ${p.tests_after.passed} tests still pass after the update.`;
  }
  if (p && p.verdict) return `Tested: ${p.verdict.toLowerCase()}. ${p.reason || ''}`.trim();
  return (c.facts || {}).upgrade_risk || '';
}

/** Pure: one contract card. */
export function renderContractCard(c, { compact = false, index = 0 } = {}) {
  const sev = ['critical', 'high', 'plan', 'fyi'].includes(c.severity) ? c.severity : 'plan';
  const evidence = ensureArray(c.evidence).slice(0, 6).map((e) => `<li><a href="${escapeHtml(e.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(e.title)}</a><span class="v2-src">${escapeHtml(e.source || hostOf(e.url))}</span></li>`).join('');
  const sites = [...new Set(ensureArray(c.call_sites).map((x) => String(x)))].filter((x) => !String(c.why_it_matters || '').includes(x.split(':')[0])).slice(0, 4).map((s) => `<code>${escapeHtml(s)}</code>`).join(' ');
  const since = relDays(c.first_seen);
  const actions = compact ? '' : `<div class="v2-card-actions">
      ${c.patch ? `<button class="btn btn-secondary v2-prove" data-card="${escapeHtml(c.id)}" type="button">${c.proof ? 'Test the fix again' : 'Test this fix'}</button>
      <button class="btn btn-primary v2-approve" data-card="${escapeHtml(c.id)}" type="button">Create fix branch</button>` : ''}
      <button class="btn btn-secondary v2-copy" data-copy="${escapeHtml(commandOf(c.do_this))}" type="button">Copy command</button>
      <button class="btn btn-ghost v2-dismiss" data-card="${escapeHtml(c.id)}" type="button">Dismiss</button>
      <span class="v2-action-status" aria-live="polite"></span>
    </div>`;
  return `<article class="v2-card v2-sev-${sev}${compact ? ' is-compact' : ''}" data-card-id="${escapeHtml(c.id)}" style="--i:${index}">
    <header class="v2-card-head">
      <span class="v2-sev">${sevWord(sev)}</span>
      <span class="v2-kind">${escapeHtml(KIND_WORDS[c.kind] || 'Finding')}</span>
      <span class="v2-project">${escapeHtml(c.project)}</span>
      ${c.effort ? `<span class="v2-effort" title="Estimated time to fix">${escapeHtml(c.effort.replace('~', 'about '))} to fix</span>` : ''}
      ${since ? `<span class="v2-since">${escapeHtml(since)}</span>` : ''}
      ${(c.facts || {}).exploitation ? `<span class="v2-exploit v2-exploit-${escapeHtml(String((c.facts || {}).exploitation).split(' ')[0].toLowerCase())}">${escapeHtml(c.facts.exploitation)}</span>` : ''}
    </header>
    <h3 class="v2-card-title">${escapeHtml(c.headline)}</h3>
    <dl class="v2-contract">
      <div><dt>Where</dt><dd>${escapeHtml(c.your_project)}</dd></div>
      <div><dt>What is wrong</dt><dd>${escapeHtml(c.found)}</dd></div>
      <div><dt>Why it matters to you</dt><dd>${escapeHtml(c.why_it_matters)}${sites ? `<span class="v2-sites">${sites}</span>` : ''}</dd></div>
      ${upgradeRisk(c) ? `<div><dt>Will updating break anything?</dt><dd>${escapeHtml(upgradeRisk(c))}</dd></div>` : ''}
      <div class="v2-do"><dt>What to do</dt><dd><code class="v2-cmd">${escapeHtml(c.do_this)}</code></dd></div>
    </dl>
    ${compact ? '' : `<div class="v2-proof-slot" data-card="${escapeHtml(c.id)}">${renderProof(c.proof)}</div>`}
    ${compact ? '' : renderProofTrail(c)}
    ${ensureArray((c.facts || {}).packages).length > 3 ? `<details class="v2-allpk"><summary>Show all ${ensureArray(c.facts.packages).length} packages</summary><ul>${ensureArray(c.facts.packages).map((pk, i) => {
      const chain = String(ensureArray((c.facts || {}).reach)[i] || '').replace(/^shipped:\s*|^dev:\s*/, '').replace(/->/g, '→');
      return `<li><code>${escapeHtml(pk)}</code>${chain && chain.includes('→') ? ` <span class="v2-muted">pulled in by ${escapeHtml(chain)}</span>` : ''}</li>`;
    }).join('')}</ul></details>` : ''}
    ${evidence ? `<details class="v2-evidence"><summary>Sources (${ensureArray(c.evidence).length})</summary><ul>${evidence}</ul></details>` : ''}
    ${actions}
  </article>`;
}

/** Pure: the run strip under the brief. */
export function renderRunStrip(run) {
  if (!run) return '';
  const when = run.finished_at ? new Date(run.finished_at).toLocaleString() : 'not yet';
  const secs = run.duration_ms ? Math.round(run.duration_ms / 1000) : null;
  const unchecked = ensureArray(run.unchecked);
  const llm = run.llm || {};
  const providers = ensureArray(run.llm_providers);
  return `<section class="v2-runstrip" aria-label="Last run">
    <span><b>Last run</b> ${escapeHtml(when)}${secs !== null ? ` · ${secs} s` : ''}</span>
    <span><b>Projects</b> ${ensureArray(run.projects).length}</span>
    <span><b>Wording</b> ${providers.length ? escapeHtml(providers.join(', ')) : 'deterministic (no keys)'}${llm.calls ? ` · ${llm.calls} LLM calls today` : ''}</span>
    ${unchecked.length
      ? `<details class="v2-unchecked"><summary>${unchecked.length} source${unchecked.length === 1 ? '' : 's'} could not be checked</summary><ul>${unchecked.slice(0, 30).map((u) => `<li>${escapeHtml(u)}</li>`).join('')}</ul></details>`
      : '<span class="v2-ok">All sources checked</span>'}
    <a href="#/agents">Agent trace</a>
  </section>`;
}

/** Pure: whole brief body. */
export function renderBriefBody(b) {
  if (!b || b.empty) {
    return `<div class="v2-empty"><h2>No brief yet</h2><p>${escapeHtml((b && b.reason) || 'HERMES has not scanned your projects yet.')}</p>
      <p>Add projects under <a href="#/projects">My Projects</a>, then press <b>Sync</b>.</p></div>`;
  }
  const doToday = ensureArray(b.do_today);
  const worth = ensureArray(b.worth_knowing);
  return `<p class="v2-greeting">${escapeHtml(b.greeting || '')}</p>
    <section aria-labelledby="v2-do-h"><h2 id="v2-do-h" class="v2-section-title">Do today</h2>
      ${doToday.length ? `<div class="v2-card-list">${doToday.map((c, i) => renderContractCard(c, { index: i })).join('')}</div>`
        : '<p class="v2-muted">Nothing urgent. Your shipped code has no critical or high findings right now.</p>'}
    </section>
    <section aria-labelledby="v2-worth-h"><details class="v2-worth"${doToday.length ? '' : ' open'}><summary><h2 id="v2-worth-h" class="v2-section-title">Worth knowing <span class="v2-count">${worth.length}</span></h2></summary>
      <div class="v2-card-list is-compact">${worth.map((c, i) => renderContractCard(c, { compact: true, index: i })).join('')}</div></details>
    </section>
    ${renderRunStrip(b.run)}`;
}

function bindCardActions(root, onChange) {
  root.querySelectorAll('.v2-prove').forEach((btn) => btn.addEventListener('click', async () => {
    const id = btn.getAttribute('data-card');
    const slot = root.querySelector(`.v2-proof-slot[data-card="${CSS.escape ? CSS.escape(id) : id}"]`);
    btn.disabled = true;
    const show = (stage) => { if (slot) slot.innerHTML = `<div class="v2-proofres v2-proofres-fair" role="status"><p><b>Testing the fix…</b> ${escapeHtml(stage || '')}</p><p class="v2-muted">HERMES copies your project to a private folder, installs the new version and runs your tests before and after. Your folder is never changed.</p></div>`; };
    try {
      let job = await api.proveFix(id);
      show(job.stage);
      while (job && job.state === 'running') {
        await new Promise((r) => setTimeout(r, 1500));
        if (!btn.isConnected) return;
        job = await api.getProof(id);
        show(job.stage);
      }
      if (slot) slot.innerHTML = renderProof(job && job.result);
    } catch (e) {
      if (slot) slot.innerHTML = renderProof({ verdict: 'Review needed', reason: `Could not start the test: ${e.message}` });
    } finally {
      btn.disabled = false;
      btn.textContent = 'Test the fix again';
    }
  }));
  root.querySelectorAll('.v2-copy').forEach((btn) => btn.addEventListener('click', async () => {
    const status = btn.parentElement.querySelector('.v2-action-status');
    try { await navigator.clipboard.writeText(btn.getAttribute('data-copy')); if (status) status.textContent = 'Copied.'; } catch { if (status) status.textContent = 'Copy failed: select the text instead.'; }
  }));
  root.querySelectorAll('.v2-approve').forEach((btn) => btn.addEventListener('click', async () => {
    const status = btn.parentElement.querySelector('.v2-action-status');
    btn.disabled = true;
    if (status) status.textContent = 'Creating a local branch…';
    try {
      const r = await api.approveCard(btn.getAttribute('data-card'));
      if (status) status.textContent = r && r.ok ? `Created ${r.branch} (local only, nothing pushed).` : `Could not create branch: ${(r && r.error) || 'unknown error'}`;
    } catch (e) {
      if (status) status.textContent = `Could not create branch: ${e.message}`;
      btn.disabled = false;
    }
  }));
  root.querySelectorAll('.v2-dismiss').forEach((btn) => btn.addEventListener('click', async () => {
    try { await api.dismissCard(btn.getAttribute('data-card')); const card = btn.closest('.v2-card'); if (card) card.remove(); if (onChange) onChange(); } catch { /* keep card */ }
  }));
}

/** Sync button: starts a run, shows elapsed time, refreshes when done (never a dead end). */
export function formatElapsed(s) {
  const n = Math.max(0, Math.floor(Number(s) || 0));
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
}

function mountSync(btn, onDone) {
  if (!btn) return () => {};
  let timer = null;
  let stopped = false;
  const label = btn.textContent;
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    btn.textContent = 'Starting…';
    try {
      const r = await api.startAgentsRun({});
      const id = r.batch_id;
      const t0 = Date.now() - (Number(r.elapsed_s) || 0) * 1000;
      const tick = async () => {
        if (stopped) return;
        btn.textContent = `Syncing · ${formatElapsed((Date.now() - t0) / 1000)}`;
        try {
          const run = await api.getAgentRun(id);
          if (run.status !== 'running') {
            btn.textContent = run.status === 'completed' ? 'Updated just now' : `Run ${run.status}`;
            btn.disabled = false;
            setTimeout(() => { btn.textContent = label; }, 4000);
            onDone();
            return;
          }
        } catch { /* keep polling */ }
        timer = setTimeout(tick, 3000);
      };
      tick();
    } catch (e) {
      btn.textContent = label;
      btn.disabled = false;
      btn.insertAdjacentHTML('afterend', `<span class="v2-muted"> Could not start: ${escapeHtml(e.message)}</span>`);
    }
  });
  return () => { stopped = true; if (timer) clearTimeout(timer); };
}

function header(eyebrow, title, lead, withSync = true) {
  return `<div class="page-header-container v2-header">
      <div><span class="eyebrow">${escapeHtml(eyebrow)}</span><h1>${escapeHtml(title)}</h1><p class="lead">${escapeHtml(lead)}</p></div>
      <div class="page-header-meta v2-header-meta"><span class="v2-live" aria-live="polite"><i></i>Auto-sync</span>${withSync ? '<button class="btn btn-secondary v2-sync" type="button" title="Run every agent now (normally not needed)">Sync now</button>' : ''}</div>
    </div>`;
}

/** Pure: words for the live chip from /v2/sync/status. */
export function renderLiveChip(st) {
  if (!st) return '<i></i>Auto-sync';
  if (!st.enabled) return '<i class="is-off"></i>Auto-sync off';
  const pending = ensureArray(st.projects).filter((p) => p.pending).length;
  const b = st.brief || {};
  const age = b.age_min === null || b.age_min === undefined ? '' : b.age_min < 1 ? 'just now' : b.age_min < 60 ? `${b.age_min} min ago` : `${Math.round(b.age_min / 60)} h ago`;
  return `<i class="is-${escapeHtml(b.tone || 'good')}"></i>Auto-sync · ${pending ? `${pending} change${pending === 1 ? '' : 's'} settling` : `${escapeHtml(b.word || 'Fresh')}${age ? ` · ${age}` : ''}`}`;
}

let liveSource = null;
/** Keep the page live: update the chip, and re-render when the Synchronizer changes something. */
function goLive(container, rerender) {
  const chip = container.querySelector('.v2-live');
  let timer = null;
  let pendingRender = null;
  const startHash = typeof location !== 'undefined' ? location.hash : '';
  // A page may only redraw itself while it is still the page on screen (prevents one tab painting over another).
  const stillHere = () => container.isConnected !== false && (typeof location === 'undefined' || location.hash === startHash);
  const refreshChip = async () => {
    if (!stillHere()) { stop(); return; }
    try { if (chip) chip.innerHTML = renderLiveChip(await api.getSyncStatus()); } catch { /* offline: keep last */ }
  };
  refreshChip();
  timer = setInterval(refreshChip, 10000);
  if (liveSource) { liveSource.close(); liveSource = null; }
  if (typeof EventSource !== 'undefined') {
    try {
      const base = (typeof localStorage !== 'undefined' && localStorage.getItem('hermes_api_url')) || 'http://127.0.0.1:8765';
      liveSource = new EventSource(`${base.replace(/\/+$/, '')}/v2/events`);
      liveSource.addEventListener('sync', (ev) => {
        let e = {};
        try { e = JSON.parse(ev.data); } catch { /* ignore */ }
        refreshChip();
        if (['change_seen', 'early_cutoff'].includes(e.kind)) return;  // nothing visible changed
        clearTimeout(pendingRender);
        pendingRender = setTimeout(() => {
          if (!stillHere()) { stop(); return; }
          const note = document.createElement('div');
          note.className = 'v2-toast';
          note.setAttribute('role', 'status');
          note.textContent = `${e.project === '*' ? 'HERMES' : e.project} updated: ${e.message || ''}`;
          document.body.appendChild(note);
          setTimeout(() => note.remove(), 5000);
          rerender();
        }, 800);
      });
    } catch { /* EventSource unavailable: the chip still polls */ }
  }
  function stop() { clearInterval(timer); clearTimeout(pendingRender); if (liveSource) { liveSource.close(); liveSource = null; } }
  return stop;
}

function failState(err) {
  if (err && err.isTimeout) {
    return renderErrorState('HERMES is taking longer than usual', 'It is still connected, but this answer took too long (usually a slow free AI model). Try again in a moment.', 'h2');
  }
  if (err && (err.isNetworkError || err.status === 0)) return renderOfflineState('http://127.0.0.1:8765', err.message, 'h2');
  return renderErrorState('Could not load this page', err && err.message ? err.message : 'Something went wrong.', 'h2');
}

export async function renderBriefView(container, store) {
  container.innerHTML = `<div class="v2-view">${header('Across your projects', 'Today', 'At most three things worth doing today, each with how HERMES checked it.')}
    <div id="v2-region">${renderLoadingState('Loading your brief…', 'h2')}</div></div>`;
  const reload = () => renderBriefView(container, store);
  const stopSync = mountSync(container.querySelector('.v2-sync'), reload);
  const stopLive = goLive(container, reload);
  container._viewCleanup = () => { stopSync(); stopLive(); };
  try {
    const b = await api.getBriefToday();
    store.setConnection('healthy');
    const region = container.querySelector('#v2-region');
    if (b.empty) {
      let registered = [];
      try { registered = ensureArray((await api.getV2Projects()).projects); } catch { /* keep empty */ }
      if (!registered.length) { mountWelcome(region, reload); return; }
      mountWelcome(region, reload, registered[0].project);
      return;
    }
    region.innerHTML = renderBriefBody(b);
    bindCardActions(region);
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
}

/** Pure: the three-step first-run screen. step: 1 pick, 2 reading, 3 result. */
export function renderWelcome(step, info = {}) {
  const dot = (n) => `<li class="v2-step${step === n ? ' is-now' : step > n ? ' is-done' : ''}"><span>${step > n ? '✓' : n}</span>${['Pick a project folder', 'HERMES reads it', 'What to do'][n - 1]}</li>`;
  let body = '';
  if (step === 1) {
    body = `<p>Choose the folder of a project you work on. HERMES only reads it: it never changes your files and nothing leaves your computer except package names it looks up.</p>
      <button class="btn btn-primary" id="v2-welcome-pick" type="button">Pick a project folder</button>
      <p class="v2-muted" id="v2-welcome-err" role="alert">${escapeHtml(info.error || '')}</p>`;
  } else if (step === 2) {
    body = `<p><b>Reading ${escapeHtml(info.project || 'your project')}…</b></p>
      <ul class="v2-welcome-log">${ensureArray(info.events).map((e) => `<li>${escapeHtml(e)}</li>`).join('') || '<li>Starting…</li>'}</ul>
      <p class="v2-muted">This usually takes under a minute. You can leave this page; it keeps going.</p>`;
  } else {
    body = `${renderDeployBadge(info.deploy)}
      ${ensureArray(info.cards).length ? `<div class="v2-card-list">${ensureArray(info.cards).slice(0, 3).map((c, i) => renderContractCard(c, { index: i, compact: i > 0 })).join('')}</div>`
        : '<p>Nothing needs fixing right now.</p>'}
      <p><button class="btn btn-secondary" id="v2-welcome-more" type="button">Add another project</button> <a class="btn btn-ghost" href="#/brief" id="v2-welcome-done">Go to Today</a></p>`;
  }
  return `<section class="v2-welcome" aria-label="Get started"><h2 class="v2-welcome-title">${step === 3 ? `Here is ${escapeHtml(info.project || 'your project')}` : 'Welcome to HERMES'}</h2>
    <ol class="v2-steps">${dot(1)}${dot(2)}${dot(3)}</ol>${body}</section>`;
}

function mountWelcome(region, reload, existing = null) {
  const show = (step, info) => { region.innerHTML = renderWelcome(step, info); wire(step, info); };
  const follow = async (name) => {
    const seen = [];
    for (let i = 0; i < 120; i += 1) {  // up to ~3 minutes
      if (!region.isConnected) return;
      try {
        const st = await api.getSyncStatus();
        ensureArray(st.events).filter((e) => e.project === name || e.project === '*').reverse().forEach((e) => { if (!seen.includes(e.message)) seen.push(e.message); });
        const row = ensureArray(st.projects).find((p) => p.project === name);
        show(2, { project: name, events: seen.slice(-6) });
        if (row && row.updated_at && !/waiting/.test(row.last_reason || '')) {
          const p = await api.getV2Project(name);
          show(3, { project: name, deploy: p.deploy, cards: ensureArray(p.cards).filter((c) => c.kind !== 'match') });
          return;
        }
      } catch { /* keep polling */ }
      await new Promise((r) => setTimeout(r, 1500));
    }
    reload();
  };
  const wire = (step) => {
    if (step === 1) {
      const btn = region.querySelector('#v2-welcome-pick');
      if (btn) btn.addEventListener('click', async () => {
        btn.disabled = true;
        btn.textContent = 'Waiting for the folder window…';
        try {
          await ensureSessionToken();
          const pick = await api.selectFolder();
          if (!pick || pick.cancelled || !pick.selection_token) { show(1, {}); return; }
          const name = pick.folder_name || 'my-project';
          await api.addProject({ name, description: '', folder_selection_token: pick.selection_token });
          show(2, { project: name, events: ['Project added'] });
          follow(name);
        } catch (e) {
          show(1, { error: `Could not add the folder: ${e.message || e}` });
        }
      });
    }
    if (step === 3) {
      bindCardActions(region);
      const more = region.querySelector('#v2-welcome-more');
      if (more) more.addEventListener('click', () => show(1, {}));
    }
  };
  if (existing) { show(2, { project: existing, events: ['Project found, reading it now'] }); follow(existing); } else show(1, {});
}

/** Pure: project tiles. */
export function renderTiles(projects) {
  const list = ensureArray(projects);
  if (!list.length) return '<p class="v2-muted">No projects scanned yet. Press Sync.</p>';
  return `<div class="v2-tiles">${list.map((t) => {
    const summary = Array.isArray(t.summary) ? t.summary.map((s) => s.text).join(' ') : (t.summary || '');
    const state = t.critical ? 'critical' : t.high ? 'high' : 'ok';
    return `<a class="v2-tile v2-tile-${state}" href="#/health?project=${encodeURIComponent(t.project)}">
      <span class="v2-tile-name">${escapeHtml(t.project)}</span>
      ${t.deploy ? `<span class="v2-tile-deploy">${renderDeployBadge(t.deploy)}</span>` : ''}
      <span class="v2-tile-counts">${t.deploy ? '' : ratingChip(projectGrade([t.critical ? 'critical' : '', t.high ? 'high' : '', t.cards ? 'plan' : 'ok']))} <b>${Number(t.critical) || 0}</b> fix now · <b>${Number(t.high) || 0}</b> fix soon · ${Number(t.cards) || 0} to review</span>
      <span class="v2-tile-summary">${escapeHtml(summary.slice(0, 180))}</span>
      ${t.last_scan ? `<span class="v2-tile-scan">scanned ${escapeHtml(new Date(t.last_scan).toLocaleDateString())}</span>` : ''}
    </a>`;
  }).join('')}</div>`;
}

/** Pure: dossier section, in the Interpreter's words (file paths only as evidence). */
export function renderDossier(d) {
  const interp = d.interpretation || {};
  const syn = ensureArray(d.synthesis && d.synthesis.sentences);
  const what = interp.summary ? escapeHtml(interp.summary)
    : (syn.length ? syn.map((s) => escapeHtml(s.text)).join(' ')
      : (d.summary ? escapeHtml(d.summary) : 'HERMES could not find a description. Add a short first paragraph to the README and it will appear here within seconds.'));
  const feats = ensureArray(interp.features);
  const KINDW = { feature: 'Feature', api: 'API', ui: 'Interface', data: 'Data', agent: 'Agent', integration: 'Integration' };
  const featHtml = feats.length
    ? `<div class="v2-features">${feats.map((f) => `<article class="v2-feature v2-feat-${escapeHtml(f.kind)}">
        <span class="v2-feat-kind">${escapeHtml(KINDW[f.kind] || 'Feature')}</span>
        <h4>${escapeHtml(f.name)}</h4><p>${escapeHtml(f.description)}</p>
        ${ensureArray(f.evidence).length ? `<details><summary>Where in the code</summary>${ensureArray(f.evidence).map((e) => `<code>${escapeHtml(e)}</code>`).join(' ')}</details>` : ''}
      </article>`).join('')}</div>`
    : (ensureArray(d.capabilities).length
      ? `<p class="v2-muted">From the README (HERMES could not yet tie these to code):</p><ul class="v2-readme-points">${ensureArray(d.capabilities).slice(0, 6).map((c) => `<li>${escapeHtml(c.text)}</li>`).join('')}</ul>`
      : '<p class="v2-muted">HERMES could not list features yet: there are no README bullet points and no recognisable routes, screens or agents in the code.</p>');
  const chips = [...ensureArray(d.infra), ...ensureArray(d.stack)].filter((v, i, a) => a.indexOf(v) === i)
    .map((x) => `<span class="v2-chip">${escapeHtml(x)}</span>`).join('');
  const unknowns = ensureArray(d.unknowns).map((u) => `<li>${escapeHtml(String(u).replace(/`/g, ''))}</li>`).join('');
  const by = String(interp.produced_by || '').includes('deterministic') || !interp.produced_by ? 'read from the code' : `written by ${escapeHtml(interp.produced_by.split(':')[1] || 'AI')} and checked against the code`;
  return `<section class="v2-dossier"><h2 class="v2-section-title">What it is</h2>
      <p class="v2-what">${what}</p><div class="v2-chips">${chips}</div>
      <h3>What it does <span class="v2-by">${by}</span></h3>${featHtml}
      <h3>How it fits together</h3>${ensureArray((interp.architecture || {}).edges).length >= 1 ? renderTopology(interp.architecture) : '<p class="v2-muted">Not enough structure in the code to draw a trustworthy diagram, so HERMES draws none rather than guess.</p>'}
      ${unknowns ? `<details class="v2-unknowns"><summary>What HERMES could not determine</summary><ul>${unknowns}</ul></details>` : ''}
    </section>`;
}

/** Pure: projects-like-yours matrix and matches. */
export function renderMatches(matches, comparison, rejectedCount = 0) {
  const ms = ensureArray(matches);
  if (!ms.length) return `<p class="v2-muted">No close matches yet${rejectedCount ? ` (${rejectedCount} candidates were rejected as not relevant)` : ''}.</p>`;
  const cols = ensureArray(comparison && comparison.columns);
  const matrix = cols.length ? `<div class="v2-table-wrap"><table class="v2-matrix"><caption>Feature comparison (terms found in each project's description)</caption>
      <thead><tr><th scope="col">Feature</th>${cols.map((c) => `<th scope="col">${escapeHtml(c)}</th>`).join('')}</tr></thead>
      <tbody>${ensureArray(comparison.rows).map((r) => `<tr><th scope="row">${escapeHtml(r.feature)}</th>${cols.map((c) => `<td>${r[c] ? '<span class="v2-yes">yes</span>' : '<span class="v2-no">no</span>'}</td>`).join('')}</tr>`).join('')}</tbody></table></div>` : '';
  const list = ms.map((m) => `<li class="v2-match"><a href="${escapeHtml(m.candidate.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(m.candidate.name)}</a>
      <span class="v2-src">${escapeHtml(m.candidate.source)}</span>
      <p><b>You:</b> ${escapeHtml(ensureArray(m.your_side)[0] || '')}<br><b>They:</b> ${escapeHtml(ensureArray(m.their_side)[0] || '')}</p>
      <p class="v2-muted">${escapeHtml(m.reason || '')}</p>
      ${ensureArray(m.worth_borrowing).length ? `<p><b>Worth borrowing:</b> ${ensureArray(m.worth_borrowing).map(escapeHtml).join('; ')}</p>` : ''}</li>`).join('');
  return `${matrix}<ul class="v2-matches">${list}</ul>`;
}

async function renderProjectPage(container, name) {
  const region = container.querySelector('#v2-region');
  const p = await api.getV2Project(name);
  const charts = Object.fromEntries(ensureArray(p.charts).map((c) => [c.id, c]));
  const deps = ensureArray(p.dossier.dependencies).map((d) => d.name);
  const dep = p.deploy ? `<div class="v2-page-deploy">${renderDeployBadge(p.deploy)}</div>` : '';
  const pid = p.project_id;
  region.innerHTML = `${dep}<p class="v2-crumbs"><a href="#/health">← All projects</a>${pid ? ` · <a href="#/projects/${encodeURIComponent(pid)}">Folder, scans and settings →</a>` : ''}</p>
    <h2 class="v2-project-name">${escapeHtml(name)}</h2>
    ${renderDossier(p.dossier)}
    <section><h2 class="v2-section-title">Open findings</h2><div class="v2-card-list">${ensureArray(p.cards).map((c, i) => renderContractCard(c, { index: i, compact: c.severity === 'fyi' })).join('') || '<p class="v2-muted">No open findings.</p>'}</div></section>
    <section class="v2-grid2">
      ${chartBlock(charts[`${name}:deps`], { height: 420 })}
      ${chartBlock(charts[`${name}:advisories`])}
    </section>
    ${chartBlock(charts[`${name}:freshness`], { height: 380 })}
    <section class="v2-upgrade"><h2 class="v2-section-title">Upgrade simulator</h2>
      <label for="v2-up-pkg">Dependency</label>
      <select id="v2-up-pkg"><option value="">Choose a dependency…</option>${deps.map((d) => `<option>${escapeHtml(d)}</option>`).join('')}</select>
      <div id="v2-up-out" aria-live="polite"></div></section>
    <section><h2 class="v2-section-title">Projects like yours</h2>${renderMatches(p.matches, p.comparison, p.rejected_matches)}</section>
    ${pid ? '<section><h2 class="v2-section-title">News about the tools it uses</h2><div id="v2-news" aria-live="polite"><p class="v2-muted">Loading…</p></div></section>' : ''}`;
  bindCardActions(region);
  if (pid) {
    api.getProjectIntelligence(pid).then((intel) => {
      const box = region.querySelector('#v2-news');
      if (box) box.innerHTML = renderProjectNews(intel);
    }).catch(() => { const box = region.querySelector('#v2-news'); if (box) box.innerHTML = '<p class="v2-muted">News could not be loaded right now.</p>'; });
  }
  await mountCharts(region, charts);
  const sel = region.querySelector('#v2-up-pkg');
  sel.addEventListener('change', async () => {
    const out = region.querySelector('#v2-up-out');
    if (!sel.value) { out.innerHTML = ''; return; }
    out.innerHTML = renderLoadingState('Reading release history…', 'h3');
    try {
      const u = await api.getUpgradePlan(name, sel.value);
      if (!u.available) { out.innerHTML = `<p class="v2-muted">${escapeHtml(u.reason || 'Not available.')}</p>`; return; }
      out.innerHTML = `<p><b>${escapeHtml(u.package)}</b>: ${escapeHtml(u.current || '?')} → ${escapeHtml(u.target || '?')} (latest ${escapeHtml(u.latest || '?')}) · effort <b>${escapeHtml(u.effort)}</b> · ${Number(u.breaking_releases) || 0} breaking release(s)</p>
        ${ensureArray(u.call_sites).length ? `<p>Your code that uses it: ${ensureArray(u.call_sites).map((s) => `<code>${escapeHtml(s)}</code>`).join(' ')}</p>` : ''}
        ${chartBlock(u.chart, { height: 300 })}`;
      await mountCharts(out, { [u.chart.id]: u.chart });
    } catch (e) {
      out.innerHTML = failState(e);
    }
  });
}

const DIMS = [
  { key: 'security', label: 'Security', help: 'Known security holes in packages your app uses' },
  { key: 'freshness', label: 'Up to date', help: 'Packages that have not had a new version in over a year' },
  { key: 'maintenance', label: 'Still supported', help: 'Packages their authors have stopped looking after' },
  { key: 'license', label: 'Licence', help: 'Licences that limit how you can share your project' },
];
const LEVEL_WORD = { ok: 'All clear', fyi: 'Worth a look', plan: 'Plan a fix', high: 'Fix soon', critical: 'Fix now' };
const LEVEL_ORDER = ['critical', 'high', 'plan', 'fyi', 'ok'];

/** Pure: the one project grade used on every page (worst problem in what ships decides it). */
export function projectGrade(levels) {
  const worst = LEVEL_ORDER.find((l) => ensureArray(levels).includes(l)) || 'ok';
  return {
    critical: { word: 'At risk', tone: 'poor', note: 'Something your app uses has a serious problem that can be reached. Fix it today.' },
    high: { word: 'Needs attention', tone: 'fair', note: 'A real problem in a package your app uses. Fix it this week.' },
    plan: { word: 'Fine for now', tone: 'good', note: 'Nothing urgent. A few things to plan.' },
    fyi: { word: 'Healthy', tone: 'excellent', note: 'Nothing to fix. Only notes.' },
    ok: { word: 'Healthy', tone: 'excellent', note: 'Nothing to fix.' },
  }[worst];
}

function cellText(r, key) {
  const c = r.counts || {};
  if (!r.checked && c.dependencies === undefined) return 'not checked yet';
  const n = Number(c[key]) || 0;
  const dev = Number((c.dev || {})[key]) || 0;
  if (n) return key === 'freshness' ? `${n} old package${n === 1 ? '' : 's'}` : `${n} problem${n === 1 ? '' : 's'}`;
  if (dev) return `${dev} in build tools only`;
  // Never show a warning colour next to "nothing found": the rating came from data the count does not cover.
  if (r[key] && r[key] !== 'ok') return 'select to see why';
  return 'nothing found';
}

/** Pure: interactive health matrix (click a cell for the reasons). */
export function renderHealthMatrix(table) {
  const rows = ensureArray(table);
  if (!rows.length) return '';
  return `<section class="v2-matrix-card" aria-label="Project health matrix">
    <div class="v2-hm-head"><span></span>${DIMS.map((d) => `<span title="${escapeHtml(d.help)}">${d.label}<small>${escapeHtml(d.help)}</small></span>`).join('')}</div>
    ${rows.map((r, ri) => `<div class="v2-hm-row">
      <a class="v2-hm-name" href="#/health?project=${encodeURIComponent(r.project)}">${escapeHtml(r.project)}<small>${r.deploy ? ratingChip({ word: r.deploy.word, tone: r.deploy.tone, note: r.deploy.reason }, Number((r.counts || {}).dependencies) ? `${Number(r.counts.dependencies)} packages` : 'packages not checked yet') : ratingChip(projectGrade(DIMS.map((d) => r[d.key])), Number((r.counts || {}).dependencies) ? `${Number(r.counts.dependencies)} packages` : 'packages not checked yet')}</small></a>
      ${DIMS.map((d) => {
        const lvl = r[d.key] || 'ok';
        return `<button type="button" class="v2-hm-cell v2-lvl-${escapeHtml(lvl)}" data-row="${ri}" data-dim="${d.key}" aria-expanded="false">
          <b>${LEVEL_WORD[lvl] || lvl}</b><span>${escapeHtml(cellText(r, d.key))}</span></button>`;
      }).join('')}
      <div class="v2-hm-detail" id="v2-hm-detail-${ri}" hidden></div>
    </div>`).join('')}
    <p class="v2-muted v2-hm-hint">Select any cell to see exactly why it has that rating.</p>
  </section>`;
}

export function renderHealthDetail(row, dim) {
  const d = DIMS.find((x) => x.key === dim);
  const items = ensureArray(((row || {}).why || {})[dim]);
  if (!items.length) return `<p><b>${escapeHtml(row.project)} · ${d.label}:</b> nothing found. ${escapeHtml(d.help)}.</p>`;
  return `<p><b>${escapeHtml(row.project)} · ${d.label}</b> (${escapeHtml(d.help.toLowerCase())})</p>
    <ul>${items.map((it) => `<li><span class="v2-sev-dot v2-sevbg-${escapeHtml(it.severity)}"></span>${escapeHtml(it.headline)}${it.do_this ? ` <span class="v2-muted">→ ${escapeHtml(it.do_this)}</span>` : ''}${it.exposure === 'dev' ? ' <span class="v2-muted">(build/test only)</span>' : ''}</li>`).join('')}</ul>`;
}

function bindMatrix(root, rows) {
  root.querySelectorAll('.v2-hm-cell').forEach((btn) => btn.addEventListener('click', () => {
    const ri = Number(btn.getAttribute('data-row'));
    const panel = root.querySelector(`#v2-hm-detail-${ri}`);
    const open = btn.getAttribute('aria-expanded') === 'true';
    root.querySelectorAll(`.v2-hm-cell[data-row="${ri}"]`).forEach((b) => b.setAttribute('aria-expanded', 'false'));
    if (open) { panel.hidden = true; return; }
    btn.setAttribute('aria-expanded', 'true');
    panel.innerHTML = renderHealthDetail(rows[ri], btn.getAttribute('data-dim'));
    panel.hidden = false;
  }));
}

export async function renderHealthView(container, store, params = {}) {
  container.innerHTML = `<div class="v2-view">${header('Dependencies, freshness, licenses', 'Project health', 'What each project is, what it depends on, and what needs attention.')}
    <div id="v2-region">${renderLoadingState('Loading project health…', 'h2')}</div></div>`;
  const reload = () => renderHealthView(container, store, params);
  const stopSync = mountSync(container.querySelector('.v2-sync'), reload);
  const stopLive = goLive(container, reload);
  container._viewCleanup = () => { stopSync(); stopLive(); };
  try {
    if (params.project) {
      await renderProjectPage(container, params.project);
      return;
    }
    const data = await api.getV2Projects();
    store.setConnection('healthy');
    const region = container.querySelector('#v2-region');
    const rows = ensureArray(data.heatmap && data.heatmap.table);
    region.innerHTML = `${renderHealthMatrix(rows)}${renderTiles(data.projects)}`;
    bindMatrix(region, rows);
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
}

export const RINGS = [
  { key: 'adopt', label: 'Adopt', help: 'Directly useful and mature: worth using now.' },
  { key: 'trial', label: 'Trial', help: 'Close overlap with one of your projects: spend an hour trying its approach.' },
  { key: 'assess', label: 'Assess', help: 'Partly related, or research: read it and decide later.' },
  { key: 'hold', label: 'Hold', help: 'Looked related but risky or unmaintained: not now.' },
];
export const QUADRANTS = [
  { key: 'projects', label: 'Similar projects', help: 'Other repos solving a problem like yours' },
  { key: 'tools', label: 'Tools & libraries', help: 'Things you could build on' },
  { key: 'research', label: 'Research', help: 'Papers related to your work' },
];

/** Pure: the radar drawing with numbered dots (labels live in the list, so nothing overlaps). */
export function renderRadarSvg(entries) {
  const list = ensureArray(entries);
  const cx = 260; const cy = 260; const R = 230;
  const radii = [0.28, 0.52, 0.76, 1].map((f) => f * R);
  const sector = 360 / QUADRANTS.length;
  const pt = (r, deg) => [cx + r * Math.cos((deg - 90) * Math.PI / 180), cy + r * Math.sin((deg - 90) * Math.PI / 180)];
  const rings = radii.map((r, i) => `<circle class="rd-ring rd-ring-${i}" cx="${cx}" cy="${cy}" r="${r}"/><text class="rd-ring-label" x="${cx + 4}" y="${cy - r + 14}">${RINGS[i].label}</text>`).reverse().join('');
  const spokes = QUADRANTS.map((q, i) => {
    const [x, y] = pt(R, i * sector);
    const [lx, ly] = pt(R + 18, i * sector + sector / 2);
    return `<line class="rd-spoke" x1="${cx}" y1="${cy}" x2="${x}" y2="${y}"/><text class="rd-q-label" x="${lx}" y="${ly}" text-anchor="middle">${escapeHtml(q.label)}</text>`;
  }).join('');
  const counters = {};
  const dots = list.map((e, i) => {
    const qi = Math.max(0, QUADRANTS.findIndex((q) => q.key === e.quadrant));
    const ri = Math.max(0, RINGS.findIndex((r) => r.key === e.ring));
    const key = `${qi}-${ri}`;
    const k = counters[key] = (counters[key] || 0) + 1;
    const inner = ri === 0 ? 0 : radii[ri - 1];
    const r = inner + (radii[ri] - inner) * (0.3 + ((k * 0.37) % 0.5));
    const deg = qi * sector + 12 + ((k * 29) % (sector - 24));
    const [x, y] = pt(r, deg);
    return `<a href="#rd-item-${i + 1}" class="rd-dot rd-${escapeHtml(e.ring)}"><title>${escapeHtml(`${i + 1}. ${e.name}: ${e.why || ''}`)}</title><circle cx="${x}" cy="${y}" r="11"/><text x="${x}" y="${y + 4}" text-anchor="middle">${i + 1}</text></a>`;
  }).join('');
  return `<svg class="rd" viewBox="-30 -30 580 580" role="img" aria-label="Radar with ${list.length} items">${rings}${spokes}${dots}</svg>`;
}

/** Pure: radar legend + items grouped by your project. */
export function renderRadarList(entries) {
  const list = ensureArray(entries);
  const byProject = new Map();
  list.forEach((e, i) => { const k = e.project || 'other'; if (!byProject.has(k)) byProject.set(k, []); byProject.get(k).push([e, i + 1]); });
  return `<div class="rd-groups">${[...byProject.entries()].map(([proj, items]) => `<section class="rd-group">
      <h2 class="v2-section-title">For ${escapeHtml(proj)}</h2>
      ${items.map(([e, n]) => `<article class="rd-item" id="rd-item-${n}">
        <span class="rd-num rd-${escapeHtml(e.ring)}">${n}</span>
        <div><h3><a href="${escapeHtml(e.url || '#')}" target="_blank" rel="noopener noreferrer">${escapeHtml(e.name)}</a>
          <span class="rd-badge rd-${escapeHtml(e.ring)}">${escapeHtml((RINGS.find((r) => r.key === e.ring) || RINGS[2]).label)}</span>
          <span class="v2-src">${escapeHtml((QUADRANTS.find((q) => q.key === e.quadrant) || QUADRANTS[0]).label)}</span></h3>
          <dl><div><dt>What it is</dt><dd>${escapeHtml(e.what || e.full_name || '')}</dd></div>
          <div><dt>Why it is here</dt><dd>${escapeHtml(e.why || e.reason || '')}</dd></div>
          <div><dt>Next step</dt><dd>${escapeHtml(e.next_step || 'Skim it when you have time.')}</dd></div></dl></div>
      </article>`).join('')}</section>`).join('')}</div>`;
}

export async function renderRadarView(container) {
  container.innerHTML = `<div class="v2-view">${header('Tools and research for your stack', 'Radar', 'What HERMES found that relates to your projects, how close each one is, and what to do about it.', false)}
    <div id="v2-region">${renderLoadingState('Loading radar…', 'h2')}</div></div>`;
  try {
    const { charts } = await api.getGlobalCharts();
    const radar = ensureArray(charts).find((c) => c.id === 'radar');
    const region = container.querySelector('#v2-region');
    const entries = ensureArray(radar && radar.table);
    if (!entries.length) {
      region.innerHTML = '<p class="v2-muted">Nothing on the radar yet. It fills as HERMES finds projects and research close to yours.</p>';
      return;
    }
    region.innerHTML = `<div class="rd-top"><div class="rd-canvas">${renderRadarSvg(entries)}</div>
      <aside class="rd-legend"><h2 class="v2-section-title">How to read it</h2>
        <p>Each number is one finding. The closer to the centre, the more useful it is to you now.</p>
        <ul class="rd-rings">${RINGS.map((r) => `<li><span class="rd-badge rd-${r.key}">${r.label}</span>${escapeHtml(r.help)}</li>`).join('')}</ul>
        <h3>Slices</h3><ul>${QUADRANTS.map((q) => `<li><b>${escapeHtml(q.label)}</b>: ${escapeHtml(q.help)}</li>`).join('')}</ul></aside></div>
      ${renderRadarList(entries)}`;
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
}

/** Pure: an answer with citations linked to cards. */
const ASK_STAGES = ['Working out which project you mean', 'Reading what HERMES found', 'Checking the sources', 'Writing the answer'];
const SEV_DOT = { critical: 'Fix now', high: 'Fix soon', plan: 'Plan a fix', fyi: 'Worth knowing' };

function greeting() {
  const h = new Date().getHours();
  return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

/** Pure: recent stories about the tools a project uses (from the news side of HERMES), plain list. */
export function renderProjectNews(intel) {
  const ms = ensureArray(intel && intel.top_matches).slice(0, 5);
  if (!ms.length) return '<p class="v2-muted">No recent news about the tools this project uses.</p>';
  return `<ul class="v2-news">${ms.map((m) => {
    const e = m.explanation || {};
    const why = e.why_relevant || e.relationship_label || e.what_happened || e.summary || '';
    const href = m.cluster_id && m.story_available !== false ? `#/story/${encodeURIComponent(m.cluster_id)}` : '';
    return `<li>${href ? `<a href="${href}">${escapeHtml(m.title || 'Story')}</a>` : escapeHtml(m.title || 'Story')}${why ? `<span class="v2-muted"> · ${escapeHtml(String(why))}</span>` : ''}</li>`;
  }).join('')}</ul>`;
}

/** Pure: the one deploy badge used everywhere (Today, Projects, project page, Ask). */
export function renderDeployBadge(d) {
  if (!d || !d.word) return '';
  const tone = { 'Fix before deploy': 'poor', Caution: 'fair', 'Safe to deploy': 'good' }[d.word] || 'fair';
  return `<span class="v2-deploy v2-deploy-${tone}" title="${escapeHtml(d.reason || '')}"><b>${escapeHtml(d.word)}</b>${d.reason ? `<span>${escapeHtml(d.reason)}</span>` : ''}</span>`;
}

/** Pure: one assistant answer, chat style (worked-for line, answer, source chips, follow-ups). */
export function renderAnswer(a) {
  if (!a) return '';
  const sources = ensureArray(a.sources).length ? ensureArray(a.sources)
    : ensureArray(a.citations).map((c) => (String(c).startsWith('dossier:') ? { id: c, label: `${c.slice(8)}: project description`, project: c.slice(8), kind: 'project' } : { id: c, label: c }));
  const chips = sources.map((s) => {
    const href = s.project ? `#/health?project=${encodeURIComponent(s.project)}` : '#/brief';
    return `<a class="hq-src" href="${href}">${s.severity ? `<span class="v2-sev-dot v2-sevbg-${escapeHtml(s.severity)}" title="${escapeHtml(SEV_DOT[s.severity] || '')}"></span>` : ''}${escapeHtml(s.label)}</a>`;
  }).join('');
  const steps = ensureArray(a.steps);
  const worked = a.latency_ms != null || steps.length
    ? `<details class="hq-worked"><summary>${a.latency_ms != null ? `Worked for ${(Number(a.latency_ms) / 1000).toFixed(1)} s` : 'How this was answered'} · read ${sources.length} record${sources.length === 1 ? '' : 's'} · ${escapeHtml(a.produced_by && a.produced_by !== 'rules' ? `answered by ${a.produced_by}` : 'answered by rules')}</summary>
        <ol>${steps.map((x) => `<li>${escapeHtml(x)}</li>`).join('')}</ol></details>` : '';
  const follow = ensureArray(a.follow_ups).map((q) => `<button type="button" class="hq-follow" data-q="${escapeHtml(q)}">${escapeHtml(q)}</button>`).join('');
  const badge = a.deploy ? `<div class="hq-deploy">${renderDeployBadge(a.deploy)}</div>` : '';
  const pending = a.upgrading ? '<p class="hq-upgrading v2-muted">Writing a fuller answer with AI… (this one is ready to use)</p>' : '';
  const improved = a.improved ? ' · improved by AI after checking its sources' : '';
  return `<div class="v2-answer hq-msg hq-ai"><div class="hq-avatar" aria-hidden="true">H</div><div class="hq-body">
    ${badge}${worked.replace('</summary>', `${escapeHtml(improved)}</summary>`)}
    <div class="hq-text">${escapeHtml(a.answer).replace(/\n/g, '<br>')}</div>${pending}
    ${chips ? `<div class="hq-sources"><span class="v2-muted">Sources</span>${chips}</div>` : '<p class="v2-muted">Sources: none</p>'}
    <div class="hq-tools"><button type="button" class="btn btn-ghost hq-copy" data-copy="${escapeHtml(a.answer)}">Copy</button></div>
    ${follow ? `<div class="hq-follows">${follow}</div>` : ''}
  </div></div>`;
}

function renderUserMsg(q) {
  return `<div class="hq-msg hq-user"><div class="hq-bubble">${escapeHtml(q)}</div></div>`;
}

const ASK_KEY = 'hermes_ask_history';
function loadHistory() { try { return JSON.parse(localStorage.getItem(ASK_KEY) || '[]'); } catch { return []; } }
function saveHistory(h) { try { localStorage.setItem(ASK_KEY, JSON.stringify(h.slice(-30))); } catch { /* storage unavailable */ } }

export async function renderAskView(container) {
  let history = loadHistory();
  container.innerHTML = `<div class="v2-view hq-view">
    <div class="hq-top"><span class="eyebrow">Ask about your projects</span>
      <div class="hq-top-actions"><label class="hq-scope">Project <select id="hq-project"><option value="">All projects</option></select></label>
      <button type="button" class="btn btn-secondary" id="hq-new">New chat</button></div></div>
    <h1 class="sr-only">Ask HERMES</h1>
    <div class="hq-thread" id="hq-thread" aria-live="polite"></div>
    <form class="hq-composer" id="v2-question-form">
      <label for="v2-q" class="sr-only">Question</label>
      <textarea id="v2-q" rows="1" placeholder="Ask anything about your projects… (Enter to send, Shift+Enter for a new line)"></textarea>
      <button class="btn btn-primary" type="submit" aria-label="Send">Send</button>
    </form>
    <p class="hq-foot v2-muted">HERMES only answers from what it found in your projects and shows the source for each answer.</p>
  </div>`;
  const thread = container.querySelector('#hq-thread');
  const input = container.querySelector('#v2-q');
  const scope = container.querySelector('#hq-project');
  let suggestions = ['Which project needs attention most?'];
  try {
    const s = await api.getAskSuggestions();
    suggestions = ensureArray(s.suggestions).length ? s.suggestions : suggestions;
    scope.innerHTML += ensureArray(s.projects).map((p) => `<option>${escapeHtml(p)}</option>`).join('');
  } catch { /* offline: keep defaults */ }

  const empty = () => `<div class="hq-empty"><h2 class="hq-hello">${greeting()}.</h2>
      <p class="v2-muted">Ask what is wrong with a project, what to fix first, or whether it is safe to deploy.</p>
      <div class="hq-suggest">${suggestions.map((q) => `<button type="button" class="hq-card" data-q="${escapeHtml(q)}">${escapeHtml(q)}</button>`).join('')}</div></div>`;
  const draw = () => {
    thread.innerHTML = history.length ? history.map((m) => (m.role === 'user' ? renderUserMsg(m.q) : renderAnswer(m.a))).join('') : empty();
    thread.scrollTop = thread.scrollHeight;
  };
  const send = async (q) => {
    q = (q || '').trim();
    if (!q) return;
    input.value = '';
    history.push({ role: 'user', q });
    draw();
    const wait = document.createElement('div');
    wait.className = 'hq-msg hq-ai hq-wait';
    wait.innerHTML = `<div class="hq-avatar" aria-hidden="true">H</div><div class="hq-body"><span class="hq-stage">${ASK_STAGES[0]}…</span></div>`;
    thread.appendChild(wait);
    let i = 0;
    const tick = setInterval(() => { i = Math.min(ASK_STAGES.length - 1, i + 1); const el = wait.querySelector('.hq-stage'); if (el) el.textContent = `${ASK_STAGES[i]}…`; }, 900);
    try {
      const a = await api.askHermes(q, scope.value || null);
      if (a.upgrade_id) a.upgrading = true;
      history.push({ role: 'ai', a });
      if (a.upgrade_id) {
        const slot = history[history.length - 1];
        clearInterval(tick);
        draw();
        const t0 = Date.now();
        while (Date.now() - t0 < 20000) {
          await new Promise((r) => setTimeout(r, 1500));
          if (!thread.isConnected) return;
          let up = null;
          try { up = await api.getAskUpgrade(a.upgrade_id); } catch { break; }
          if (up && up.state === 'done') {
            if (up.answer) slot.a = { ...up.answer, deploy: up.answer.deploy || a.deploy, improved: true };
            else slot.a = { ...a, ai_skipped: up.reason, steps: [...ensureArray(a.steps).slice(0, -1), `Wrote the answer with fixed rules (${up.reason || 'AI not used'})`] };
            break;
          }
        }
        if (slot.a.upgrading) slot.a = { ...slot.a, upgrading: false };
      }
    } catch (err) {
      const msg = err && err.isTimeout ? 'That took too long (usually a slow free AI model). Please ask again.'
        : err && (err.isNetworkError || err.status === 0) ? 'HERMES is not running. Start it with start.bat and ask again.'
          : `Something went wrong: ${(err && err.message) || 'unknown error'}`;
      history.push({ role: 'ai', a: { answer: msg, citations: [], produced_by: 'rules' } });
    } finally {
      clearInterval(tick);
      saveHistory(history);
      draw();
    }
  };
  thread.addEventListener('click', (ev) => {
    const b = ev.target.closest('[data-q]');
    if (b) { send(b.getAttribute('data-q')); return; }
    const c = ev.target.closest('.hq-copy');
    if (c && navigator.clipboard) navigator.clipboard.writeText(c.getAttribute('data-copy')).catch(() => {});
  });
  container.querySelector('#v2-question-form').addEventListener('submit', (ev) => { ev.preventDefault(); send(input.value); });
  input.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); send(input.value); } });
  container.querySelector('#hq-new').addEventListener('click', () => { history = []; saveHistory(history); draw(); input.focus(); });
  draw();
}

export const AGENT_ROSTER = [
  { key: 'cartographer', name: 'Cartographer', job: 'Reads each project: its package lists, versions, pages and README.' },
  { key: 'interpreter', name: 'Interpreter', job: 'Names features and draws the architecture in plain words.' },
  { key: 'scout', name: 'Scout', job: 'Looks up known security holes, new versions, licences and whether packages are still looked after.' },
  { key: 'guardian', name: 'Guardian', job: 'Decides how urgent each problem is: is it in your running app, can it be reached, which version is safe.' },
  { key: 'impact', name: 'Impact Analyst', job: 'Reads release notes and finds the lines of your code they touch.' },
  { key: 'matchmaker', name: 'Matchmaker', job: 'Finds projects and research close to yours.' },
  { key: 'editor', name: 'Editor + Critic', job: 'Drafts the cards, rejects anything unsupported.' },
  { key: 'visualizer', name: 'Visualizer', job: 'Turns the data into charts and diagrams.' },
  { key: 'exploit', name: 'Exploit Watch', job: 'Checks which flaws are being exploited (CISA KEV) or likely to be (EPSS).' },
];

/** Pure: what the Synchronizer keeps fresh, in words. */
export function renderSyncPanel(st) {
  if (!st) return '';
  const rows = ensureArray(st.projects).map((p) => `<tr><th scope="row">${escapeHtml(p.project)}</th>
      <td>${ratingChip({ word: (p.freshness || {}).word || 'Unknown', tone: (p.freshness || {}).tone || 'unknown' })}</td>
      <td>${p.pending ? 'change settling…' : escapeHtml(p.last_reason || '—')}</td>
      <td>${escapeHtml(p.advisory_cadence || 'after first scan')}</td>
      <td>${p.failures ? `<span class="v2-agent-err">${p.failures} failure${p.failures === 1 ? '' : 's'}</span>` : 'none'}</td></tr>`).join('');
  const events = ensureArray(st.events).slice(0, 8).map((e) => `<li><time>${escapeHtml(new Date(e.created_at).toLocaleTimeString())}</time> <b>${escapeHtml(e.project === '*' ? 'All' : e.project)}</b> ${escapeHtml(e.message)}</li>`).join('');
  return `<section class="v2-syncpanel"><h2 class="v2-section-title">Synchronizer <span class="v2-by">keeps every page current without pressing Sync</span></h2>
    <p>Daily Brief: ${ratingChip({ word: (st.brief || {}).word || 'Unknown', tone: (st.brief || {}).tone || 'unknown' })} · Radar: ${ratingChip({ word: (st.radar || {}).word || 'Unknown', tone: (st.radar || {}).tone || 'unknown' })} · Free LLM quota: ${st.quota_ok ? ratingChip({ word: 'Plenty left', tone: 'good' }) : ratingChip({ word: 'Saving quota', tone: 'fair' })}</p>
    ${rows ? `<div class="v2-table-wrap"><table><thead><tr><th scope="col">Project</th><th scope="col">Freshness</th><th scope="col">Last update</th><th scope="col">Vulnerability checks</th><th scope="col">Problems</th></tr></thead><tbody>${rows}</tbody></table></div>` : ''}
    ${events ? `<h3>What just happened</h3><ul class="v2-events">${events}</ul>` : ''}
  </section>`;
}

/** Pure: one tile per agent with its last result across projects. */
export function renderRoster(steps) {
  const st = ensureArray(steps);
  return `<div class="v2-roster">${AGENT_ROSTER.map((a) => {
    const mine = st.filter((s) => String(s.agent || '').endsWith(a.key) || String(s.agent || '').endsWith(`·${a.key}`));
    const failed = mine.filter((s) => s.status === 'failed');
    const out = mine.reduce((n, s) => n + (Number(s.out) || 0), 0);
    const ms = mine.reduce((n, s) => n + (Number(s.ms) || 0), 0);
    const state = !mine.length ? 'idle' : failed.length ? 'failed' : 'ok';
    return `<article class="v2-agent v2-agent-${state}"><h3>${escapeHtml(a.name)}</h3><p>${escapeHtml(a.job)}</p>
      <span>${!mine.length ? 'did not run in the last sync' : `${mine.length} run${mine.length === 1 ? '' : 's'} · ${out} item${out === 1 ? '' : 's'} produced`}</span>
      ${mine.length ? `<span>Speed ${ratingChip(rateAgentSpeed(a.key, ms / 1000 / mine.length), `${(ms / 1000 / mine.length).toFixed(1)} s per project`)}</span>` : ''}
      ${failed.length ? `<span class="v2-agent-err">${escapeHtml(failed[0].error || 'failed')}</span>` : ''}</article>`;
  }).join('')}</div>`;
}

export async function renderAgentsView(container, store) {
  container.innerHTML = `<div class="v2-view">${header('Which agent ran, how long, what failed', 'Agent trace', 'The last run of every agent, LLM usage against free quotas, and sources that could not be checked.')}
    <div id="v2-region">${renderLoadingState('Loading trace…', 'h2')}</div></div>`;
  const reloadA = () => renderAgentsView(container, store);
  const stopSyncA = mountSync(container.querySelector('.v2-sync'), reloadA);
  const stopLiveA = goLive(container, reloadA);
  container._viewCleanup = () => { stopSyncA(); stopLiveA(); };
  try {
    const [rt, sync] = await Promise.all([api.getV2Runtime(), api.getSyncStatus().catch(() => null)]);
    const region = container.querySelector('#v2-region');
    const usage = ensureArray(rt.llm_by_provider).map((p) => `<tr><td>${escapeHtml(p.provider)}</td><td>${escapeHtml(p.model)}</td><td>${Number(p.calls) || 0}</td><td>${(Number(p.prompt_tokens) || 0) + (Number(p.completion_tokens) || 0)}</td></tr>`).join('');
    region.innerHTML = `${renderSyncPanel(sync)}<h2 class="v2-section-title">The team</h2>${renderRoster(rt.trace ? rt.trace.table.map((r) => ({ agent: r.agent, status: r.status, out: r.out, ms: r.ms, error: r.error })) : [])}
      <h2 class="v2-section-title">Timeline</h2>${rt.trace ? chartBlock(rt.trace, { height: 80 + 28 * ensureArray(rt.trace.table).length }) : '<p class="v2-muted">No run yet. Press Sync.</p>'}
      <section><h2 class="v2-section-title">LLM usage</h2><p>Today: ${ratingChip(rateLlmLoad(rt.llm_today && rt.llm_today.calls), rateLlmLoad(rt.llm_today && rt.llm_today.calls).note)}. Providers configured: ${ensureArray(rt.providers_configured).map(escapeHtml).join(', ') || 'none (deterministic mode)'}.</p>
      ${usage ? `<div class="v2-table-wrap"><table><thead><tr><th scope="col">Provider</th><th scope="col">Model</th><th scope="col">Calls</th><th scope="col">Tokens</th></tr></thead><tbody>${usage}</tbody></table></div>` : ''}</section>
      <section><h2 class="v2-section-title">Sources not checked in the last run</h2>${ensureArray(rt.unchecked).length ? `<ul>${ensureArray(rt.unchecked).map((u) => `<li>${escapeHtml(u)}</li>`).join('')}</ul>` : '<p class="v2-ok">Every source answered.</p>'}</section>`;
    if (rt.trace) await mountCharts(region, { [rt.trace.id]: rt.trace });
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
}
