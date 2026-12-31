// Zero-dependency motion engine on the Web Animations API, imported as an ES module.
// Easing / stagger / timeline / spring model adapted from anime.js v4, restricted to
// transform + opacity so every animation stays on the compositor. Every helper is a
// no-op under prefers-reduced-motion, checked at call time so an OS setting change
// mid-session takes effect immediately. In-flight work is tracked and cancelled so
// content is never stranded at opacity 0.
//
// Implementation is split by concern: motion-easing.js (curves), motion-core.js
// (tokens, reduced-motion, bookkeeping), motion-stagger.js, motion-animate.js and
// motion-timeline.js. This entry module re-exports that surface and adds the UI
// helpers used by the views (enterStagger, flipList, playEnter, playExit,
// animateBars, countUp). Numeric read-outs are written via textContent.

export {
  EASE_IN, EASE_IN_BACK, EASE_IN_CIRC, EASE_IN_EXPO, EASE_IN_OUT_BACK,
  EASE_IN_OUT_CIRC, EASE_IN_OUT_EXPO, EASE_IN_OUT_QUART, EASE_IN_QUART,
  EASE_OUT, EASE_OUT_BACK, EASE_OUT_CIRC, EASE_OUT_EXPO, EASE_OUT_QUART,
  EASE_SPRING, EASE_SPRING_BOUNCY, EASE_SPRING_SOFT, EASES, ease,
} from './motion-easing.js';
export {
  cancelAll, DURATION_FAST, DURATION_MED, DURATIONS, reduced,
} from './motion-core.js';
export { resolveStagger, stagger } from './motion-stagger.js';
export { animate } from './motion-animate.js';
export { createTimeline, timeline } from './motion-timeline.js';

import {
  canAnimate, cancelFor, counters, DURATION_FAST, DURATION_MED, DURATIONS,
  reduced, track,
} from './motion-core.js';
import { EASE_IN, EASE_OUT } from './motion-easing.js';

// ------------------------------------------------------- existing helpers

/**
 * Staggered fade+rise on the children of a container (max 12). Cancels any prior
 * animation in the subtree so rapid re-renders cannot stack.
 * @param {Element} el Container whose children animate.
 * @param {object} [opts]
 * @param {number} [opts.y=8] Start offset in px.
 * @param {number} [opts.dur=DURATION_MED] Duration per child in ms.
 * @param {number} [opts.stagger=40] Delay step per child in ms.
 * @param {number} [opts.cap=240] Maximum delay in ms.
 * @returns {{cancel: function}} Cancel handle.
 */
export function enterStagger(el, opts) {
  if (!el || reduced() || !canAnimate()) return { cancel() {} };
  const settings = opts || {};
  const y = settings.y === undefined ? 8 : settings.y;
  const dur = settings.dur === undefined ? DURATION_MED : settings.dur;
  const step = settings.stagger === undefined ? 40 : settings.stagger;
  const cap = settings.cap === undefined ? 240 : settings.cap;

  cancelFor(el);
  const kids = Array.prototype.slice.call(el.children).slice(0, 12);
  const anims = kids.map((child, i) => track(child.animate(
    [
      { opacity: 0, transform: `translateY(${y}px)` },
      { opacity: 1, transform: 'translateY(0)' },
    ],
    {
      duration: dur,
      delay: Math.min(i * step, cap),
      easing: EASE_OUT,
      fill: 'backwards',
    },
  )));
  return {
    cancel() {
      anims.forEach((anim) => {
        try {
          anim.cancel();
        } catch (_) {
          /* already done */
        }
      });
    },
  };
}

/**
 * FLIP a list rebuild. `mutate()` performs the synchronous clear+rebuild;
 * nodes present before and after (matched by keyAttr) slide from their old
 * position, and new nodes fade in. Exiting nodes simply disappear.
 * @param {Element} list List container whose children carry the key attribute.
 * @param {string} keyAttr Attribute name used as identity key (e.g. 'data-item-id').
 * @param {function} mutate Synchronous DOM rebuild callback.
 * @returns {void}
 */
export function flipList(list, keyAttr, mutate) {
  if (!list || !keyAttr || reduced() || !canAnimate()) {
    if (mutate) mutate();
    return;
  }
  const before = new Map();
  Array.prototype.forEach.call(list.children, (node) => {
    const key = node.getAttribute(keyAttr);
    if (key) before.set(key, node.getBoundingClientRect());
  });

  mutate();

  let index = 0;
  Array.prototype.forEach.call(list.children, (node) => {
    const key = node.getAttribute(keyAttr);
    const prev = key ? before.get(key) : null;
    const next = node.getBoundingClientRect();
    const dx = prev ? prev.left - next.left : 0;
    let dy = prev ? prev.top - next.top : 6;
    if (!prev && index === 0) dy = 6;
    if (dx === 0 && dy === 0) return;
    track(node.animate(
      [
        { transform: `translate(${dx}px, ${dy}px)`, opacity: prev ? 1 : 0 },
        { transform: 'translate(0, 0)', opacity: 1 },
      ],
      {
        duration: DURATION_MED,
        delay: prev ? 0 : Math.min(index * 30, 240),
        easing: EASE_OUT,
        fill: 'backwards',
      },
    ));
    index += 1;
  });
}

/**
 * Play an enter animation on one element.
 * @param {Element} el Target element.
 * @param {Array<object>} keyframes WAAPI keyframes (opacity/transform).
 * @param {object} [opts]
 * @param {number} [opts.duration=DURATION_MED] Duration in ms.
 * @param {number} [opts.delay=0] Delay in ms.
 * @param {string} [opts.easing=EASE_OUT] Easing preset or CSS easing string.
 * @param {string} [opts.fill='backwards'] WAAPI fill mode.
 * @param {function} [opts.done] Called when the animation finishes or is cancelled.
 * @returns {Animation|null} The tracked WAAPI animation, or null when motion is off.
 */
export function playEnter(el, keyframes, opts) {
  if (!el || reduced() || !canAnimate()) return null;
  const settings = opts || {};
  const anim = el.animate(keyframes, {
    duration: settings.duration === undefined ? DURATION_MED : settings.duration,
    delay: settings.delay === undefined ? 0 : settings.delay,
    easing: settings.easing || EASE_OUT,
    fill: settings.fill === undefined ? 'backwards' : settings.fill,
  });
  return track(anim, settings.done);
}

/**
 * Play an exit animation on one element, then run `done`.
 * Runs `done` immediately when motion is off; otherwise at animation end (with a
 * timer safety net so a cancelled or throttled animation never strands the node).
 * `done` is only ever called once per call.
 * @param {Element} el Target element.
 * @param {Array<object>} keyframes WAAPI keyframes (opacity/transform).
 * @param {function} [done] Completion callback (removes node, closes modal, ...).
 * @param {object} [opts]
 * @param {number} [opts.duration=DURATION_FAST] Duration in ms.
 * @param {number} [opts.delay=0] Delay in ms.
 * @param {string} [opts.easing=EASE_IN] Easing preset or CSS easing string.
 * @returns {Animation|null} The tracked WAAPI animation, or null when motion is off.
 */
export function playExit(el, keyframes, done, opts) {
  const settings = opts || {};
  let settle = () => {
    if (done) done();
    done = null;
  };
  if (!el || reduced() || !canAnimate()) {
    settle();
    return null;
  }
  const duration = settings.duration === undefined ? DURATION_FAST : settings.duration;
  const delay = settings.delay === undefined ? 0 : settings.delay;
  const anim = el.animate(keyframes, {
    duration,
    delay,
    easing: settings.easing || EASE_IN,
    fill: 'forwards',
  });
  track(anim, () => settle());
  // Safety net: a cancelled or background-throttled animation must not
  // strand the element in the DOM.
  setTimeout(() => settle(), duration + delay + 120);
  return anim;
}

/**
 * Scale score bars in from the left. The inline width on `.bar > i` is the
 * layout size, so only transform animates (transform-origin lives in CSS).
 * @param {Element} root Root element containing `.bar > i` children.
 * @returns {void}
 */
export function animateBars(root) {
  if (!root || reduced() || !canAnimate()) return;
  const bars = root.querySelectorAll('.bar > i');
  Array.prototype.forEach.call(bars, (bar, i) => {
    playEnter(bar, [
      { transform: 'scaleX(0)' },
      { transform: 'scaleX(1)' },
    ], {
      duration: DURATIONS.slow,
      delay: 80 + Math.min(i * DURATIONS.stagger, DURATIONS.cap),
      fill: 'backwards',
    });
  });
}

function formatNumber(value) {
  if (!Number.isFinite(value)) return String(value);
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 10) / 10);
}

/**
 * Count a numeric read-out up to `value`. The final text is written
 * synchronously first, so screen readers and reduced-motion users always get
 * the exact value even if the count is cancelled mid-flight.
 * @param {Element} el Element whose textContent is updated.
 * @param {number} value Target numeric value.
 * @param {object} [opts]
 * @param {string} [opts.prefix=''] Text placed before the number.
 * @param {string} [opts.suffix=''] Text placed after the number.
 * @param {number} [opts.duration=560] Count duration in ms.
 * @returns {void}
 */
export function countUp(el, value, opts) {
  if (!el) return;
  const settings = opts || {};
  const target = Number(value);
  const suffix = settings.suffix === undefined ? '' : String(settings.suffix);
  const prefix = settings.prefix === undefined ? '' : String(settings.prefix);
  if (!Number.isFinite(target)) {
    el.textContent = `${prefix}${String(value)}${suffix}`;
    return;
  }
  const finalText = `${prefix}${formatNumber(target)}${suffix}`;
  el.textContent = finalText;
  if (target === 0 || reduced() || !canAnimate()) return;
  const duration = settings.duration === undefined ? DURATIONS.count : settings.duration;
  const counter = { el, frame: 0, finalText };
  counters.add(counter);
  const started = performance.now();
  const step = (now) => {
    if (!counters.has(counter)) return;
    const progress = Math.min(1, (now - started) / duration);
    const eased = 1 - Math.pow(1 - progress, 3);
    el.textContent = `${prefix}${formatNumber(Math.round(target * eased))}${suffix}`;
    if (progress < 1) {
      counter.frame = requestAnimationFrame(step);
    } else {
      el.textContent = finalText;
      counters.delete(counter);
    }
  };
  counter.frame = requestAnimationFrame(step);
}
