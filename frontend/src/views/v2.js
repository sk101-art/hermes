/**
 * HERMES v2 companion views: Daily Brief, Project health, Radar, Ask, Agent trace.
 * Pure render functions (unit tested) + thin mount functions that fetch data.
 * Every card follows the contract: severity word, your project, found, why it
 * matters, do this, evidence, effort. No naked percentages anywhere.
 */
import { api } from '../api/endpoints.js';
import { renderLoadingState, renderErrorState, renderOfflineState } from '../components/ui-states.js';
import { escapeHtml, ensureArray } from '../utils/adapters.js';
import { chartBlock, mountCharts, renderMermaid } from '../components/charts.js';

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

/** Pure: one contract card. */
export function renderContractCard(c, { compact = false, index = 0 } = {}) {
  const sev = ['critical', 'high', 'plan', 'fyi'].includes(c.severity) ? c.severity : 'plan';
  const evidence = ensureArray(c.evidence).slice(0, 6).map((e) => `<li><a href="${escapeHtml(e.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(e.title)}</a><span class="v2-src">${escapeHtml(e.source || hostOf(e.url))}</span></li>`).join('');
  const sites = ensureArray(c.call_sites).filter((x) => !String(c.why_it_matters || '').includes(x)).slice(0, 4).map((s) => `<code>${escapeHtml(s)}</code>`).join(' ');
  const since = relDays(c.first_seen);
  const actions = compact ? '' : `<div class="v2-card-actions">
      ${c.patch ? `<button class="btn btn-primary v2-approve" data-card="${escapeHtml(c.id)}" type="button">Create fix branch</button>` : ''}
      <button class="btn btn-secondary v2-copy" data-copy="${escapeHtml(c.do_this)}" type="button">Copy action</button>
      <button class="btn btn-ghost v2-dismiss" data-card="${escapeHtml(c.id)}" type="button">Dismiss</button>
      <span class="v2-action-status" aria-live="polite"></span>
    </div>`;
  return `<article class="v2-card v2-sev-${sev}${compact ? ' is-compact' : ''}" data-card-id="${escapeHtml(c.id)}" style="--i:${index}">
    <header class="v2-card-head">
      <span class="v2-sev">${sevWord(sev)}</span>
      <span class="v2-kind">${escapeHtml(KIND_WORDS[c.kind] || 'Finding')}</span>
      <span class="v2-project">${escapeHtml(c.project)}</span>
      <span class="v2-effort" title="Estimated effort">${escapeHtml(c.effort || '')}</span>
      ${since ? `<span class="v2-since">${escapeHtml(since)}</span>` : ''}
    </header>
    <h3 class="v2-card-title">${escapeHtml(c.headline)}</h3>
    <dl class="v2-contract">
      <div><dt>Your project</dt><dd>${escapeHtml(c.your_project)}</dd></div>
      <div><dt>Found</dt><dd>${escapeHtml(c.found)}</dd></div>
      <div><dt>Why it matters</dt><dd>${escapeHtml(c.why_it_matters)}${sites ? `<span class="v2-sites">${sites}</span>` : ''}</dd></div>
      <div class="v2-do"><dt>Do this</dt><dd><code class="v2-cmd">${escapeHtml(c.do_this)}</code></dd></div>
    </dl>
    ${evidence ? `<details class="v2-evidence"${compact ? '' : ' open'}><summary>Evidence (${ensureArray(c.evidence).length})</summary><ul>${evidence}</ul></details>` : ''}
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
      ${withSync ? '<div class="page-header-meta"><button class="btn btn-primary v2-sync" type="button">Sync</button></div>' : ''}
    </div>`;
}

function failState(err) {
  if (err && (err.isNetworkError || err.status === 0)) return renderOfflineState('http://127.0.0.1:8765', err.message, 'h2');
  return renderErrorState('Could not load this page', err && err.message ? err.message : 'Something went wrong.', 'h2');
}

export async function renderBriefView(container, store) {
  container.innerHTML = `<div class="v2-view">${header('Your projects, today', 'Daily Brief', 'At most three things worth doing today, each with the evidence behind it.')}
    <div id="v2-region">${renderLoadingState('Loading your brief…', 'h2')}</div></div>`;
  const reload = () => renderBriefView(container, store);
  const stopSync = mountSync(container.querySelector('.v2-sync'), reload);
  container._viewCleanup = stopSync;
  try {
    const b = await api.getBriefToday();
    store.setConnection('healthy');
    const region = container.querySelector('#v2-region');
    region.innerHTML = renderBriefBody(b);
    bindCardActions(region);
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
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
      <span class="v2-tile-counts"><b>${Number(t.critical) || 0}</b> critical · <b>${Number(t.high) || 0}</b> high · ${Number(t.cards) || 0} cards</span>
      <span class="v2-tile-summary">${escapeHtml(summary.slice(0, 180))}</span>
      ${t.last_scan ? `<span class="v2-tile-scan">scanned ${escapeHtml(new Date(t.last_scan).toLocaleDateString())}</span>` : ''}
    </a>`;
  }).join('')}</div>`;
}

/** Pure: dossier section. */
export function renderDossier(d) {
  const syn = ensureArray(d.synthesis && d.synthesis.sentences);
  const evidence = new Map(ensureArray(d.synthesis && d.synthesis.evidence).map((e) => [e.id, e]));
  const what = syn.length
    ? syn.map((s) => `${escapeHtml(s.text)}${ensureArray(s.evidence_ids).map((id) => `<sup title="${escapeHtml((evidence.get(id) || {}).source || '')}">${escapeHtml(id)}</sup>`).join('')}`).join(' ')
    : escapeHtml(d.summary || 'No README summary found.');
  const caps = ensureArray(d.capabilities).map((c) => `<li><span class="v2-cap-src v2-cap-${escapeHtml(c.status || 'code')}">${c.status === 'readme' ? 'README' : 'code'}</span>${escapeHtml(c.text)}<code class="v2-cap-at">${escapeHtml(c.source || '')}</code></li>`).join('');
  const chips = [...ensureArray(d.infra), ...ensureArray(d.stack)].filter((v, i, a) => a.indexOf(v) === i)
    .map((x) => `<span class="v2-chip">${escapeHtml(x)}</span>`).join('');
  const unknowns = ensureArray(d.unknowns).map((u) => `<li>${escapeHtml(u)}</li>`).join('');
  return `<section class="v2-dossier"><h2 class="v2-section-title">What it is</h2>
      <p class="v2-what">${what}</p><div class="v2-chips">${chips}</div>
      <h3>What it does</h3><ul class="v2-caps">${caps || '<li>No capabilities found.</li>'}</ul>
      ${d.mermaid ? '<h3>Architecture</h3><div class="v2-mermaid" aria-label="Architecture diagram"></div>' : ''}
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
  region.innerHTML = `<p><a href="#/health">← All projects</a></p>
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
    <section><h2 class="v2-section-title">Projects like yours</h2>${renderMatches(p.matches, p.comparison, p.rejected_matches)}</section>`;
  bindCardActions(region);
  await mountCharts(region, charts);
  if (p.dossier.mermaid) await renderMermaid(region.querySelector('.v2-mermaid'), p.dossier.mermaid);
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

export async function renderHealthView(container, store, params = {}) {
  container.innerHTML = `<div class="v2-view">${header('Dependencies, freshness, licenses', 'Project health', 'What each project is, what it depends on, and what needs attention.')}
    <div id="v2-region">${renderLoadingState('Loading project health…', 'h2')}</div></div>`;
  const reload = () => renderHealthView(container, store, params);
  container._viewCleanup = mountSync(container.querySelector('.v2-sync'), reload);
  try {
    if (params.project) {
      await renderProjectPage(container, params.project);
      return;
    }
    const data = await api.getV2Projects();
    store.setConnection('healthy');
    const region = container.querySelector('#v2-region');
    region.innerHTML = `${data.heatmap ? chartBlock(data.heatmap, { height: 120 + 44 * ensureArray(data.projects).length }) : ''}${renderTiles(data.projects)}`;
    if (data.heatmap) await mountCharts(region, { [data.heatmap.id]: data.heatmap });
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
}

export async function renderRadarView(container, store) {
  container.innerHTML = `<div class="v2-view">${header('Tools and research for your stack', 'Radar', 'Adopt, Trial, Assess or Hold, with the reason for every placement.', false)}
    <div id="v2-region">${renderLoadingState('Loading radar…', 'h2')}</div></div>`;
  try {
    const { charts } = await api.getGlobalCharts();
    const radar = ensureArray(charts).find((c) => c.id === 'radar');
    const region = container.querySelector('#v2-region');
    if (!radar || !ensureArray(radar.table).length) {
      region.innerHTML = '<p class="v2-muted">Nothing on the radar yet. It fills as HERMES finds projects and research close to yours.</p>';
      return;
    }
    const rings = ['adopt', 'trial', 'assess', 'hold'];
    region.innerHTML = `${chartBlock(radar, { height: 460 })}
      <div class="v2-rings">${rings.map((r) => {
        const items = ensureArray(radar.table).filter((e) => e.ring === r);
        return items.length ? `<section><h2 class="v2-section-title">${r[0].toUpperCase()}${r.slice(1)}</h2><ul>${items.map((e) => `<li><a href="${escapeHtml(e.url || '#')}" target="_blank" rel="noopener noreferrer">${escapeHtml(e.name)}</a> <span class="v2-src">${escapeHtml(e.project || '')}</span><br><span class="v2-muted">${escapeHtml(e.reason)}</span></li>`).join('')}</ul></section>` : '';
      }).join('')}</div>`;
    await mountCharts(region, { radar });
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
}

/** Pure: an answer with citations linked to cards. */
export function renderAnswer(a) {
  if (!a) return '';
  const cites = ensureArray(a.citations).map((c) => c.startsWith('dossier:')
    ? `<a href="#/health?project=${encodeURIComponent(c.slice(8))}">${escapeHtml(c)}</a>`
    : `<code>${escapeHtml(c)}</code>`).join(' ');
  return `<div class="v2-answer"><p>${escapeHtml(a.answer).replace(/\n/g, '<br>')}</p>
    <p class="v2-muted">Sources: ${cites || 'none'} · answered by ${escapeHtml(a.produced_by || 'rules')}</p></div>`;
}

export async function renderAskView(container) {
  container.innerHTML = `<div class="v2-view">${header('Grounded in your cards', 'Ask HERMES', 'Answers come only from your projects\u2019 dossiers and findings, and cite them.', false)}
    <form class="v2-ask" id="v2-question-form"><label for="v2-q">Question</label>
      <textarea id="v2-q" rows="3" placeholder="Is anything in CivicPulse exposed through login?"></textarea>
      <button class="btn btn-primary" type="submit">Ask</button></form>
    <div id="v2-region" aria-live="polite"></div></div>`;
  const form = container.querySelector('#v2-question-form');
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const q = container.querySelector('#v2-q').value.trim();
    const region = container.querySelector('#v2-region');
    if (!q) return;
    region.innerHTML = renderLoadingState('Looking through your cards…', 'h2');
    try {
      region.innerHTML = renderAnswer(await api.askHermes(q));
    } catch (err) {
      region.innerHTML = failState(err);
    }
  });
}

export async function renderAgentsView(container, store) {
  container.innerHTML = `<div class="v2-view">${header('Which agent ran, how long, what failed', 'Agent trace', 'The last run of every agent, LLM usage against free quotas, and sources that could not be checked.')}
    <div id="v2-region">${renderLoadingState('Loading trace…', 'h2')}</div></div>`;
  container._viewCleanup = mountSync(container.querySelector('.v2-sync'), () => renderAgentsView(container, store));
  try {
    const rt = await api.getV2Runtime();
    const region = container.querySelector('#v2-region');
    const usage = ensureArray(rt.llm_by_provider).map((p) => `<tr><td>${escapeHtml(p.provider)}</td><td>${escapeHtml(p.model)}</td><td>${Number(p.calls) || 0}</td><td>${(Number(p.prompt_tokens) || 0) + (Number(p.completion_tokens) || 0)}</td></tr>`).join('');
    region.innerHTML = `${rt.trace ? chartBlock(rt.trace, { height: 80 + 28 * ensureArray(rt.trace.table).length }) : '<p class="v2-muted">No run yet. Press Sync.</p>'}
      <section><h2 class="v2-section-title">LLM usage</h2><p>Today: ${Number(rt.llm_today && rt.llm_today.calls) || 0} calls, ${Number(rt.llm_today && rt.llm_today.tokens) || 0} tokens. Providers configured: ${ensureArray(rt.providers_configured).map(escapeHtml).join(', ') || 'none (deterministic mode)'}.</p>
      ${usage ? `<div class="v2-table-wrap"><table><thead><tr><th scope="col">Provider</th><th scope="col">Model</th><th scope="col">Calls</th><th scope="col">Tokens</th></tr></thead><tbody>${usage}</tbody></table></div>` : ''}</section>
      <section><h2 class="v2-section-title">Sources not checked in the last run</h2>${ensureArray(rt.unchecked).length ? `<ul>${ensureArray(rt.unchecked).map((u) => `<li>${escapeHtml(u)}</li>`).join('')}</ul>` : '<p class="v2-ok">Every source answered.</p>'}</section>`;
    if (rt.trace) await mountCharts(region, { [rt.trace.id]: rt.trace });
  } catch (err) {
    container.querySelector('#v2-region').innerHTML = failState(err);
  }
}
