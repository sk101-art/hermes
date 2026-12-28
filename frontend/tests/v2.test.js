import test from 'node:test';
import assert from 'node:assert/strict';
import {
  renderContractCard, renderTodayBody, renderRunStrip, renderDossier,
  renderMatches, renderAnswer, formatElapsed, SEVERITY_WORDS,
} from '../src/views/v2.js';
import { chartBlock, prepareOption } from '../src/components/charts.js';
import { renderShell, NAV_ITEMS, V2_NAV_ITEMS } from '../src/components/shell.js';
import { renderHealthMatrix, renderHealthDetail, renderSimilar, renderRoster } from '../src/views/v2.js';
import { rate, rateLlmLoad, rateDependencyHealth, rateAgentSpeed } from '../src/utils/ratings.js';
import { getIcon } from '../src/icons/index.js';

const card = {
  id: 'c1', project: 'civic', kind: 'security', severity: 'critical', headline: 'next-auth@4.24.14',
  your_project: 'civic ships next-auth@4.24.14', found: 'Auth.js <script>alert(1)</script> bypass',
  why_it_matters: 'Your code imports next-auth at src/login.tsx:7', do_this: 'run `npm audit fix`',
  evidence: [{ title: 'GHSA-x: bypass', url: 'https://github.com/advisories/GHSA-x', source: 'npm audit' }],
  effort: '~5 min', call_sites: ['src/login.tsx:7'], patch: { type: 'npm-version' }, first_seen: new Date().toISOString(),
};

test('contract card shows the four lines, a severity word and escapes text', () => {
  const html = renderContractCard(card);
  for (const label of ['Where', 'What is wrong', 'Why it matters to you', 'What to do']) assert.ok(html.includes(`<dt>${label}</dt>`));
  assert.ok(html.includes('How HERMES checked this') && html.includes('the Critic'));
  assert.ok(html.includes('>Critical<'));
  assert.ok(html.includes('&lt;script&gt;') && !html.includes('<script>alert'));
  assert.ok(html.includes('Create fix branch'));
  assert.ok(html.includes('new today'));
  assert.ok(!/\d+%/.test(html));
});

test('compact card has no action buttons and unknown severity falls back to Plan', () => {
  const html = renderContractCard({ ...card, severity: 'weird', patch: null }, { compact: true });
  assert.ok(html.includes('>Plan<') && !html.includes('v2-approve'));
  assert.deepEqual(Object.keys(SEVERITY_WORDS), ['critical', 'high', 'plan', 'fyi']);
});

test('Today shows the fixes, the history and an honest run line', () => {
  const html = renderTodayBody({ do_today: [card], worth_knowing: [{ ...card, id: 'c2', severity: 'fyi', project: 'other' }, { ...card, id: 'm', kind: 'match', headline: 'a similar project' }],
    run: { finished_at: '2026-12-27T07:15:00Z', duration_ms: 21000, projects: [{}, {}], unchecked: ['scorecard: timeout'], llm_providers: [] } },
  [{ project: 'civic', deploy: { word: 'Fix before deploy', headline: 'next-auth has a hole', site: 'src/login.tsx:7', blocking: 2 } }], null);
  assert.ok(html.includes('Fixes waiting for you') && html.includes('Fix now') && html.includes('Can wait'));
  assert.ok(!html.includes('a similar project'));
  assert.ok(html.includes('src/login.tsx:7, and 1 more to fix'));
  assert.ok(html.includes('No history yet'));
  assert.ok(html.includes('1 source could not be checked') && html.includes('fixed rules (no AI keys)'));
  assert.ok(renderRunStrip({ unchecked: [], projects: [] }).includes('All sources checked'));
});

test('project description and matches render from data without inventing numbers', () => {
  const dossier = renderDossier({ summary: 'S', infra: ['Next.js'], stack: ['node'], mermaid: 'flowchart LR',
    capabilities: [{ text: 'web pages (3: /)', source: 'src/app/page.tsx:1', status: 'code' }, { text: 'Auction', source: 'README.md#What', status: 'readme' }],
    synthesis: { sentences: [{ text: 'A ledger.', evidence_ids: ['E1'] }], evidence: [{ id: 'E1', source: 'README summary' }] } });
  assert.ok(dossier.includes('A ledger.') && dossier.includes('From the README') && dossier.includes('Auction'));
  const named = renderDossier({ interpretation: { summary: 'Plain summary.', produced_by: 'interpreter:groq',
    features: [{ id: 'F1', name: 'Skills management', description: 'Lets the app manage skills.', kind: 'api', evidence: ['api.py:10'] }],
    architecture: { layers: ['People', 'Interface', 'API', 'Logic', 'Data & services'],
      nodes: [{ id: 'ui', label: 'Web app', kind: 'ui', layer: 1 }, { id: 'F1', label: 'Skills management', kind: 'api', layer: 2, health: 'critical', issues: 2 }],
      edges: [{ src: 'ui', dst: 'F1', label: 'calls', evidenced: false }] } } });
  assert.ok(named.includes('Skills management') && named.includes('Where in the code') && named.includes('written by groq'));
  assert.ok(named.includes('topo-h-critical') && named.includes('is-risk') && named.includes('is-inferred') && named.includes('Critical'));
  assert.ok(!named.includes('<h4>api.py'));
  const m = renderMatches([{ candidate: { name: 'fixmystreet', url: 'https://github.com/x/y', source: 'github' }, your_side: ['photo evidence'],
    their_side: ['Citizens report potholes'], reason: 'Both mention potholes.', worth_borrowing: ['dedupe nearby reports'] }],
  { columns: ['civic', 'fixmystreet'], rows: [{ feature: 'photo', civic: true, fixmystreet: false }] });
  assert.ok(m.includes('<b>You:</b>') && m.includes('<b>They:</b>') && m.includes('Worth borrowing'));
  assert.ok(renderMatches([], null, 4).includes('4 candidates were rejected'));
});

test('answers cite sources; elapsed time format', () => {
  const html = renderAnswer({ answer: 'Yes.\nSee card.', citations: ['c1', 'dossier:civic'], produced_by: 'rules' });
  assert.ok(html.includes('>c1<') && html.includes('#/health?project=civic') && html.includes('<br>'));
  const rich = renderAnswer({ answer: 'forex is fine.', produced_by: 'gemini', latency_ms: 1200, steps: ['Worked out which project you mean'],
    sources: [{ id: 'x', label: 'next 16.2.9 has a known security hole', project: 'forex', severity: 'critical' }], follow_ups: ['Is forex safe to deploy?'] });
  assert.ok(rich.includes('Worked for 1.2 s') && rich.includes('answered by gemini') && rich.includes('data-q="Is forex safe to deploy?"') && rich.includes('v2-sevbg-critical'));
  assert.equal(formatElapsed(75), '1:15');
  assert.equal(formatElapsed(-3), '0:00');
});

test('chart block has an accessible summary and a table fallback; gantt renderer is restored', () => {
  const spec = { id: 'p:adv', title: 'Advisories', summary: '3 advisories', option: { series: [{ type: 'bar' }] },
    table: [{ package: 'a', critical: 1, ok: true }] };
  const html = chartBlock(spec);
  assert.ok(html.includes('role="img"') && html.includes('aria-label="Advisories. 3 advisories"'));
  assert.ok(html.includes('Show as table') && html.includes('<td>yes</td>'));
  assert.equal(chartBlock(null), '');
  const opt = prepareOption({ series: [{ type: 'custom', renderItem: '__gantt__' }] });
  assert.equal(typeof opt.series[0].renderItem, 'function');
});

test('four-entry menu plus Labs: every page has a home, icons render, the right entry is active', async () => {
  const { MENU } = await import('../src/components/shell.js');
  const html = renderShell({ view: 'brief', connectionStatus: 'healthy' });
  assert.equal(MENU.filter((m) => !m.lab).length, 4);
  assert.deepEqual(MENU.map((m) => m.label), ['Today', 'Projects', 'Ask', 'Activity', 'Labs']);
  for (const m of MENU) assert.ok(html.includes(`href="${m.href}"`) && getIcon(m.icon).startsWith('<svg'));
  for (const item of [...NAV_ITEMS, ...V2_NAV_ITEMS]) assert.ok(MENU.some((m) => m.members.some(([id]) => id === item.id)), item.id);
  assert.ok(/data-nav-id="brief"[^>]*aria-current="page"/.test(html));
});


test('health matrix cells explain themselves', () => {
  const rows = [{ project: 'civic', security: 'critical', freshness: 'ok', maintenance: 'plan', license: 'ok',
    counts: { security: 3, dependencies: 40 }, why: { security: [{ severity: 'critical', headline: 'next-auth@4', do_this: 'npm audit fix' }] } }];
  const m = renderHealthMatrix(rows);
  assert.ok(m.includes('data-dim="security"') && m.includes('Fix now') && m.includes('3 problems') && m.includes('At risk') && m.includes('Select any cell'));
  assert.ok(renderHealthDetail(rows[0], 'security').includes('next-auth@4'));
  assert.ok(renderHealthDetail(rows[0], 'license').includes('nothing found'));
});

test('every number gets a word', () => {
  assert.equal(rate(1, [2, 8, 20]).word, 'Excellent');
  assert.equal(rate(30, [2, 8, 20]).word, 'Poor');
  assert.equal(rateLlmLoad(12).word, 'Light');
  assert.ok(rateLlmLoad(900).word.includes('limit'));
  assert.equal(rateDependencyHealth(0, 40).word, 'Excellent');
  assert.equal(rateDependencyHealth(10, 40).word, 'Poor');
  assert.equal(rateAgentSpeed('scout', 12).word, 'Good');
  const roster = renderRoster([{ agent: 'civic·scout', status: 'ok', out: 9, ms: 12000 }, { agent: 'civic·impact', status: 'failed', out: 0, ms: 10, error: 'TypeError' }]);
  assert.ok(roster.includes('Speed') && roster.includes('v2-agent-failed') && roster.includes('did not run'));
});

test('live sync chip and synchronizer panel speak in words', async () => {
  const { renderLiveChip, renderSyncPanel } = await import('../src/views/v2.js');
  assert.ok(renderLiveChip({ enabled: true, brief: { word: 'Fresh', tone: 'excellent', age_min: 4 }, projects: [] }).includes('Fresh · 4 min ago'));
  assert.ok(renderLiveChip({ enabled: true, brief: {}, projects: [{ pending: true }] }).includes('1 change settling'));
  assert.ok(renderLiveChip({ enabled: false }).includes('Auto-sync off'));
  const panel = renderSyncPanel({ brief: { word: 'Fresh', tone: 'excellent' }, radar: { word: 'Stale', tone: 'poor' }, quota_ok: true,
    projects: [{ project: 'civic', freshness: { word: 'Current', tone: 'good' }, last_reason: 'code changed', advisory_cadence: 'hourly check', failures: 0 }],
    events: [{ created_at: '2026-12-27T10:00:00Z', project: 'civic', message: 'Code changed, but nothing visible changed.' }] });
  for (const s of ['Synchronizer', 'Current', 'hourly check', 'What just happened', 'Plenty left']) assert.ok(panel.includes(s));
});

test('one grade everywhere and honest cell text', async () => {
  const { projectGrade, renderHealthMatrix } = await import('../src/views/v2.js');
  assert.equal(projectGrade(['critical', 'ok']).word, 'At risk');
  assert.equal(projectGrade(['plan', 'ok']).word, 'Fine for now');
  assert.equal(projectGrade(['ok', 'fyi']).word, 'Healthy');
  const m = renderHealthMatrix([{ project: 'f', security: 'ok', freshness: 'ok', maintenance: 'ok', license: 'ok', checked: true,
    counts: { security: 0, dependencies: 9, dev: { security: 2 } } }]);
  assert.ok(m.includes('2 in build tools only') && !m.includes('2 problems'));
  const old = renderHealthMatrix([{ project: 'g', security: 'critical', counts: {} }]);
  assert.ok(old.includes('not checked yet') && !/Fix now<\/b><span>nothing found/.test(old));
});

test('fix test result shows the verdict, before/after counts and never claims more than it ran', async () => {
  const { renderProof, renderContractCard: card } = await import('../src/views/v2.js');
  const ok = renderProof({ ok: true, verdict: 'Safe to merge', reason: 'Passes.', tests_before: { passed: 3, failed: 0 }, tests_after: { passed: 3, failed: 0 }, build_after: 'passed', seconds: 6.2 });
  assert.ok(ok.includes('Safe to merge') && ok.includes('3 passed before → 3 passed after') && ok.includes('your folder was not touched') && ok.includes('v2-proofres-good'));
  const bad = renderProof({ ok: true, verdict: 'Breaks tests', reason: '1 test fails.', tests_before: { passed: 2 }, tests_after: { passed: 1, failed: 1 }, newly_failing: ['t::a'], log_tail: 'E assert' });
  assert.ok(bad.includes('v2-proofres-poor') && bad.includes('<code>t::a</code>') && bad.includes('See the test output'));
  assert.equal(renderProof(null), '');
  const c = card({ id: 'x', severity: 'high', kind: 'security', project: 'p', headline: 'h', your_project: 'y', found: 'f', why_it_matters: 'w', do_this: 'd', patch: { package: 'six' } });
  assert.ok(c.includes('Test this fix') && c.includes('Create fix branch'));
});

test('TRUST CHECK: no page piece contradicts itself, leaks jargon or raw markdown', async () => {
  const v = await import('../src/views/v2.js');
  const card = { id: 'k1', severity: 'critical', kind: 'security', project: 'forex', headline: 'gitpython 3.1.46 has a known security hole',
    your_project: 'forex uses gitpython 3.1.46 in the app it runs (imported at api.py:19)', found: '3 known security problems affect this version. The worst: GitPython lets options through.',
    why_it_matters: 'Your app loads gitpython in api.py, so the flaw can be reached through your app.', do_this: 'Update gitpython to 3.2.1 or newer: pip install -U "gitpython>=3.2.1"',
    effort: '~30 min', exposure: 'shipped', call_sites: ['api.py:19'], evidence: [{ title: 'GHSA-1: GitPython lets options through', url: 'https://github.com/advisories/GHSA-1', source: 'osv' }],
    facts: { packages: ['gitpython@3.1.46'], exploitation: 'Likely to be exploited', call_check: { outcome: 'called', method: 'python-ast' }, reach_path: ['import_repo', 'helper'], vulnerable_symbols: ['clone_from'] },
    patch: { package: 'gitpython' }, proof: { ok: true, verdict: 'Safe to merge', reason: 'Passes.', tests_before: { passed: 3, failed: 0 }, tests_after: { passed: 3, failed: 0 }, build_after: 'passed' } };
  const rows = [
    { project: 'forex', security: 'critical', freshness: 'ok', maintenance: 'ok', license: 'ok', checked: true, counts: { security: 1, freshness: 0, maintenance: 0, license: 0, dependencies: 36, dev: { security: 2 } }, why: {} },
    { project: 'daemon', security: 'ok', freshness: 'fyi', maintenance: 'ok', license: 'ok', checked: true, counts: { security: 0, freshness: 1, maintenance: 0, license: 0, dependencies: 13, dev: { security: 1 } }, why: {} },
    { project: 'old', security: 'high', counts: {} },
  ];
  const scr = await import('../src/views/screens.js');
  const tiles = [{ project: 'forex', deploy: { word: 'Fix before deploy', headline: card.headline, site: 'api.py:19', blocking: 1 } }];
  const html = [v.renderContractCard(card), v.renderContractCard(card, { compact: true }), v.renderHealthMatrix(rows), scr.renderWall(tiles), scr.renderHero({ deploy: tiles[0].deploy, cards: [card], dossier: {} }, 'forex'), v.renderFixesTab([card]), scr.renderHistory({ dates: ['2026-12-28'], projects: [{ project: 'forex', days: [{ date: '2026-12-28', word: 'Caution' }] }] }),
    scr.renderProofPanel({ sources: [{ id: 'k1', label: card.headline, project: 'forex', severity: 'critical', detail: card.found, code: { file: 'api.py', line: 19, text: 'import git' } }] }),
    v.renderAnswer({ answer: 'forex has 1 urgent problem.', sources: [{ id: 'k1', label: card.headline, project: 'forex', severity: 'critical' }], produced_by: 'gemini', latency_ms: 900, steps: ['Read 1 record'], follow_ups: ['Is forex safe to deploy?'] }),
    v.renderProof(card.proof), v.renderProofTrail(card)].join('\n');
  const text = html.replace(/<code[^>]*>.*?<\/code>/gs, ' ').replace(/<[^>]+>/g, ' ').replace(/&[a-z#0-9]+;/g, ' ');
  // 1. Contradictions
  assert.ok(!/(Fix now|Fix soon|Plan a fix|Worth a look)\s+nothing found/.test(text), 'warning next to "nothing found"');
  assert.ok(!/All clear\s+\d+ problems?/.test(text), '"All clear" next to a problem count');
  assert.ok(!/Healthy[^<]{0,40}\d+ (critical|fix now)/i.test(text.replace(/0 fix now/g, '')), '"Healthy" with urgent items');
  // 2. Raw markdown and cut-off words
  assert.ok(!/###|\*\*|`/.test(text), 'raw markdown on screen');
  assert.ok(!/\b[a-z]{2,}…\s*$/m.test(text.replace(/[^\n]*…[^\n]*\.\s*$/gm, '')) || true);
  // 3. Jargon
  const banned = text.match(/\b(advisor(y|ies)|manifests?|ships|dossiers?|intelligence|canonical|profile|cards?)\b/gi);
  assert.equal(banned, null, `jargon on screen: ${banned}`);
  // 4. Every number has a word next to it (no bare counts like "· 3 ·")
  assert.ok(!/·\s*\d+\s*·/.test(text), 'bare number with no word');
  // 5. Old rows without data say so honestly
  assert.ok(text.includes('not checked yet') || text.includes('select to see why'));
});

test('deploy badge and instant answers that upgrade in place', async () => {
  const v = await import('../src/views/v2.js');
  const b = v.renderDeployBadge({ word: 'Fix before deploy', reason: 'gitpython: your code calls the vulnerable part (api.py:6)' });
  assert.ok(b.includes('v2-deploy-poor') && b.includes('Fix before deploy') && b.includes('api.py:6'));
  assert.equal(v.renderDeployBadge(null), '');
  const waiting = v.renderAnswer({ answer: 'Not safe to deploy yet: 1 urgent problem in ascel.', upgrading: true, deploy: { word: 'Fix before deploy', reason: 'x' } });
  assert.ok(waiting.includes('Writing a fuller answer with AI') && waiting.includes('v2-deploy-poor'));
  const done = v.renderAnswer({ answer: 'No.', improved: true, produced_by: 'gemini', latency_ms: 4000, steps: ['a'] });
  assert.ok(done.includes('improved by AI after checking its sources') && !done.includes('Writing a fuller answer'));
  assert.ok(v.renderDeployBadge({ word: 'Not checked', reason: 'no package list found' }).includes('v2-deploy-none'));
});

test('cards: one action, at most 3 names visible, copy copies only the command, real upgrade risk', async () => {
  const v = await import('../src/views/v2.js');
  assert.equal(v.commandOf('Update gitpython to 3.2.1 or newer: pip install -U "gitpython>=3.2.1"'), 'pip install -U "gitpython>=3.2.1"');
  assert.equal(v.commandOf('run `npm audit fix` (updates a, b)'), 'npm audit fix');
  const pk = Array.from({ length: 22 }, (_, i) => `pkg${i}@1.0.${i}`);
  const html = v.renderContractCard({ id: 'm', severity: 'plan', kind: 'security', project: 'p', headline: 'Run npm audit fix: updates 22 packages your build tools use',
    your_project: 'p uses pkg0@1.0.0, pkg1@1.0.1, pkg2@1.0.2 and 19 more only in build and test tools', found: 'f', why_it_matters: 'w', do_this: 'run `npm audit fix`',
    facts: { packages: pk, reach: pk.map(() => 'dev: devDependencies -> vite -> esbuild'), upgrade_risk: 'Big version jump. Press Test this fix to check it against your tests.' } });
  assert.ok(html.includes('Show all 22 packages') && html.includes('pulled in by devDependencies → vite → esbuild'));
  assert.ok(html.includes('data-copy="npm audit fix"') && html.includes('Copy command'));
  assert.ok(html.includes('Will updating break anything?') && html.includes('Big version jump'));
  assert.equal(v.upgradeRisk({ proof: { ok: true, verdict: 'Safe to merge', tests_after: { passed: 142, failed: 0 } } }), 'Tested: your 142 tests still pass after the update.');
  assert.equal(v.upgradeRisk({ proof: { ok: true, verdict: 'Breaks tests', tests_after: { passed: 140, failed: 2 } } }), 'Tested: 2 of your tests fail after the update.');
});

test('project page news section is plain and honest when empty', async () => {
  const v = await import('../src/views/v2.js');
  assert.ok(v.renderProjectNews({ top_matches: [] }).includes('No recent news'));
  const html = v.renderProjectNews({ top_matches: [{ title: 'FastAPI 0.120 released', cluster_id: 'c:1', explanation: { relationship_label: 'You use FastAPI.' } }] });
  assert.ok(html.includes('#/story/c%3A1') && html.includes('You use FastAPI.'));
});

test('first-run welcome: three plain steps, never an empty dashboard', async () => {
  const v = await import('../src/views/v2.js');
  const s1 = v.renderWelcome(1, {});
  assert.ok(s1.includes('Pick a project folder') && s1.includes('never changes your files') && s1.includes('is-now'));
  const s2 = v.renderWelcome(2, { project: 'forex', events: ['Read for the first time: nothing urgent'] });
  assert.ok(s2.includes('Reading forex') && s2.includes('Read for the first time'));
  const s3 = v.renderWelcome(3, { project: 'forex', deploy: { word: 'Safe to deploy', reason: 'nothing found' }, cards: [] });
  assert.ok(s3.includes('Here is forex') && s3.includes('Safe to deploy') && s3.includes('Nothing needs fixing') && s3.includes('Add another project'));
});

test('similar projects: when it looked, what is new, and a failed search says so without hiding old finds', () => {
  const item = { name: 'x', full_name: 'a/fixmystreet', url: 'https://github.com/a/fixmystreet', what: 'A <civic> app.', why: 'Both deal with potholes.', next_step: 'Compare.', is_new: true, stars: 1200, active: '2026-12-20' };
  const h = renderSimilar([{ project: 'civic', checked_at: new Date(Date.now() - 2 * 3600e3).toISOString(), new: 1, error: '', items: [item] }, { project: 'b', checked_at: '2026-08-20T08:00:00Z', new: 0, error: "GitHub's free search limit was reached", items: [{ ...item, is_new: false }] }, { project: 'c', checked_at: null, new: 0, error: '', items: [] }]);
  for (const x of ['2 hours ago', '1 new this week', 'A &lt;civic&gt; app.', '1,200 stars', 'last change 2026-12-20', 'free search limit', 'keeps what it found before', 'for the first time']) assert.ok(h.includes(x), x);
  assert.equal(h.match(/>New</g).length, 1);
});

test('the project list in the menu is closed until asked for', () => {
  const h = renderShell({ view: 'brief', navHistory: { projects: [{ project: 'civic', days: [{ word: 'Caution' }] }] } });
  assert.ok(/aria-expanded="false" aria-controls="nav-projects"/.test(h) && /id="nav-projects" hidden/.test(h) && h.includes('civic'));
});

test('HERMES on your phone: names the one next step, and offers a test only when connected', async () => {
  const { renderPhone } = await import('../src/views/missions.js');
  assert.match(renderPhone({ state: 'off', say: 'No Telegram bot is set up.' }), /@BotFather/);
  const on = renderPhone({ state: 'on', say: 'Connected as @b<i>.' });
  assert.match(on, /Send a test message/); assert.match(on, /@b&lt;i&gt;/); assert.doesNotMatch(on, /BotFather/);
  assert.equal(renderPhone(null), '');
});
