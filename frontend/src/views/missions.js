/**
 * Missions: the work HERMES picks up by itself. Pure pieces first (unit tested), then the page.
 * Rule: a line on screen is something that really ran. Nothing here promises or guesses.
 */
import { api } from '../api/endpoints.js';
import { escapeHtml, ensureArray } from '../utils/adapters.js';
import { getIcon } from '../icons/index.js';
import { renderLoadingState, renderErrorState } from '../components/ui-states.js';
import { renderThinking, verdictWord } from './screens.js';

const KEY = { 'Safe to merge': 'safe', 'Review needed': 'caution', 'Breaks tests': 'fix' };
export const missionKey = (m) => (m.state === 'running' || m.state === 'queued' || m.state === 'stopped' ? 'none' : KEY[m.verdict] || 'none');
const TICK = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6.4l2.6 2.6L10 3.4" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
const CROSS = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 3l6 6M9 3l-6 6" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
const s = (n, one, many) => `${n} ${n === 1 ? one : many || `${one}s`}`;

export const LEVELS = [
  { key: 'watch', label: 'Look only', say: 'HERMES finds problems. You start every test yourself.' },
  { key: 'prepare', label: 'Prepare fixes', say: 'HERMES tests fixes in private copies by itself and has them ready for you.' },
  { key: 'notify', label: 'Prepare and tell me', say: 'The same, and you get a message when a test is finished.' },
];

/** Who started it, in words. */
export function startedBy(m) {
  return { you: 'You asked for it', 'new flaw': 'Started by itself: a new flaw was found', 'code changed': 'Started by itself: your code changed', 'your coding agent': 'Your coding agent asked for it' }[m.trigger_by] || 'Started by itself';
}

/** The measured facts behind a result, short enough to scan. */
export function evidenceWords(r) {
  const x = r || {}; const a = x.tests_after || {}; const out = [];
  if (x.install_after === 'passed') out.push('It installs');
  if (a.passed) out.push(`${s(a.passed, 'of your tests passes', 'of your tests pass')}`);
  const u = x.uses || {}; if (u.checked) out.push(`${u.checked - ensureArray(u.lost).length} of ${s(u.checked, 'use')} in your code still work${u.checked === 1 ? 's' : ''}`);
  const c = x.compared || {}; if (c.compared) out.push(`${c.same} of ${s(c.compared, 'recorded call')} gave the same result`);
  const b = x.behaviour || {}; if (b.kept) out.push(`${s(b.kept, 'new test')} written, ${s(ensureArray(b.changed).length, 'difference')}`);
  return out;
}

/** The tries as a path: where it started, what failed, where it ended. */
export function renderTries(r) {
  const tries = ensureArray(r && r.tries);
  if (tries.length < 2) return '';  // one try needs no path
  return `<ol class="ms-path" aria-label="Every try, in order">
    <li class="is-start"><b>${escapeHtml(r.before_version ? `You have ${r.before_version}` : 'What you have now')}</b></li>
    ${tries.map((t, i) => `<li class="is-${KEY[t.verdict] || 'none'}"><b>Try ${i + 1}: ${escapeHtml(t.version)}${t.repaired ? ', with a repair' : ''}</b><span>${escapeHtml(verdictWord(t.verdict))}</span><p>${escapeHtml(t.reason)}</p></li>`).join('')}</ol>`;
}

export function renderSceptic(answers, { empty = '' } = {}) {
  const list = ensureArray(answers);
  if (!list.length) return empty ? `<p class="v2-muted">${escapeHtml(empty)}</p>` : '';
  const sorted = [...list].sort((a, b) => Number(a.held) - Number(b.held));
  return `<ul class="sc">${sorted.map((d) => `<li class="${d.held ? 'is-ok' : d.serious === false ? 'is-note' : 'is-bad'}"><i>${d.held ? TICK : d.serious === false ? '' : CROSS}</i><span><span class="sr-only">${d.held ? 'Holds: ' : d.serious === false ? 'Note: ' : 'Does not hold: '}</span>${escapeHtml(d.text)}</span></li>`).join('')}</ul>`;
}

/** One finished fix, ready to keep. */
export function renderReady(list) {
  const rows = ensureArray(list);
  if (!rows.length) return '';
  return `<section class="rdy" aria-labelledby="rdy-h"><h2 id="rdy-h">${rows.length === 1 ? 'One fix is ready.' : `${rows.length} fixes are ready.`} <span>${rows.length === 1 ? 'It was' : 'Each was'} tested in a private copy.</span></h2>
    ${rows.map((m) => `<article class="rdy-i" data-mission="${escapeHtml(m.id)}"><div class="rdy-b"><h3>${escapeHtml(m.title)} <span>in ${escapeHtml(m.project)}</span></h3><p>${escapeHtml(m.reason)}</p>
      <p class="rdy-m">${m.tries > 1 ? `<span>${m.tries} tries</span>` : ''}${m.repaired ? '<span>Your code needed a small repair</span>' : ''}${m.doubts ? `<span>Sceptic: ${m.held} of ${m.doubts} answers hold</span>` : ''}</p></div>
      <div class="rdy-a"><button type="button" class="btn btn-primary btn-big" data-branch="${escapeHtml(m.card_id)}">Create fix branch</button><a class="lnk" href="#/missions?id=${encodeURIComponent(m.id)}">See how it was tested</a><p class="fixc-note" role="status"></p></div></article>`).join('')}</section>`;
}

/** What HERMES is doing right now, with every step open. */
export function renderWorking(m) {
  if (!m) return '';
  const steps = ensureArray(m.steps).length ? m.steps : [{ title: 'Making a private copy', lines: [] }];
  return `<section class="wk" aria-label="What HERMES is doing now"><h2 class="h-sec">HERMES is testing a fix</h2>
    <p><b>${escapeHtml(m.title || '')}</b></p><p class="v2-muted">${escapeHtml(m.project)}. ${escapeHtml(startedBy(m))}. Your folder is not touched.</p>${renderThinking(steps, { done: false })}</section>`;
}

export function renderMissionRow(m) {
  const word = { running: 'Working', queued: 'Waiting its turn', stopped: 'Stopped' }[m.state] || verdictWord(m.verdict) || 'Done';
  return `<a class="msr" href="#/missions?id=${encodeURIComponent(m.id)}"><i class="vq vq-${missionKey(m)}" aria-hidden="true"></i><span class="fx-b"><span class="fx-t">${escapeHtml(m.title)}</span>
    <span class="fx-w">${escapeHtml(m.project)}. ${escapeHtml(m.state === 'queued' ? startedBy(m) : m.state === 'running' ? m.stage : m.reason)}</span></span><span class="fx-s">${escapeHtml(word)}</span></a>`;
}

export function renderLevel(project, level) {
  return `<fieldset class="lv" data-level-for="${escapeHtml(project)}"><legend>${escapeHtml(project)}</legend>${LEVELS.map((l) => `<label class="${l.key === level ? 'is-on' : ''}"><input type="radio" name="lv-${escapeHtml(project)}" value="${l.key}"${l.key === level ? ' checked' : ''}><b>${l.label}</b><span>${l.say}</span></label>`).join('')}</fieldset>`;
}

/** Every project on one line, with the three levels explained once above. */
export function renderLevels(levels) {
  return `<dl class="lv-k">${LEVELS.map((l) => `<div><dt>${l.label}</dt><dd>${l.say}</dd></div>`).join('')}</dl>
    ${levels.map(([p, cur]) => `<fieldset class="lv-row" data-level-for="${escapeHtml(p)}"><legend>${escapeHtml(p)}</legend><div>${LEVELS.map((l) => `<label class="${l.key === cur ? 'is-on' : ''}"><input type="radio" name="lv-${escapeHtml(p)}" value="${l.key}"${l.key === cur ? ' checked' : ''}><b>${l.label}</b></label>`).join('')}</div></fieldset>`).join('')}`;
}

/** Is the bot connected, and if not, the one next step. */
export function renderPhone(t) {
  if (!t) return '';
  const steps = t.state === 'off' ? '<ol><li>In Telegram, write <b>/newbot</b> to <b>@BotFather</b>. It gives you a token.</li><li>Put the token after <code>TELEGRAM_BOT_TOKEN=</code> in <code>config/llm.env</code> and restart HERMES.</li><li>Send <b>/start</b> to your new bot. It tells you the last step.</li></ol>' : '';
  return `<section><h2 class="h-sec">HERMES on your phone</h2><p>${escapeHtml(t.say || '')}${t.state === 'on' ? ' You get a picture of every project in the morning, a message when a tested fix is ready, and you can ask anything in your own words.' : ''}</p>${steps}${t.state === 'on' ? '<p><button type="button" class="btn btn-secondary" id="tg-test">Send a test message</button> <span id="tg-said" role="status"></span></p>' : ''}</section>`;
}

export function bindPhone(box) {
  box.querySelector('#tg-test')?.addEventListener('click', async (e) => {
    const said = box.querySelector('#tg-said'); e.target.disabled = true; said.textContent = 'Sending…';
    try { const r = await api.sendTest(); said.textContent = r.ok ? 'Sent. Look at your phone.' : r.reason || 'Telegram did not take the message.'; } catch (err) { said.textContent = err.message || 'It could not be sent.'; }
    e.target.disabled = false;
  });
}

export function renderMissionList(d) {
  const rows = ensureArray(d.all);
  const shown = new Set([...ensureArray(d.ready), ...ensureArray(d.needs_you), ...ensureArray(d.running)].map((m) => m.id));
  const rest = rows.filter((m) => !shown.has(m.id));
  const block = (title, list) => (list.length ? `<section><h2 class="h-sec">${title}</h2>${list.map(renderMissionRow).join('')}</section>` : '');
  const levels = Object.entries(d.levels || {});
  return `<div id="ms-now"></div>${renderReady(d.ready)}
    ${block('Needs a look from you', ensureArray(d.needs_you))}${block('Waiting and earlier', rest)}
    ${rows.length ? '' : '<p>No fix was tested yet. Open a project and press Test this fix, or let HERMES do it below.</p>'}
    ${levels.length ? `<section><h2 class="h-sec">How far may HERMES go by itself?</h2><p class="v2-muted">It never merges, never pushes and never changes a file in your folder. A branch is made only when you press the button.</p>${renderLevels(levels)}</section>` : ''}`;
}

/** One mission from start to end. */
export function renderMission(m) {
  const r = m.result || {}; const key = missionKey(m); const busy = m.state === 'running' || m.state === 'queued';
  const beh = r.behaviour || {}; const diff = ensureArray((r.compared || {}).changed); const lost = ensureArray((r.uses || {}).lost);
  const can = m.card_status === 'open' && !busy && r.ok && m.verdict !== 'Breaks tests';
  const words = evidenceWords(r);
  return `<div class="ms-head is-${key}"><p><a href="#/missions">${getIcon('arrowLeft')}All fix tests</a></p><h1>${escapeHtml(busy ? m.title : verdictWord(m.verdict) || 'Stopped')}${busy ? '' : '.'}</h1>
      <p class="ms-sub">${busy ? escapeHtml(startedBy(m)) : `<b>${escapeHtml(m.title)}</b> in ${escapeHtml(m.project)}. ${escapeHtml(m.reason)}`}</p>
      ${words.length && !busy ? `<ul class="ms-ev">${words.map((w) => `<li>${escapeHtml(w)}</li>`).join('')}</ul>` : ''}
      ${busy ? '' : `<div class="ms-act">${can ? `<button type="button" class="btn btn-primary btn-big" data-branch="${escapeHtml(m.card_id)}">Create fix branch</button>` : ''}${r.ok ? `<a class="lnk" data-report="${escapeHtml(m.card_id)}" href="#">Download the report</a>` : ''}<a class="lnk" href="#/health?project=${encodeURIComponent(m.project)}">Open ${escapeHtml(m.project)}</a><p class="fixc-note" role="status"></p></div>`}</div>
    <div class="ms-body">${renderTries(r)}
      <div class="td-two"><section><h2 class="h-sec">What HERMES did</h2>${ensureArray(m.steps).length ? renderThinking(m.steps, { done: !busy, seconds: m.seconds, open: true, verb: 'Tested in', expand: true }) : `<p class="v2-muted">${m.state === 'queued' ? 'Waiting for its turn.' : 'No steps were recorded.'}</p>`}</section>
      <section><h2 class="h-sec">What the Sceptic asked</h2>${renderSceptic(r.sceptic, { empty: busy ? 'The Sceptic goes last, when there is a result to doubt.' : 'There was nothing to challenge.' })}
        ${ensureArray(m.remembered).length ? `<h2 class="h-sec ms-mem">What HERMES remembers</h2><ul class="kn">${m.remembered.map((x) => `<li>${escapeHtml(x.replace(/^Remembered: o/, 'O'))}</li>`).join('')}</ul>` : ''}</section></div>
      ${lost.length ? `<section><h2 class="h-sec">What the new version no longer offers</h2><ul class="kn">${lost.map((x) => `<li><span class="mono">${escapeHtml(x.use)}</span>, used in <span class="mono">${escapeHtml(x.where)}</span>: ${escapeHtml(x.why)}</li>`).join('')}</ul></section>` : ''}
      ${ensureArray(r.edits).length ? `<section><h2 class="h-sec">The repair to your code</h2>${r.edits.map((e) => `<p>${escapeHtml(e.why)} <span class="mono">${escapeHtml(e.file)}</span></p><div class="df">${String(e.removed).split('\n').map((l) => `<div class="df-del"><b><span class="sr-only">removed</span>−</b><span>${escapeHtml(l)}</span></div>`).join('')}${String(e.added).split('\n').map((l) => `<div class="df-add"><b><span class="sr-only">added</span>+</b><span>${escapeHtml(l)}</span></div>`).join('')}</div>`).join('')}</section>` : ''}
      ${diff.length ? `<section><h2 class="h-sec">Same call, different answer</h2>${diff.map((d) => `<div class="cmp"><p>Your code in <span class="mono">${escapeHtml(d.where)}</span> calls <span class="mono">${escapeHtml(d.function)}(${escapeHtml(d.input)})</span></p><div class="df"><div class="df-del"><b>Before</b><span>${escapeHtml(d.old)}</span></div><div class="df-add"><b>After</b><span>${escapeHtml(d.new)}</span></div></div></div>`).join('')}</section>` : ''}
      ${beh.kept ? `<section><h2 class="h-sec">Tests HERMES wrote</h2><p>Each one passes on the version you have and fails when ${escapeHtml(m.package)} is broken on purpose.</p><ul class="kn">${ensureArray(beh.checks).map((c) => `<li>${escapeHtml(c)}</li>`).join('')}</ul><details class="v2-proof"><summary>See the test code</summary><pre class="v2-log" tabindex="0">${escapeHtml(beh.code || '')}</pre></details></section>` : ''}
      ${m.log_tail ? `<details class="v2-proof"><summary>See the test output</summary><pre class="v2-log" tabindex="0">${escapeHtml(m.log_tail)}</pre></details>` : ''}</div>`;
}

/** The answer to "may I install this?", for people and coding agents alike. */
export function renderInstallAnswer(r) {
  if (!r) return '';
  const word = { yes: 'Yes.', ask: 'Look first.', no: 'No.' }[r.answer] || 'Not checked.';
  return `<div class="ia is-${{ yes: 'safe', ask: 'caution', no: 'fix' }[r.answer] || 'none'}" role="status"><p class="ia-w">${word}</p><p>${escapeHtml(r.reason)}</p></div>
    <ul class="sc">${ensureArray(r.checks).map((c) => `<li class="${c.ok ? 'is-ok' : c.ok === false ? 'is-bad' : 'is-note'}"><i>${c.ok ? TICK : c.ok === false ? CROSS : ''}</i><span>${escapeHtml(c.what)} <span class="v2-muted">${escapeHtml(c.say)}</span></span></li>`).join('')}</ul>`;
}

export function renderInstallForm() {
  return `<section><h2 class="h-sec">May I install this?</h2><p class="v2-muted">Checks that it exists, known malware, known flaws, look-alike names, and whether you already have one that does the job.</p>
    <form class="ia-f"><label class="sr-only" for="ia-eco">Kind</label><select id="ia-eco"><option value="npm">npm</option><option value="pypi">Python</option></select>
      <label class="sr-only" for="ia-name">Package name</label><input type="text" id="ia-name" autocomplete="off" spellcheck="false" placeholder="Package name, like lodash" required><button type="submit" class="btn btn-primary">Check it</button></form><div class="ia-out" aria-live="polite"></div></section>`;
}

export function bindInstallForm(root, project = '') {
  const f = root.querySelector('.ia-f');
  if (!f) return;
  f.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const out = root.querySelector('.ia-out'); const name = f.querySelector('#ia-name').value.trim();
    if (!name) return;
    out.innerHTML = '<p class="v2-muted">Looking it up…</p>';
    try { out.innerHTML = renderInstallAnswer(await api.checkInstall(f.querySelector('#ia-eco').value, name, project)); } catch (e) { out.innerHTML = `<p>Could not check it: ${escapeHtml(e.message)}</p>`; }
  });
}

/** Buttons shared by every place that shows a finished fix. */
export function bindMissionActions(root) {
  root.addEventListener('click', async (ev) => {
    const b = ev.target.closest('[data-branch]'); const rep = ev.target.closest('[data-report]');
    if (rep) {
      ev.preventDefault();
      const text = await api.getProofReport(rep.getAttribute('data-report')).catch(() => null);
      if (text === null) return;
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([typeof text === 'string' ? text : String(text.report || '')], { type: 'text/plain' }));
      a.download = 'fix-report.txt'; a.click(); URL.revokeObjectURL(a.href);
    }
    if (!b) return;
    const note = (b.closest('.rdy-a, .ms-act') || root).querySelector('.fixc-note');
    b.disabled = true;
    if (note) note.textContent = 'Creating a branch on your computer…';
    try {
      const r = await api.approveCard(b.getAttribute('data-branch'));
      if (note) note.textContent = r && r.ok ? `${r.branch} is on your computer. Nothing was pushed.` : `Could not create the branch: ${(r && r.error) || 'unknown error'}`;
      if (!(r && r.ok)) b.disabled = false; else b.textContent = 'Branch created';
    } catch (e) { b.disabled = false; if (note) note.textContent = `Could not create the branch: ${e.message}`; }
  });
}

export function bindLevels(root) {
  root.addEventListener('change', async (ev) => {
    const box = ev.target.closest('[data-level-for]');
    if (!box) return;
    const level = ev.target.value; const old = box.querySelector('.is-on input');
    try {
      await api.setLevel(box.getAttribute('data-level-for'), level);
      box.querySelectorAll('label').forEach((l) => l.classList.toggle('is-on', l.contains(ev.target)));
      if (level === 'notify' && typeof Notification !== 'undefined' && Notification.permission === 'default') Notification.requestPermission();
    } catch { if (old) old.checked = true; }
  });
}

/** Follow the running mission and draw it live into ``slot``. Calls ``onFinish`` when it ends. */
export function followWork(slot, { project = '', onFinish = () => {} } = {}) {
  let stop = false; let timer = null; let last = ''; let had = false;
  const tick = async () => {
    if (stop || !slot.isConnected) return;
    let wait = 6000;
    try {
      const d = await api.getMissions(project ? { project } : {});
      const m = ensureArray(d.running)[0];
      if (m) {
        wait = 1200; had = true;
        const html = renderWorking(await api.getMission(m.id));
        if (html !== last && !stop) { last = html; slot.innerHTML = html; }
      } else if (had) { had = false; last = ''; slot.innerHTML = ''; onFinish(); }
    } catch { /* try again later */ }
    timer = setTimeout(tick, wait);
  };
  tick();
  return () => { stop = true; clearTimeout(timer); };
}

export async function renderMissionsView(container, store, params = {}) {
  let halt = () => {};
  container._viewCleanup = () => halt();
  const root = document.createElement('div');
  root.className = 'v2-view msv';
  root.innerHTML = params.id ? renderLoadingState('Opening this fix test…', 'h1') : `<div class="page-header-container v2-header"><div><h1>Fix tests</h1><p class="lead">HERMES tries each fix in a private copy, works through what breaks, and lets the Sceptic attack the result.</p></div></div><div id="ms-list" class="ms-list">${renderLoadingState('Loading…', 'h2')}</div>`;
  container.replaceChildren(root);
  bindMissionActions(root); bindLevels(root);
  try {
    if (params.id) {
      let timer = null; let last = ''; let off = false;
      const draw = async () => {
        const m = await api.getMission(params.id);
        if (off || !root.isConnected) return;
        const html = renderMission(m);
        if (html !== last) { last = html; root.innerHTML = html; }
        if (m.state === 'running' || m.state === 'queued') timer = setTimeout(() => draw().catch(() => {}), 1200);
      };
      halt = () => { off = true; clearTimeout(timer); };
      await draw();
    } else {
      const list = root.querySelector('#ms-list');
      const load = async () => {
        const [d, phone] = await Promise.all([api.getMissions(), api.getTelegram().catch(() => null)]);
        list.innerHTML = renderMissionList(d) + renderPhone(phone); bindPhone(list);
        halt(); halt = followWork(list.querySelector('#ms-now'), { onFinish: () => load().catch(() => {}) });
      };
      await load();
    }
    store.setConnection('healthy');
  } catch (e) { root.innerHTML = renderErrorState('Could not load this page', e.message || 'Something went wrong.', 'h1'); }
}
