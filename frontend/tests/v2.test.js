import test from 'node:test';
import assert from 'node:assert/strict';
import {
  renderContractCard, renderBriefBody, renderRunStrip, renderTiles, renderDossier,
  renderMatches, renderAnswer, formatElapsed, SEVERITY_WORDS,
} from '../src/views/v2.js';
import { chartBlock, prepareOption } from '../src/components/charts.js';
import { renderShell, NAV_ITEMS, V2_NAV_ITEMS } from '../src/components/shell.js';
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
  assert.ok(dossier.includes('A ledger.<sup') && dossier.includes('README') && dossier.includes('v2-mermaid'));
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
