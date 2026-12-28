/**
 * Pure pieces of the rebuilt screens (unit tested): verdict wall, fix list, three-week history,
 * the fix with its real checks, the path of a flaw, and the lines behind an answer.
 * Rule: everything shown comes from stored data. When a value is missing the piece says so or is left out.
 */
import { escapeHtml, ensureArray } from '../utils/adapters.js';
import { getIcon, hMark } from '../icons/index.js';

const KEYS = { 'Fix before deploy': 'fix', Caution: 'caution', 'Safe to deploy': 'safe' };
/** The one mapping from a deploy word to a colour. Anything unknown is "not checked", never "safe". */
export function verdictKey(word) { return KEYS[word] || 'none'; }

const NUM = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten'];
const num = (n) => NUM[n] || String(n);
const cap = (s) => { const t = String(s || '').trim(); return t ? t[0].toUpperCase() + t.slice(1) : ''; };
const stop = (s) => { const t = cap(s); return t && !/[.!?…]$/.test(t) ? `${t}.` : t; };
const of = (tiles, key) => ensureArray(tiles).filter((t) => verdictKey((t.deploy || {}).word) === key);
const plink = (p, tab = '') => `#/health?project=${encodeURIComponent(p)}${tab ? `&tab=${tab}` : ''}`;

/** The page title states the fact, so the answer is read before anything else. */
export function todayHeadline(tiles) {
  const list = ensureArray(tiles);
  if (!list.length) return 'Add your first project.';
  const bad = of(list, 'fix'); const warn = of(list, 'caution'); const none = of(list, 'none');
  if (bad.length === 1) return `${bad[0].project} isn’t safe to deploy.`;
  if (bad.length) return `${num(bad.length)} projects aren’t safe to deploy.`;
  if (warn.length === 1) return `Nothing urgent. ${warn[0].project} needs some care.`;
  if (warn.length) return `Nothing urgent. ${num(warn.length)} projects need some care.`;
  if (none.length === list.length) return 'Nothing could be checked yet.';
  if (none.length) return `Nothing urgent found. ${num(none.length)} project${none.length === 1 ? '' : 's'} couldn’t be checked.`;
  return list.length === 1 ? `${list[0].project} is safe to deploy.` : 'Everything is safe to deploy.';
}

/** Every project as a block: the colour is the verdict, urgent ones are bigger. */
export function renderWall(tiles) {
  const list = ensureArray(tiles);
  const bad = of(list, 'fix');
  const rest = [...of(list, 'caution'), ...of(list, 'none'), ...of(list, 'safe')];
  const big = (t) => {
    const d = t.deploy || {};
    const more = Number(d.blocking) > 1 ? `, and ${Number(d.blocking) - 1} more to fix` : '';
    return `<a class="td-block td-big is-fix" href="${plink(t.project)}">
      <span class="td-top"><span>${escapeHtml(t.project)}</span><span>${escapeHtml(d.word)}</span></span>
      <span class="td-say">${escapeHtml(d.headline || cap(d.reason))}</span>
      <span class="td-at mono">${escapeHtml(d.site ? `${d.site}${more}` : `in a package your app uses${more}`)}</span></a>`;
  };
  const small = (t) => {
    const d = t.deploy || {};
    return `<a class="td-block td-small is-${verdictKey(d.word)}" href="${plink(t.project)}"><strong>${escapeHtml(t.project)}</strong>
      <span class="td-word">${escapeHtml(d.word || 'Not checked')}</span><span class="td-why">${escapeHtml(cap(d.reason))}</span></a>`;
  };
  return `<section class="td-wall" aria-label="Every project, coloured by verdict">
    ${bad.length ? `<div class="td-row">${bad.map(big).join('')}</div>` : ''}
    ${rest.length ? `<div class="td-row">${rest.map(small).join('')}</div>` : ''}</section>`;
}

const BRANCH = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><circle cx="5" cy="4" r="2.4"/><circle cx="5" cy="16" r="2.4"/><circle cx="15" cy="16" r="2.4"/><path d="M5 6.5v7M15 13.5V8a4 4 0 0 0-4-4H9"/></svg>';
const URGENCY = { critical: 'Fix now', high: 'Fix soon', plan: 'Plan it', fyi: 'Can wait' };
export function urgencyWord(c) { return c.exposure === 'dev' ? 'Can wait' : (URGENCY[c.severity] || 'Plan it'); }
export function fixTitle(c) { if (c.patch && ensureArray(c.patch.packages).length) return c.patch.packages.length === 1 ? `Update ${c.patch.packages[0]} to a safe version` : `Move ${c.patch.packages.length} packages to safe versions`; return c.patch && c.patch.package ? `Update ${c.patch.package} to ${c.patch.version}` : (c.headline || 'Look at this'); }
const isNow = (c) => c.exposure !== 'dev' && ['critical', 'high'].includes(c.severity);

export function renderFixRow(c, { project = true } = {}) {
  const where = [project ? c.project : '', ensureArray(c.call_sites)[0] || (c.patch || {}).file || ''].filter(Boolean).join(' · ');
  return `${BRANCH}<span class="fx-b"><span class="fx-t">${escapeHtml(fixTitle(c))}</span>${where ? `<span class="fx-w mono">${escapeHtml(where)}</span>` : ''}</span><span class="fx-s">${urgencyWord(c)}</span>`;
}

/** Fixes across projects, listed the way pull requests are. */
export function renderFixList(cards, max = 5) {
  const list = ensureArray(cards).filter((c) => c && c.kind !== 'match');
  if (!list.length) return '<p class="fx">Nothing to fix right now.</p>';
  return `${list.slice(0, max).map((c) => `<a class="fx${isNow(c) ? ' is-now' : ''}" href="${plink(c.project)}">${renderFixRow(c)}</a>`).join('')}
    ${list.length > max ? `<p class="fx v2-muted">${list.length - max} more inside the projects above.</p>` : ''}`;
}

function shortDate(iso) {
  const [y, m, d] = String(iso || '').split('-').map(Number);
  return y ? new Date(y, m - 1, d).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : '';
}

/** One square per day. Days HERMES did not record are shown as such, never filled in. */
export function renderHistory(h, { only = '', big = false } = {}) {
  const dates = ensureArray(h && h.dates);
  const rows = ensureArray(h && h.projects).filter((r) => !only || r.project === only);
  if (!dates.length || !rows.length) return '<p class="v2-muted">No history yet. HERMES adds one square a day.</p>';
  const say = (r) => {
    const days = ensureArray(r.days); const last = (days[days.length - 1] || {}).word;
    let n = 0; for (let i = days.length - 1; i >= 0 && days[i].word === last; i -= 1) n += 1;
    return `${last || 'not recorded'} today${n > 1 ? `, the same for ${n} days` : ''}`;
  };
  return `<div class="hs${big ? ' hs-big' : ''}">${rows.map((r) => `<div class="hs-row">${big ? '' : `<a href="${plink(r.project, 'history')}">${escapeHtml(r.project)}</a>`}
      <div class="hs-days" role="img" aria-label="${escapeHtml(`${r.project}: ${say(r)}`)}">${ensureArray(r.days).map((d) => `<i class="${d.word ? `d-${verdictKey(d.word)}` : ''}" title="${escapeHtml(`${shortDate(d.date)}: ${d.word || 'no record'}`)}"></i>`).join('')}</div></div>`).join('')}
    <div class="hs-ends"><span>${escapeHtml(shortDate(dates[0]))}</span><span>Today</span></div>
    <div class="hs-key"><span><i class="vq vq-fix"></i>Fix before deploy</span><span><i class="vq vq-caution"></i>Caution</span><span><i class="vq vq-safe"></i>Safe</span><span><i class="vq vq-none"></i>Not checked</span><span><i class="vq"></i>No record</span></div></div>`;
}

/** The days on which the verdict changed, newest first, in words. */
export function renderChanges(h, project) {
  const row = ensureArray(h && h.projects).find((r) => r.project === project);
  const days = ensureArray(row && row.days).filter((d) => d.word);
  const moves = days.filter((d, i) => i > 0 && d.word !== days[i - 1].word).map((d) => ({ ...d, from: days[days.indexOf(d) - 1].word })).reverse();
  if (!moves.length) return `<p class="v2-muted">${days.length > 1 ? `No change in the ${days.length} days HERMES recorded.` : 'Only one day recorded so far. Changes will be listed here.'}</p>`;
  return `<ul class="kn">${moves.map((m) => `<li><b>${escapeHtml(shortDate(m.date))}</b> went from ${escapeHtml(m.from)} to <b>${escapeHtml(m.word)}</b></li>`).join('')}</ul>`;
}

export const PROJECT_TABS = [
  { key: 'fixes', label: 'Fixes', icon: 'wrench' }, { key: 'about', label: 'What it is', icon: 'projects' },
  { key: 'packages', label: 'Packages', icon: 'box' }, { key: 'history', label: 'History', icon: 'changes' },
];

/** The finding that decided the verdict (falls back to the most urgent one in the running app). */
export function leadCard(cards) {
  const live = ensureArray(cards).filter((c) => c.kind !== 'match' && c.exposure !== 'dev');
  const missed = (c) => ((c.facts || {}).call_check || {}).outcome === 'not_called' && Boolean(((c.proof || {}).witness || {}).agrees) && !(c.proof || {}).stale;
  return live.find((c) => isNow(c) && !missed(c)) || live[0] || null;
}

export function heroText(p) {
  const d = p.deploy || {}; const key = verdictKey(d.word); const c = leadCard(p.cards);
  const n = ensureArray((p.dossier || {}).dependencies).length;
  const pk = n ? `${n} package${n === 1 ? '' : 's'} checked.` : '';
  if (key === 'fix' && c) return `${stop(c.found)} ${stop(c.why_it_matters)}`;
  if (key === 'caution') return `You can deploy with care: ${stop(String(d.reason || '')).replace(/^./, (x) => x.toLowerCase())}`;
  if (key === 'safe') return `${stop(d.reason)} ${pk}`;
  return `${stop(d.reason || 'HERMES has not read this project yet')} So HERMES will not call it safe.`;
}

export function renderHero(p, name, tab = 'fixes') {
  const d = p.deploy || {}; const key = verdictKey(d.word); const c = leadCard(p.cards); const f = (c && c.facts) || {};
  const count = { fixes: ensureArray(p.cards).filter((x) => x.kind !== 'match').length, packages: ensureArray((p.dossier || {}).dependencies).length };
  const slim = tab !== 'fixes';
  return `<header class="pj-hero is-${key}">
    <div class="pj-bar"><a href="#/health">${getIcon('arrowLeft')}All projects</a><span class="pj-name">${escapeHtml(name)}</span>
      <nav class="pj-tabs" aria-label="Project pages">${PROJECT_TABS.map((t) => `<a href="${plink(name, t.key)}" data-tab="${t.key}"${t.key === tab ? ' aria-current="page"' : ''}>${getIcon(t.icon)}${t.label}${count[t.key] !== undefined ? ` ${count[t.key]}` : ''}</a>`).join('')}
        <a href="#/ask?project=${encodeURIComponent(name)}">${getIcon('ask')}Ask</a></nav></div>
    <div class="pj-main"><div class="pj-say"><h1><span class="sr-only">${escapeHtml(name)}: </span>${escapeHtml(d.word || 'Not checked')}.</h1>
      ${slim ? '' : `<p class="pj-p">${escapeHtml(heroText(p))}</p>
      ${key === 'fix' && (f.exploitation || (c && c.effort)) ? `<p class="pj-facts">${f.exploitation ? `<span>${escapeHtml(f.exploitation)}</span>` : ''}${c.effort ? `<span>${escapeHtml(cap(c.effort.replace('~', 'about ')))} to fix</span>` : ''}</p>` : ''}
      ${d.gap ? `<p class="pj-gap">Also: ${escapeHtml(d.gap)}.</p>` : ''}`}</div>
      ${slim || !c ? '' : renderFixCard(c)}</div></header>`;
}

/** Pure: what each of the four checks really says (from the test run, or from the step running now). */
export function checkRows(card, job = null) {
  const names = ['Installs cleanly', 'Builds', 'Your tests, before and after', 'Uses the fixed version'];
  const p = (job && job.result) || (!job && card.proof) || null;
  if (job && job.state === 'running') {
    const now = /^running your tests/i.test(job.stage || '') ? 2 : /^building/i.test(job.stage || '') ? 1 : 0;
    return names.map((name, i) => ({ name, state: i === now ? 'now' : 'wait', word: i === now ? 'Checking' : 'Waiting' }));
  }
  if (!p || !p.ok) return names.map((name) => ({ name, state: 'wait', word: 'Not run yet' }));
  const inst = p.install_after !== 'failed'; const b = p.tests_before || {}; const a = p.tests_after || {};
  const hasBuild = Boolean((p.commands || {}).build);
  const none = a.passed === null || a.passed === undefined;
  const tests = !inst ? { state: 'wait', word: 'Not reached' }
    : !none && !a.passed && !a.failed ? { state: 'wait', word: 'No test ran, so nothing is proved' }
    : none ? { state: 'wait', word: (p.commands || {}).test ? 'Result could not be read' : 'This project has no tests' }
      : p.verdict === 'Breaks tests' ? { state: 'fail', word: a.failed ? `${a.failed} now fail${a.failed === 1 ? 's' : ''}` : 'Fewer pass than before' }
        : a.failed ? { state: 'wait', word: `${a.failed} already failed before` }
          : { state: 'pass', word: `${b.passed ?? 0} passed before, ${a.passed} after` };
  return [
    { name: names[0], state: inst ? 'pass' : 'fail', word: inst ? 'Passed' : 'Failed' },
    { name: names[1], ...(!inst ? { state: 'wait', word: 'Not reached' } : !hasBuild ? { state: 'wait', word: 'No build step' } : p.build_after === 'failed' && p.build_before === 'failed' ? { state: 'wait', word: 'Already failed before' } : p.build_after === 'failed' ? { state: 'fail', word: 'Failed' } : { state: 'pass', word: 'Passed' }) },
    { name: names[2], ...tests },
    { name: names[3], state: inst ? 'pass' : 'wait', word: inst ? ensureArray(p.packages).length ? (p.packages.length === 1 ? 'Yes' : `Yes, all ${p.packages.length}`) : `Yes, ${p.installed || p.version || (card.patch || {}).version || ''}` : 'Not reached' },
  ];
}

/** Pure: the part of the fix box that changes while a test runs. One main button, always the next step. */
/** "Breaks tests" is the stored word; a project without tests can break too, so people read this one. */
export function verdictWord(v) { return v === 'Breaks tests' ? 'Breaks your code' : v; }

export function renderFixLive(card, job = null) {
  const p = (job && job.result) || card.proof || null;
  const busy = Boolean(job && job.state === 'running');
  const tick = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6.4l2.6 2.6L10 3.4" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
  const rows = checkRows(card, job).map((r) => `<li class="ck-${r.state}"><span class="ck-dot">${tick}</span><span class="ck-name">${r.name}</span><span class="ck-word">${escapeHtml(r.word)}</span></li>`).join('');
  const old = !busy && p && p.stale;
  const branch = !busy && !old && p && p.ok && p.verdict !== 'Breaks tests';
  const main = busy ? '<button type="button" class="btn btn-primary btn-big" disabled>Testing in a private copy</button>'
    : branch ? '<button type="button" class="btn btn-primary btn-big" data-act="branch">Create fix branch</button>'
      : `<button type="button" class="btn btn-primary btn-big" data-act="test">${p ? 'Test the fix again' : 'Test this fix'}</button>`;
  const note = busy ? `${job.stage || 'Starting'}. Your folder is not touched.`
    : old ? 'Your code changed after this test, so the result no longer counts. Test it again.'
      : p ? `${verdictWord(p.verdict)}. ${p.reason || ''}` : 'Runs in a private copy with no keys. Your folder is never touched.';
  return `<ul class="ck" aria-live="polite">${rows}</ul><div class="fixc-f">${main}
    <p class="fixc-note" role="status">${escapeHtml(note)}</p>
    <div class="fixc-more">${branch ? '<button type="button" class="lnk" data-act="test">Test again</button>' : busy ? '' : '<button type="button" class="lnk" data-act="branch">Create the branch without testing</button>'}
      <button type="button" class="lnk" data-act="copy">Copy the command</button><button type="button" class="lnk" data-act="dismiss">Dismiss</button></div>
    ${busy && ensureArray(job.steps).length ? renderThinking(job.steps) : ''}
    ${!busy && p && ensureArray(p.steps).length ? renderThinking(p.steps, { done: true, seconds: p.seconds, verb: 'Tested in' }) : ''}
    ${!busy && (job || {}).mission_id ? `<a class="lnk" href="#/missions?id=${encodeURIComponent(job.mission_id)}">See everything it checked</a>` : ''}
    ${!busy && p && p.log_tail ? `<details class="v2-proof"><summary>See the test output</summary><pre class="v2-log">${escapeHtml(p.log_tail)}</pre></details>` : ''}</div>`;
}

export function renderDiff(ch, { numbers = false } = {}) {
  if (!ch) return '';
  const n = numbers ? ch.line : '';
  return `<div class="df"><div class="df-del"><b><span class="sr-only">removed, line </span>${n || '−'}</b><span>${escapeHtml(ch.removed)}</span></div><div class="df-add"><b><span class="sr-only">added</span>+</b><span>${escapeHtml(ch.added)}</span></div></div>`;
}

export function renderFixCard(c) {
  const ch = c.change;
  if (!c.patch) {
    return `<section class="fixc" aria-label="What to do" data-card="${escapeHtml(c.id)}"><div class="fixc-h"><h2>What to do</h2></div>
      <p class="fixc-cmd">${escapeHtml(c.do_this || '')}</p>
      <div class="fixc-f"><button type="button" class="btn btn-primary btn-big" data-act="copy">Copy the command</button>
      <p class="fixc-note" role="status">HERMES can’t make this change by itself, so it can’t test it either.</p>
      <button type="button" class="lnk" data-act="dismiss">Dismiss</button></div></section>`;
  }
  return `<section class="fixc" aria-label="The fix" data-card="${escapeHtml(c.id)}">
    <div class="fixc-h"><h2>${ch ? 'The fix is one line' : escapeHtml(fixTitle(c))}</h2><span class="mono">${escapeHtml(ch ? `${ch.file}, line ${ch.line}` : (c.patch.file || ''))}</span></div>
    ${ch ? renderDiff(ch) : `<p class="fixc-cmd">${escapeHtml(cap(String(c.do_this || '').replace(/`/g, '')))}</p>`}
    <div class="fixc-live">${renderFixLive(c)}</div></section>`;
}

/** Pure: how a flaw reaches the app. Drawn only from recorded facts; dashed when HERMES could not be sure. */
export function renderPath(c) {
  if (!c || c.kind !== 'security' || c.exposure === 'dev' || !ensureArray(c.call_sites).length) return '';
  const f = c.facts || {}; const outcome = (f.call_check || {}).outcome;
  if (outcome === 'not_called') return '';
  const sure = outcome === 'called';
  const pk = String(ensureArray(f.packages)[0] || ((ensureArray(c.items)[0] || {}).package) || 'the package').replace(/(.)@/, '$1 ');
  const name = pk.split(' ')[0];
  const via = ensureArray(f.reach_path).filter((x) => x && x !== 'module top level');
  const fn = ensureArray(f.vulnerable_symbols)[0];
  const flaw = String((ensureArray(c.evidence)[0] || {}).title || '').replace(/^[A-Z]+-[\w-]+:\s*/, '');
  const li = (h, t, m) => `<li><div class="pt-l" aria-hidden="true"><i></i></div><h3>${escapeHtml(h)}</h3><p>${escapeHtml(t)}</p>${m ? `<span class="mono">${escapeHtml(m)}</span>` : ''}</li>`;
  return `<section aria-labelledby="pt-h"><h2 id="pt-h" class="h-sec">${sure ? 'How this flaw reaches your app' : 'How this flaw could reach your app'}</h2>
    <ol class="pt${sure ? '' : ' is-unsure'}">
      ${sure && via.length ? li('Someone using your app', 'Comes in through this part of your code.', via.join(' → ')) : ''}
      ${li('Your code', sure ? `Calls the unsafe part of ${name}.` : `Loads ${name}.`, ensureArray(c.call_sites)[0])}
      ${li(pk, 'This version has the flaw.', fn || '')}
      ${li('What can go wrong', stop(flaw) || 'See the public record below.', '')}</ol>
    ${sure ? '' : '<p class="v2-muted">HERMES could not tell whether your code calls the unsafe part, so it counts the flaw as real.</p>'}</section>`;
}

/** Pure: the big first word of an answer. Only for yes/no deploy questions, and only from the stored verdict. */
export function answerWord(question, a) {
  if (!a || !a.deploy || !/^\s*(is|are|can|should|could|may)\b.*\b(safe|deploy|release|publish|ship|launch|go live)/i.test(question || '')) return null;
  return { fix: { t: 'No.', c: 'is-no' }, caution: { t: 'Yes, with care.', c: 'is-long' }, safe: { t: 'Yes.', c: '' }, none: { t: 'Can’t say yet.', c: 'is-long' } }[verdictKey(a.deploy.word)];
}

/**
 * Pure: how HERMES got to an answer. Open and moving while it works, one closed line when it is done.
 * steps: [{title, lines, code}] from the server; `shown` of them are on screen, the last one is in progress unless done.
 */
export function renderThinking(steps, { done = false, seconds = null, shown = Infinity, open = null, verb = 'Thought for', expand = false } = {}) {
  const all = ensureArray(steps);
  const list = all.slice(0, shown);
  if (!list.length) return '';
  const last = list.length - 1;
  const took = seconds === null || seconds === undefined ? 'How I got there' : `${verb} ${Number(seconds) < 10 ? Number(seconds).toFixed(1) : Math.round(seconds)} s`;
  return `<details class="tk${done ? ' is-done' : ''}"${(open === null ? !done : open) ? ' open' : ''}>
    <summary>${hMark(!done)}<span class="tk-now">${escapeHtml(done ? took : list[last].title)}</span><span class="tk-n">${done ? `${list.length} steps` : ''}</span></summary>
    <ol>${list.map((s, i) => {
      const now = !done && i === last;
      const lines = ensureArray(s.lines);
      return `<li class="${now ? 'is-now' : s.state === 'bad' ? 'is-bad' : s.state === 'skip' || s.state === 'warn' ? 'is-soft' : ''}">${lines.length ? `<details${done && !expand ? '' : ' open'}><summary>${escapeHtml(s.title)}</summary><ul${s.code ? ' class="mono"' : ''}>${lines.map((x) => `<li>${escapeHtml(x)}</li>`).join('')}</ul></details>` : `<span class="tk-t">${escapeHtml(s.title)}</span>`}</li>`;
    }).join('')}</ol></details>`;
}

/** Pure: "The lines that prove it": the user's own code next to each numbered source. */
export function renderProofPanel(a) {
  const src = ensureArray(a && a.sources);
  const items = src.map((s, i) => ({ s, n: i + 1 })).filter(({ s }) => s.severity);
  if (!items.length) return '';
  return `<h2 class="h-sec">The lines that prove it</h2>${items.map(({ s, n }) => {
    const file = (s.code || {}).file || (s.change || {}).file || '';
    return `<article class="pf" id="src-${n}"><h3><span class="hq-n">${n}</span><span class="mono">${escapeHtml(file || s.project || '')}</span></h3><div class="pf-b">
      ${s.code ? `<div class="df"><div class="df-del"><b>${Number(s.code.line)}</b><span>${escapeHtml(s.code.text)}</span></div></div>` : ''}
      <p><strong>${escapeHtml(s.label)}.</strong>${s.detail ? ` ${escapeHtml(s.detail)}` : ''}</p>
      ${s.change ? `<p class="v2-muted">The fix, in ${escapeHtml(s.change.file)}:</p>${renderDiff(s.change, { numbers: true })}` : ''}</div></article>`;
  }).join('')}<p class="v2-muted">HERMES answers only from your projects. If it can’t find proof, it says so.</p>`;
}
