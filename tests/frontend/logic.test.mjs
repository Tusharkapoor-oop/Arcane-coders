// Unit tests for the pure frontend view-model helpers (run with `node --test`).
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  familyApplicable,
  applicableFamilies,
  clampTolerance,
  configPayload,
  fmtTol,
  linesToList,
  parseJsonField,
  buildSpecFromForm,
  diffSummary,
  jobIsActive,
} from '../../src/amte/frontend/logic.js';

test('edge_case only applies to programming items', () => {
  assert.equal(familyApplicable('edge_case', 'programming'), true);
  assert.equal(familyApplicable('edge_case', 'short_answer'), false);
  assert.equal(familyApplicable('answer_form', 'short_answer'), true);
  assert.equal(familyApplicable('answer_form', 'programming'), true);
});

test('applicableFamilies filters by item question type', () => {
  const config = { families: ['answer_form', 'edge_case', 'question_ambiguity'] };
  assert.deepEqual(applicableFamilies(config, { spec: { question_type: 'short_answer' } }), [
    'answer_form',
    'question_ambiguity',
  ]);
  assert.deepEqual(applicableFamilies(config, { spec: { question_type: 'programming' } }), [
    'answer_form',
    'edge_case',
    'question_ambiguity',
  ]);
  // With no item loaded the type is unknown, so programming-only families are excluded.
  assert.deepEqual(applicableFamilies(config, null), [
    'answer_form',
    'question_ambiguity',
  ]);
});

test('clampTolerance keeps the UI tolerance inside 0..50', () => {
  assert.equal(clampTolerance(2), 2);
  assert.equal(clampTolerance(-5), 0);
  assert.equal(clampTolerance(999), 50);
  assert.equal(clampTolerance('abc'), 0);
  assert.equal(clampTolerance('3.6'), 4);
});

test('configPayload converts percent tolerance to a 0..1 fraction', () => {
  const payload = configPayload({ profile: 'robust', tolerance: 5 }, ['answer_form']);
  assert.deepEqual(payload, {
    families: ['answer_form'],
    grader_profile: 'robust',
    score_tolerance: 0.05,
  });
});

test('fmtTol renders clean percentages', () => {
  assert.equal(fmtTol(0.02), '2%');
  assert.equal(fmtTol(0.125), '12.5%');
  assert.equal(fmtTol(0), '0%');
});

test('linesToList trims blank lines', () => {
  assert.deepEqual(linesToList(' one \n\n two\r\n  \nthree'), ['one', 'two', 'three']);
  assert.deepEqual(linesToList(''), []);
});

test('parseJsonField returns fallback for blank input and throws on bad JSON', () => {
  assert.deepEqual(parseJsonField('Rubric', '   ', []), []);
  assert.deepEqual(parseJsonField('Rubric', '[1,2]', []), [1, 2]);
  assert.throws(() => parseJsonField('Rubric', '{bad', []), /Rubric is not valid JSON/);
});

test('buildSpecFromForm maps form values into an assessment spec', () => {
  const spec = buildSpecFromForm({
    title: '  Sort numbers ',
    questionType: 'programming',
    questionText: 'Write sort_numbers',
    referenceAnswer: 'def sort_numbers(xs): return sorted(xs)',
    competency: 'Implement sorting',
    bloom: '',
    rubric: JSON.stringify([
      { id: 'c1', name: 'Tests', max_marks: 4, evaluation: 'tests', concept_groups: [] },
    ]),
    constraints: 'must be O(n log n)',
    signals: 'sorted output',
    methods: 'merge sort\nquick sort',
    alternatives: '["sorted(xs)"]',
    tests: JSON.stringify([{ name: 't1', input: [3, 1], expected: [1, 3] }]),
    functionName: ' sort_numbers ',
  });
  assert.equal(spec.title, 'Sort numbers');
  assert.equal(spec.question_type, 'programming');
  assert.equal(spec.bloom_level, null);
  assert.deepEqual(spec.constraints, ['must be O(n log n)']);
  assert.deepEqual(spec.acceptable_alternative_methods, ['merge sort', 'quick sort']);
  assert.deepEqual(spec.alternative_answers, ['sorted(xs)']);
  assert.equal(spec.function_name, 'sort_numbers');
  assert.equal(spec.tests.length, 1);

  const short = buildSpecFromForm({ ...formBase(), questionType: 'short_answer' });
  assert.equal(short.function_name, null);
  assert.deepEqual(short.tests, []);
});

function formBase() {
  return {
    title: 'Explain caching',
    questionType: 'short_answer',
    questionText: 'Explain caching',
    referenceAnswer: 'Caching stores data.',
    competency: 'Explain caching',
    bloom: 'Understand',
    rubric: JSON.stringify([
      { id: 'c1', name: 'Core', max_marks: 4, evaluation: 'concepts', concept_groups: [['latency']] },
    ]),
    constraints: '',
    signals: '',
    methods: '',
    alternatives: '[]',
    tests: '[]',
    functionName: '',
  };
}

test('buildSpecFromForm rejects non-array JSON fields with a clear message', () => {
  assert.throws(
    () => buildSpecFromForm({ ...formBase(), rubric: '{"not": "an array"}' }),
    /Rubric must be a JSON array/,
  );
  assert.throws(
    () => buildSpecFromForm({ ...formBase(), tests: '{}' }),
    /Tests must be a JSON array/,
  );
  assert.throws(
    () => buildSpecFromForm({ ...formBase(), alternatives: '"text"' }),
    /Alternative answers must be a JSON array/,
  );
});

test('diffSummary counts structured spec changes', () => {
  assert.deepEqual(diffSummary([{ kind: 'added' }, { kind: 'changed' }, { kind: 'changed' }]), {
    total: 3,
    added: 1,
    removed: 0,
    changed: 2,
  });
  assert.deepEqual(diffSummary(null), { total: 0, added: 0, removed: 0, changed: 0 });
});

test('jobIsActive recognises queued and running jobs only', () => {
  assert.equal(jobIsActive({ status: 'queued' }), true);
  assert.equal(jobIsActive({ status: 'running' }), true);
  assert.equal(jobIsActive({ status: 'succeeded' }), false);
  assert.equal(jobIsActive({ status: 'failed' }), false);
  assert.equal(jobIsActive(null), false);
});
