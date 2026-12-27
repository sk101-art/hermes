import test from 'node:test';
import assert from 'node:assert/strict';
import * as s from '../src/views/screens.js';
import { renderNavProjects, renderSubnav, MENU } from '../src/components/shell.js';
import { chartBlock, prepareOption } from '../src/components/charts.js';

const t = (project, word, extra = {}) => ({ project, deploy: word ? { word, reason: 'because', ...extra } : undefined });
const base = { id: 'c', project: 'ascel', kind: 'security', severity: 'critical', exposure: 'shipped', headline: 'git 1 has a hole', found: 'Bad.', why_it_matters: 'Yours.',
  do_this: 'pip install -U git', call_sites: ['api.py:4'], items: [{ package: 'git' }], evidence: [{ title: 'GHSA-aa-bb: strangers run commands', url: 'https://x.y' }],
  facts: { packages: ['git@1.0'], call_check: { outcome: 'called' }, reach_path: ['import_repo'], vulnerable_symbols: ['clone'] }, patch: { package: 'git', version: '2', file: 'r.txt' } };

test('unknown words are never shown as safe', () => {
  assert.equal(s.verdictKey('Safe to deploy'), 'safe');
  for (const w of [undefined, '', 'Not checked', 'something new']) assert.equal(s.verdictKey(w), 'none');
  assert.ok(s.renderWall([t('a', null)]).includes('Not checked'));
  assert.ok(renderNavProjects({ projects: [{ project: 'a', days: [{ word: null }] }] }).includes('vq-none'));
});

test('the headline states the worst fact', () => {
  assert.equal(s.todayHeadline([t('a', 'Fix before deploy'), t('b', 'Fix before deploy'), t('c', 'Caution')]), 'Two projects aren’t safe to deploy.');
  assert.equal(s.todayHeadline([t('a', 'Fix before deploy'), t('c', 'Caution')]), 'a isn’t safe to deploy.');
  assert.ok(s.todayHeadline([t('a', 'Safe to deploy'), t('b', 'Not checked')]).includes('couldn’t be checked'));
  assert.equal(s.todayHeadline([t('a', 'Safe to deploy'), t('b', 'Safe to deploy')]), 'Everything is safe to deploy.');
  assert.equal(s.todayHeadline([]), 'Add your first project.');
});

test('history shows days without a record as such and lists real changes only', () => {
  const h = { dates: ['2026-12-26', '2026-12-27', '2026-12-28'], projects: [{ project: 'a', days: [{ date: '2026-12-26', word: null }, { date: '2026-12-27', word: 'Caution' }, { date: '2026-12-28', word: 'Fix before deploy' }] }] };
  const html = s.renderHistory(h);
  assert.ok(html.includes('<i class="" title="') && html.includes('no record') && html.includes('d-fix') && html.includes('No record'));
  assert.ok(s.renderChanges(h, 'a').includes('went from Caution to <b>Fix before deploy</b>'));
  assert.ok(s.renderHistory(null).includes('No history yet'));
});

test('checks say only what the test run proved', () => {
  assert.ok(s.checkRows(base).every((r) => r.state === 'wait' && r.word === 'Not run yet'));
  const ok = { ok: true, verdict: 'Safe to merge', version: '2', install_after: 'passed', build_after: 'passed', tests_before: { passed: 3 }, tests_after: { passed: 3 }, commands: { build: ['b'], test: ['t'] } };
  assert.ok(s.checkRows({ ...base, proof: ok }).every((r) => r.state === 'pass'));
  const none = s.checkRows({ ...base, proof: { ...ok, verdict: 'Review needed', tests_after: { passed: null }, commands: {} } });
  assert.equal(none[1].word, 'No build step');
  assert.equal(none[2].word, 'This project has no tests');
  assert.equal(none[2].state, 'wait');
  const bad = s.checkRows({ ...base, proof: { ...ok, install_after: 'failed' } });
  assert.deepEqual(bad.map((r) => r.state), ['fail', 'wait', 'wait', 'wait']);
  const run = s.checkRows(base, { state: 'running', stage: 'Running your tests (after the fix, network off)' });
  assert.equal(run[2].word, 'Checking');
  assert.ok(!run.some((r) => r.state === 'pass'));
});

test('one main button: test first, then branch, and never branch first after a break', () => {
  const main = (h) => (h.match(/btn-big"[^>]*data-act="(\w+)"/) || [])[1];
  assert.equal(main(s.renderFixLive(base)), 'test');
  assert.equal(main(s.renderFixLive({ ...base, proof: { ok: true, verdict: 'Safe to merge' } })), 'branch');
  assert.equal(main(s.renderFixLive({ ...base, proof: { ok: true, verdict: 'Breaks tests' } })), 'test');
  assert.equal(main(s.renderFixLive(base, { state: 'running', stage: 'x' })), undefined);
  assert.ok(!s.renderFixCard({ ...base, patch: null }).includes('data-act="test"'));
});

test('the path is solid only when the call was proved, dashed when unsure, absent when not called', () => {
  assert.ok(s.renderPath(base).includes('How this flaw reaches your app') && s.renderPath(base).includes('import_repo'));
  const unsure = s.renderPath({ ...base, facts: { ...base.facts, call_check: { outcome: 'unknown' } } });
  assert.ok(unsure.includes('is-unsure') && unsure.includes('could reach') && !unsure.includes('import_repo'));
  assert.equal(s.renderPath({ ...base, facts: { ...base.facts, call_check: { outcome: 'not_called' } } }), '');
  assert.equal(s.renderPath({ ...base, exposure: 'dev' }), '');
});

test('the big answer word appears only for deploy questions and follows the stored verdict', () => {
  const a = (w) => ({ deploy: { word: w } });
  assert.equal(s.answerWord('Is ascel safe to deploy?', a('Fix before deploy')).t, 'No.');
  assert.equal(s.answerWord('can I ship forex', a('Safe to deploy')).t, 'Yes.');
  assert.equal(s.answerWord('Is x safe?', a('Not checked')).t, 'Can’t say yet.');
  assert.equal(s.answerWord('What should I fix first?', a('Fix before deploy')), null);
  assert.equal(s.answerWord('Is x safe?', {}), null);
});

test('proof panel escapes code and keeps the numbers of the sources', () => {
  const h = s.renderProofPanel({ sources: [{ label: 'about', kind: 'project' }, { label: 'hole', severity: 'high', code: { file: 'a.py', line: 7, text: '<script>x' }, change: { file: 'r.txt', line: 2, removed: 'git==1', added: 'git>=2' } }] });
  assert.ok(h.includes('id="src-2"') && h.includes('&lt;script&gt;x') && h.includes('git&gt;=2'));
  assert.equal(s.renderProofPanel({ sources: [{ label: 'about' }] }), '');
});

test('every tab has an icon and its words', () => {
  for (const m of MENU.filter((x) => x.members.length > 1)) {
    const h = renderSubnav({ view: m.members[0][0] });
    assert.equal((h.match(/<svg/g) || []).length, m.members.length);
    for (const [, label] of m.members) assert.ok(h.includes(label));
  }
  const hero = s.renderHero({ deploy: { word: 'Caution', reason: 'X' }, cards: [], dossier: {} }, 'p');
  assert.ok(hero.includes('<h1>') && (hero.match(/data-tab=/g) || []).length === 4 && hero.includes('#/ask?project=p'));
});

test('empty charts become a sentence, and old stored colours are replaced', () => {
  const none = chartBlock({ id: 'x', title: 'Known problems', summary: '0 known problems.', table: [] });
  assert.ok(!none.includes('v2-chart-canvas') && none.includes('0 known problems.'));
  assert.equal(prepareOption({ color: ['#84600F'] }).color[0], '#4a63a3');
});

test('a project that was not checked never shows "all clear" anywhere', async () => {
  const v = await import('../src/views/v2.js');
  const m = v.renderHealthMatrix([{ project: 'x', security: 'ok', deploy: { word: 'Not checked', reason: 'no package list found' }, counts: { dependencies: 0 } }]);
  assert.ok(!m.includes('All clear') && !m.includes('nothing found') && m.includes('Not checked'));
  assert.ok(v.renderFixesTab([], { word: 'Not checked' }).includes('package.json'));
});

test('thinking is open and moving while it works, one closed line when done', () => {
  const steps = [{ title: 'Read what I know', lines: ['<b>x'] }, { title: 'Opened your code', lines: ['api.py, line 4: import git'], code: true }];
  const live = s.renderThinking(steps, { shown: 1 });
  assert.ok(live.includes('class="tk" open') && live.includes('is-busy') && live.includes('is-now') && live.includes('&lt;b&gt;x') && !live.includes('Opened your code'));
  const done = s.renderThinking(steps, { done: true, seconds: 3.42 });
  assert.ok(done.includes('Thought for 3.4 s') && done.includes('2 steps') && !done.includes('is-busy') && !done.includes(' open'));
  assert.equal(s.renderThinking([]), '');
});
