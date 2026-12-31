// Motion core: duration tokens, reduced-motion tracking, in-flight bookkeeping
// and shared WAAPI keyframe helpers. Imported by the easing, stagger, animate
// and timeline modules; js/motion.js re-exports the public surface so callers
// keep importing from one place. Numeric read-outs are written via textContent
// so screen readers and reduced-motion users always see the final value.

import { ease } from './motion-easing.js';

// ------------------------------------------------------------------- tokens

/** Fast duration token in ms (exits, micro-interactions). */
export const DURATION_FAST = 120;
/** Medium duration token in ms (enters, FLIP moves). */
export const DURATION_MED = 200;

/** Named duration tokens in milliseconds. */
export const DURATIONS = Object.freeze({
  instant: 0,
  fast: DURATION_FAST,
  med: DURATION_MED,
  slow: 320,
  slower: 480,
  count: 560,
  stagger: 40,
  cap: 240,
});

// --------------------------------------------------------- reduced motion

let media = null;
try {
  media = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-reduced-motion: reduce)')
    : null;
} catch (_) {
  media = null;
}

// In-flight animations, numeric read-outs, timeline timers and update tickers,
// tracked so a mid-flight reduced-motion change (or an early close) settles them.
export const inflight = new Set();
export const counters = new Set();
export const timers = new Set();
const updaters = new Set();
let rafId = 0;

/**
 * Whether the user currently prefers reduced motion.
 * @returns {boolean} True when motion should be skipped.
 */
export function reduced() {
  return !!(media && media.matches);
}

/** True when the DOM and WAAPI are available to create animations. */
export function canAnimate() {
  return typeof document !== 'undefined' && !!document.body
    && typeof Element !== 'undefined' && typeof Element.prototype.animate === 'function';
}

/** Track a WAAPI animation so cancelAll() can settle it, with an optional callback. */
export function track(anim, settle) {
  inflight.add(anim);
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    inflight.delete(anim);
    if (settle) settle();
  };
  anim.addEventListener('finish', finish);
  anim.addEventListener('cancel', finish);
  return anim;
}

/**
 * Cancel every animation this module started and apply final visual state synchronously.
 * Also settles numeric counters, clears pending timeline timers and stops the rAF ticker.
 */
export function cancelAll() {
  Array.from(inflight).forEach((anim) => {
    try {
      anim.cancel();
    } catch (_) {
      /* animation already finished */
    }
  });
  inflight.clear();
  Array.from(counters).forEach((counter) => {
    if (counter.frame) cancelAnimationFrame(counter.frame);
    counter.el.textContent = counter.finalText;
    counters.delete(counter);
  });
  Array.from(timers).forEach((entry) => {
    entry.cancelled = true;
    clearTimeout(entry.id);
    timers.delete(entry);
    if (entry.onCancel) {
      try { entry.onCancel(); } catch (_) { /* ignore */ }
    }
  });
  updaters.forEach((entry) => { entry.active = false; });
  updaters.clear();
  if (rafId && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(rafId);
  rafId = 0;
}

/** Cancel only the animations this module started inside `el` (including its subtree). */
export function cancelFor(el) {
  if (!el || typeof el.getAnimations !== 'function') return;
  el.getAnimations({ subtree: true }).forEach((anim) => {
    // Only settle animations this module started; leave CSS keyframe motion
    // such as the busy strip and brand pulse untouched.
    if (!inflight.has(anim)) return;
    try {
      anim.cancel();
    } catch (_) {
      /* animation already finished */
    }
  });
}

// ------------------------------------------------------------ shared helpers

const MOTION_PROPS = ['transform', 'opacity', 'offset', 'easing', 'composite'];

/** Normalize a selector, element, NodeList or array into a plain element array. */
export function toTargets(targets) {
  if (!targets) return [];
  if (typeof targets === 'string') {
    if (typeof document === 'undefined') return [];
    return Array.prototype.slice.call(document.querySelectorAll(targets));
  }
  if (typeof Element !== 'undefined' && targets instanceof Element) return [targets];
  if (typeof targets.length === 'number' || typeof targets[Symbol.iterator] === 'function') {
    return Array.prototype.slice.call(targets).filter(Boolean);
  }
  return [];
}

/** Keep only transform/opacity keyframe data (plus timing hints); accepts WAAPI frames or {from,to}. */
export function sanitizeFrames(keyframes) {
  let input = keyframes;
  if (input && !Array.isArray(input) && typeof input === 'object' && (input.from || input.to)) {
    input = [input.from || {}, input.to || {}];
  }
  if (!Array.isArray(input)) return [];
  const frames = [];
  let visual = false;
  for (let i = 0; i < input.length; i++) {
    const frame = input[i];
    if (!frame || typeof frame !== 'object') continue;
    const clean = {};
    let any = false;
    for (let k = 0; k < MOTION_PROPS.length; k++) {
      const key = MOTION_PROPS[k];
      if (frame[key] !== undefined) {
        clean[key] = frame[key];
        any = true;
        if (key === 'transform' || key === 'opacity') visual = true;
      }
    }
    if (any) frames.push(clean);
  }
  return visual ? frames : [];
}

/** Resolve a per-target numeric param (number | function(target, i, targets)). */
export function evalParam(value, target, index, list, fallback) {
  if (value === undefined || value === null) return fallback;
  const result = typeof value === 'function' ? value(target, index, list) : value;
  const n = Number(result);
  return Number.isFinite(n) ? n : fallback;
}

/** Resolve a per-target easing param (string preset | CSS string | function returning one). */
export function resolveTargetEase(value, target, index, list, fallback) {
  const raw = typeof value === 'function' ? value(target, index, list) : value;
  return typeof raw === 'string' ? ease(raw) : fallback;
}

/** Map anime-style iterations params (iterations | loop: true | loop: n) to WAAPI iterations. */
export function toIterations(settings) {
  if (settings.iterations !== undefined) {
    const n = Number(settings.iterations);
    return Number.isFinite(n) && n >= 0 ? n : 1;
  }
  if (settings.loop === true) return Infinity;
  if (typeof settings.loop === 'number' && settings.loop > 0) return Math.max(1, Math.floor(settings.loop));
  return 1;
}

/** Tracked setTimeout used by timeline `.call()`; cancelAll() clears these too. */
export function later(fn, ms, onCancel) {
  const entry = { id: 0, cancelled: false, onCancel: onCancel || null };
  entry.id = setTimeout(() => {
    timers.delete(entry);
    if (!entry.cancelled) fn();
  }, Math.max(0, ms));
  timers.add(entry);
  return entry;
}

/** Cancel a tracked timer and run its onCancel hook once. */
export function clearTimer(entry) {
  if (!entry || entry.cancelled) return;
  entry.cancelled = true;
  clearTimeout(entry.id);
  timers.delete(entry);
  if (entry.onCancel) {
    try { entry.onCancel(); } catch (_) { /* ignore */ }
  }
}

// ----------------------------------------------------------- rAF update ticker

function tickUpdaters() {
  rafId = 0;
  updaters.forEach((entry) => {
    if (!entry.active) return;
    let progress = 0;
    try {
      const timing = entry.anim.effect.getComputedTiming();
      progress = typeof timing.progress === 'number' ? timing.progress : entry.anim.playState === 'finished' ? 1 : 0;
    } catch (_) {
      progress = 0;
    }
    try { entry.fn(progress, entry.anim); } catch (_) { /* listener errors are isolated */ }
  });
  if (updaters.size && typeof requestAnimationFrame === 'function') rafId = requestAnimationFrame(tickUpdaters);
}

/** Register an onUpdate ticker (called with progress 0..1 each frame). */
export function startUpdater(entry) {
  if (!entry) return;
  updaters.add(entry);
  if (!rafId && typeof requestAnimationFrame === 'function') rafId = requestAnimationFrame(tickUpdaters);
}

/** Unregister an onUpdate ticker. */
export function stopUpdater(entry) {
  if (!entry) return;
  entry.active = false;
  updaters.delete(entry);
}

if (media) {
  const onChange = () => {
    if (reduced()) cancelAll();
  };
  if (typeof media.addEventListener === 'function') media.addEventListener('change', onChange);
  else if (typeof media.addListener === 'function') media.addListener(onChange);
}
