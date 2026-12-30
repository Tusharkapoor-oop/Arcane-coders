// DOM-free behaviour of the motion module. Under Node there is no window or
// document, so every animation helper must degrade to a safe no-op while still
// writing the exact final value that a reduced-motion user would see.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  cancelAll, countUp, enterStagger, flipList, playEnter, playExit, reduced,
} from '../../src/amte/frontend/js/motion.js';

test('reduced() is false without a matchMedia implementation', () => {
  assert.equal(reduced(), false);
});

test('enterStagger and playEnter degrade to no-ops without a DOM', () => {
  const handle = enterStagger(null, { y: 4 });
  assert.equal(typeof handle.cancel, 'function');
  assert.doesNotThrow(() => handle.cancel());
  assert.equal(playEnter(null, [{ opacity: 0 }, { opacity: 1 }]), null);
});

test('playExit always runs its completion callback exactly once', () => {
  let calls = 0;
  playExit(null, [{ opacity: 1 }, { opacity: 0 }], () => { calls += 1; });
  playExit(undefined, undefined, () => { calls += 1; });
  assert.equal(calls, 2);
});

test('flipList still runs the mutation callback without animation', () => {
  let mutated = 0;
  flipList(null, 'data-item-id', () => { mutated += 1; });
  assert.equal(mutated, 1);
});

test('countUp writes the exact final value when animation is unavailable', () => {
  const el = { textContent: '' };
  countUp(el, 42, { suffix: '%' });
  assert.equal(el.textContent, '42%');
  countUp(el, 0, { prefix: '±', suffix: '%' });
  assert.equal(el.textContent, '±0%');
  countUp(el, 'n/a');
  assert.equal(el.textContent, 'n/a');
});

test('cancelAll is safe to call with nothing in flight', () => {
  assert.doesNotThrow(() => cancelAll());
});
