import test from 'node:test';
import assert from 'node:assert/strict';
import { renderInstallAnswer, renderLevels, evidenceWords, renderLevel, renderMission, renderMissionList, renderReady, renderSceptic, renderTries, renderWorking, startedBy } from '../src/views/missions.js';
import { checkRows, leadCard, renderFixLive } from '../src/views/screens.js';
import { renderTodayBody } from '../src/views/v2.js';

const M = { id: 'm1', project: 'shop', card_id: 'c1', package: 'libx', title: 'Update libx to 2.0.0', trigger_by: 'new flaw', state: 'ready', verdict: 'Safe to merge', reason: 'Passes all 5 of your tests.',
  card_status: 'open', tries: 2, held: 3, doubts: 3, repaired: true, seconds: 8.2, log_tail: '', remembered: ['Remembered: on 2026-12-01, libx 1.9 broke your tests.'],
  steps: [{ title: 'Made a plan', state: 'ok', lines: ['Start with 2.0.0'] }, { title: 'Try 1', state: 'bad', lines: ['Breaks tests'] }],
  result: { ok: true, before_version: '1.0.0', install_after: 'passed', tests_after: { passed: 5, failed: 0 }, uses: { checked: 3, lost: [] }, compared: { compared: 4, same: 3, changed: [{ where: 'a.py:go', function: 'f', input: 'n=3', old: '6', new: '<7>' }] },
    behaviour: { kept: 2, changed: [], checks: ['Empty input gives an empty list'], code: 'def test_a(): pass' },
    tries: [{ version: '2.0.0', verdict: 'Breaks tests', reason: 'old() is gone.' }, { version: '2.0.0', repaired: true, verdict: 'Safe to merge', reason: 'ok' }],
    edits: [{ file: 'app.py', why: 'old() was renamed', removed: 'libx.old()', added: 'libx.new()' }], sceptic: [{ text: 'Really 2.0.0.', held: true, serious: true }, { text: 'Bad copy left.', held: false, serious: true }] } };

test('the ready strip says how many, shows proof in words, and has one button each', () => {
  assert.equal(renderReady([]), '');
  const one = renderReady([M]);
  assert.ok(one.includes('One fix is ready.') && one.includes('2 tries') && one.includes('Sceptic: 3 of 3 answers hold') && one.includes('small repair'));
  assert.equal(renderReady([M, { ...M, id: 'm2' }]).match(/data-branch=/g).length, 2);
  assert.ok(renderReady([M, M]).includes('2 fixes are ready.'));
});

test('evidence is measured facts with a word next to every number', () => {
  assert.deepEqual(evidenceWords(M.result), ['It installs', '5 of your tests pass', '3 of 3 uses in your code still work', '3 of 4 recorded calls gave the same result', '2 new tests written, 0 differences']);
  assert.deepEqual(evidenceWords({}), []);
});

test('a mission shows every try, the repair, changed answers, the Sceptic and what it remembers', () => {
  const h = renderMission(M);
  for (const x of ['Safe to merge.', 'You have 1.0.0', 'Try 2: 2.0.0, with a repair', 'libx.new()', 'Same call, different answer', '&lt;7&gt;', 'Bad copy left.', 'Empty input gives', 'broke your tests', 'data-branch="c1"', 'data-report="c1"']) assert.ok(h.includes(x), x);
  assert.ok(!renderMission({ ...M, verdict: 'Breaks tests' }).includes('data-branch'));
  const busy = renderMission({ ...M, state: 'running', verdict: '', result: {} });
  assert.ok(busy.includes('is-busy') && !busy.includes('data-branch') && busy.includes('Started by itself'));
});

test('the Sceptic lists what does not hold first, and says it in words for screen readers', () => {
  const h = renderSceptic(M.result.sceptic);
  assert.ok(h.indexOf('Bad copy left.') < h.indexOf('Really 2.0.0.') && h.includes('Does not hold: '));
  assert.equal(renderSceptic([]), '');
});

test('levels: one choice per project, and every level is explained', () => {
  const h = renderLevel('shop', 'prepare');
  assert.equal(h.match(/type="radio"/g).length, 3);
  assert.equal(h.match(/ checked/g).length, 1);
  assert.ok(/value="prepare" checked/.test(h) && h.includes('private copies'));
  assert.equal(renderLevels([['a', 'watch'], ['b', 'notify']]).match(/ checked/g).length, 2);
  assert.ok(renderMissionList({ all: [], levels: { shop: 'watch' } }).includes('never merges, never pushes'));
});

test('working view and helper texts', () => {
  assert.ok(renderWorking({ ...M, steps: [] }).includes('Making a private copy'));
  assert.equal(startedBy({ trigger_by: 'you' }), 'You asked for it');
  assert.equal(renderTries({ tries: [M.result.tries[0]] }), '');
});

test('Today puts ready fixes first and does not list them twice', () => {
  const card = { id: 'c1', project: 'shop', severity: 'high', kind: 'security', exposure: 'shipped', patch: { package: 'libx', version: '2.0.0' } };
  const h = renderTodayBody({ do_today: [card] }, [{ project: 'shop', deploy: { word: 'Caution', reason: 'x' } }], null, { ready: [M] });
  assert.ok(h.indexOf('One fix is ready.') < h.indexOf('td-wall') && h.includes('Nothing to fix right now.'));
});

test('an old proof does not count, and one witness never hides an urgent finding', () => {
  const c = { id: 'c', patch: { package: 'x', version: '2' }, proof: { ok: true, stale: true, verdict: 'Safe to merge' } };
  assert.ok(renderFixLive(c).includes('Test it again') && !renderFixLive(c).includes('>Create fix branch<'));
  const urgent = { id: 'u', severity: 'high', exposure: 'shipped', facts: { call_check: { outcome: 'not_called' } } };
  const other = { id: 'o', severity: 'plan', exposure: 'shipped' };
  assert.equal(leadCard([urgent, other]).id, 'u');
  assert.ok(checkRows({ patch: {} }, { state: 'done', result: { ok: true, commands: { test: ['x'] }, tests_before: { passed: 0, failed: 0 }, tests_after: { passed: 0, failed: 0 } } })[2].word.startsWith('No test ran'));
  assert.equal(checkRows({ patch: {} }, { state: 'done', result: { ok: true, packages: ['a', 'b'], tests_after: { passed: 1 }, verdict: 'Safe to merge' } })[3].word, 'Yes, all 2');
});

test('may I install this: one word first, then each check in words', () => {
  const h = renderInstallAnswer({ answer: 'no', reason: 'lodahs looks like <lodash>.', checks: [{ what: 'Is it real?', ok: true, say: 'Yes' }, { what: 'Easy to mix up?', ok: false, say: 'lodash' }, { what: 'Known malware?', ok: null, say: 'Could not be checked' }] });
  assert.ok(h.includes('No.') && h.includes('&lt;lodash&gt;') && h.includes('is-bad') && h.includes('is-note'));
});
