import test from 'node:test';
import assert from 'node:assert/strict';
import {
  renderContractCard, renderBriefBody, renderRunStrip, renderTiles, renderDossier,
  renderMatches, renderAnswer, formatElapsed, SEVERITY_WORDS,
} from '../src/views/v2.js';
import { chartBlock, prepareOption } from '../src/components/charts.js';
import { renderShell, NAV_ITEMS, V2_NAV_ITEMS } from '../src/components/shell.js';
import { renderHealthMatrix, renderHealthDetail, renderRadarSvg, renderRadarList, renderRoster } from '../src/views/v2.js';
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
  for (const label of ['Your project', 'Found', 'Why it matters', 'Do this']) assert.ok(html.includes(`<dt>${label}</dt>`));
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

test('brief renders at most what the API gave, empty state explains next step', () => {
  const html = renderBriefBody({ greeting: 'Good morning.', do_today: [card], worth_knowing: [{ ...card, id: 'c2', severity: 'fyi' }],
    run: { finished_at: '2026-12-27T07:15:00Z', duration_ms: 21000, projects: [{}, {}], unchecked: ['scorecard: timeout'], llm_providers: [] } });
  assert.ok(html.includes('Do today') && html.includes('Worth knowing'));
  assert.ok(html.includes('1 source could not be checked'));
  assert.ok(html.includes('deterministic (no keys)'));
  const empty = renderBriefBody({ empty: true, reason: 'HERMES has not run yet.' });
  assert.ok(empty.includes('No brief yet') && empty.includes('Sync'));
  assert.ok(renderRunStrip({ unchecked: [], projects: [] }).includes('All sources checked'));
});

test('tiles, dossier and matches render from data without inventing numbers', () => {
  const tiles = renderTiles([{ project: 'civic', critical: 2, high: 1, cards: 7, summary: [{ text: 'Pothole ledger.' }] }]);
  assert.ok(tiles.includes('#/health?project=civic') && tiles.includes('<b>2</b> critical'));
  assert.ok(renderTiles([]).includes('No projects'));
  const dossier = renderDossier({ summary: 'S', infra: ['Next.js'], stack: ['node'], mermaid: 'flowchart LR',
    capabilities: [{ text: 'web pages (3: /)', source: 'src/app/page.tsx:1', status: 'code' }, { text: 'Auction', source: 'README.md#What', status: 'readme' }],
    synthesis: { sentences: [{ text: 'A ledger.', evidence_ids: ['E1'] }], evidence: [{ id: 'E1', source: 'README summary' }] } });
  assert.ok(dossier.includes('A ledger.') && dossier.includes('No features could be identified'));
  const named = renderDossier({ interpretation: { summary: 'Plain summary.', produced_by: 'interpreter:groq',
    features: [{ id: 'F1', name: 'Skills management', description: 'Lets the app manage skills.', kind: 'api', evidence: ['api.py:10'] }],
    architecture: { layers: ['People', 'Interface', 'API', 'Logic', 'Data & services'],
      nodes: [{ id: 'ui', label: 'Web app', kind: 'ui', layer: 1 }, { id: 'F1', label: 'Skills management', kind: 'api', layer: 2, health: 'critical', issues: 2 }],
      edges: [{ src: 'ui', dst: 'F1', label: 'calls', evidenced: false }] } } });
  assert.ok(named.includes('Skills management') && named.includes('Where in the code') && named.includes('named by groq'));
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
  assert.ok(html.includes('<code>c1</code>') && html.includes('#/health?project=civic') && html.includes('<br>'));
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

test('companion nav group renders every v2 page with an icon', () => {
  const html = renderShell({ view: 'brief', connectionStatus: 'healthy' });
  for (const item of V2_NAV_ITEMS) {
    assert.ok(html.includes(`href="#/${item.id}"`));
    assert.ok(getIcon(item.icon).startsWith('<svg'));
  }
  assert.ok(html.includes('aria-current="page"') && html.includes('Companion'));
  assert.ok(NAV_ITEMS.every((n) => !V2_NAV_ITEMS.some((v) => v.id === n.id)));
});

test('health matrix cells explain themselves; radar has numbered dots and a plain list', () => {
  const rows = [{ project: 'civic', security: 'critical', freshness: 'ok', maintenance: 'plan', license: 'ok',
    counts: { security: 3, dependencies: 40 }, why: { security: [{ severity: 'critical', headline: 'next-auth@4', do_this: 'npm audit fix' }] } }];
  const m = renderHealthMatrix(rows);
  assert.ok(m.includes('data-dim="security"') && m.includes('Critical') && m.includes('3 findings') && m.includes('Select any cell'));
  assert.ok(renderHealthDetail(rows[0], 'security').includes('next-auth@4'));
  assert.ok(renderHealthDetail(rows[0], 'license').includes('nothing found'));
  const entries = [{ name: 'fixmystreet', ring: 'trial', quadrant: 'projects', project: 'civic', what: 'A civic reporting app.', why: 'Both deal with potholes.', next_step: 'Compare dedupe.', url: 'https://github.com/x/y' }];
  const svg = renderRadarSvg(entries);
  assert.ok(svg.includes('href="#rd-item-1"') && svg.includes('Similar projects') && svg.includes('Trial'));
  const list = renderRadarList(entries);
  for (const label of ['What it is', 'Why it is here', 'Next step', 'For civic']) assert.ok(list.includes(label));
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
