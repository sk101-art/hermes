import test from 'node:test';
import assert from 'node:assert/strict';
import { renderCourtCard, renderRationale, summarizeVerdicts, courtLabel } from '../src/views/court.js';
import { NAV_ITEMS } from '../src/components/shell.js';

const verdict = {
  label: 'contradicted',
  confidence: 0.69,
  rationale: 'Independent evidence contradicts this claim [ev:a, ev:b].',
  claim: { text: 'Nova scores <b>71%</b>', subject: 'Nova-7B', kind: 'benchmark', source_url: 'https://lab.example/post' },
  evidence: [
    { id: 'ev:a', stance: 'contradicts', party: 'independent', url: 'https://r.example', title: 'Replication', quote: 'We got 58%.' },
    { id: 'ev:b', stance: 'supports', party: 'vendor', url: 'https://lab.example/post', title: 'Launch post' },
    { id: 'ev:c', stance: 'neutral', party: 'independent', url: 'https://x.example', title: 'Unrelated' },
  ],
  checks: [{ check: 'replication', status: 'fail', note: '58 vs claimed 71' }],
};

test('court card escapes claim text and shows stamp verdict', () => {
  const html = renderCourtCard(verdict, 3);
  assert.ok(html.includes('&lt;b&gt;71%&lt;/b&gt;'));
  assert.ok(!html.includes('<b>71%</b>'));
  assert.ok(html.includes('aria-label="Verdict: Contradicted"'));
  assert.ok(html.includes('data-label="contradicted"'));
});

test('court card numbers only non-neutral evidence and links citations to it', () => {
  const html = renderCourtCard(verdict, 3);
  assert.ok(html.includes('id="court-ev-3-1"') && html.includes('id="court-ev-3-2"'));
  assert.ok(!html.includes('Unrelated'));
  assert.ok(html.includes('href="#court-ev-3-1"') && html.includes('href="#court-ev-3-2"'));
  assert.ok(!html.includes('[ev:'));
});

test('vendor evidence is labelled as not counted', () => {
  const html = renderCourtCard(verdict, 0);
  assert.ok(html.includes('vendor · not counted'));
  assert.ok(html.includes('is-vendor'));
});

test('rationale drops citations to evidence that does not exist', () => {
  const out = renderRationale('Backed by [ev:ghost].', new Map(), 0);
  assert.ok(!out.includes('ev:ghost') && !out.includes('court-cite'));
});

test('unknown verdict labels degrade neutrally', () => {
  assert.equal(courtLabel('bogus'), 'Unrecognized verdict');
  const html = renderCourtCard({ ...verdict, label: 'bogus' }, 0);
  assert.ok(html.includes('data-label="unsupported"'));
});

test('summary counts flagged verdicts', () => {
  const s = summarizeVerdicts([{ label: 'overstated' }, { label: 'contradicted' }, { label: 'supported' }]);
  assert.deepEqual([s.total, s.flagged, s.counts.supported], [3, 2, 1]);
});

test('Claim Court is reachable from navigation', () => {
  assert.ok(NAV_ITEMS.some((n) => n.id === 'court' && n.icon === 'court'));
});

test('agent trace shows who decided each step and escapes arguments', () => {
  const html = renderCourtCard({
    ...verdict,
    tool_trace: [
      { step: 0, by: 'guard', tool: 'huggingface_model', arg: 'org/<x>', why: 'vendor artifact', found: 1 },
      { step: 1, by: 'llm', tool: 'arxiv_search', arg: 'Nova replication', why: 'find papers', found: 2 },
      { step: 2, by: 'llm', tool: 'finish', arg: '', why: 'enough', found: 0 },
    ],
  }, 0);
  assert.ok(html.includes('How the agent investigated'));
  assert.ok(html.includes('court-step-guard') && html.includes('court-step-llm'));
  assert.ok(html.includes('org/&lt;x&gt;') && !html.includes('org/<x>'));
  assert.ok(html.includes('2 found'));
});

test('lookup steps show the real names the agent found', () => {
  const html = renderCourtCard({ ...verdict, tool_trace: [
    { step: 0, by: 'llm', tool: 'find_repo', arg: 'DeepSeek-V3', why: 'look it up', found: 1, leads: ['deepseek-ai/DeepSeek-V3 (99000 stars)', '<b>x</b>'] },
  ] }, 0);
  assert.ok(html.includes('found: deepseek-ai/DeepSeek-V3 (99000 stars)'));
  assert.ok(html.includes('&lt;b&gt;x&lt;/b&gt;') && !html.includes('<b>x</b>'));
});

import { renderSummaryBody } from '../src/views/briefing.js';

test('briefing digest renders a readable lede and folds the raw text away', () => {
  const html = renderSummaryBody({
    total_items: 2, must_know_count: 0, project_relevant_count: 1,
    summary_text: '====================\nHERMES — MORNING INTELLIGENCE BRIEFING\nDate: 2026-12-27\n====================\n\nWHAT CHANGED / CORRECTIONS\n01. [0.51] "a <b>" thing',
  });
  assert.ok(html.includes('2 signals today'));
  assert.ok(html.includes('<details class="briefing-plaintext">'));
  assert.ok(html.includes('&lt;b&gt;') && !html.includes('"a <b>"'));
});

test('plain summaries still render as a paragraph', () => {
  const html = renderSummaryBody({ summary_text: 'Engineering summary of the day.' });
  assert.ok(html.includes('Engineering summary of the day.') && !html.includes('<details'));
});

test('evidence strength words', async () => {
  const { strengthWord } = await import('../src/views/court.js');
  assert.deepEqual([strengthWord(0.1), strengthWord(0.35), strengthWord(0.55), strengthWord(0.85)], ['None found', 'Weak', 'Moderate', 'Strong']);
});
