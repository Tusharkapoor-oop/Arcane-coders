// Zero-dependency motion engine on the Web Animations API, imported as an ES module.
// Easing / stagger / timeline / spring model adapted from anime.js v4, restricted to
// transform + opacity so every animation stays on the compositor. Every helper is a
// no-op under prefers-reduced-motion, checked at call time so an OS setting change
// mid-session takes effect immediately. In-flight work is tracked and cancelled so
// content is never stranded at opacity 0.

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

// ------------------------------------------------------------------- easings

/** Primary ease-out curve (expo-out), used for enters and FLIP moves. */
export const EASE_OUT = 'cubic-bezier(0.16, 1, 0.3, 1)';
/** Primary ease-in curve, used for exits. */
export const EASE_IN = 'cubic-bezier(0.4, 0, 1, 1)';
/** Spring-like overshoot cubic-bezier (legacy default spring). */
export const EASE_SPRING = 'cubic-bezier(0.34, 1.4, 0.64, 1)';
/** Quart-out: quick start, long soft landing. */
export const EASE_OUT_QUART = 'cubic-bezier(0.25, 1, 0.5, 1)';
/** Quart-in: slow start, sharp arrival. */
export const EASE_IN_QUART = 'cubic-bezier(0.5, 0, 0.75, 0)';
/** Quart-in-out: symmetric strong acceleration. */
export const EASE_IN_OUT_QUART = 'cubic-bezier(0.76, 0, 0.24, 1)';
/** Expo-out (alias of EASE_OUT). */
export const EASE_OUT_EXPO = EASE_OUT;
/** Expo-in: near-zero start then a rush. */
export const EASE_IN_EXPO = 'cubic-bezier(0.7, 0, 0.84, 0)';
/** Expo-in-out: dramatic symmetric snap. */
export const EASE_IN_OUT_EXPO = 'cubic-bezier(0.87, 0, 0.13, 1)';
/** Circ-out: fast sweep that settles cleanly. */
export const EASE_OUT_CIRC = 'cubic-bezier(0, 0.55, 0.45, 1)';
/** Circ-in: slow sweep that ends abruptly. */
export const EASE_IN_CIRC = 'cubic-bezier(0.55, 0, 1, 0.45)';
/** Circ-in-out: symmetric circular sweep. */
export const EASE_IN_OUT_CIRC = 'cubic-bezier(0.85, 0, 0.15, 1)';
/** Back-in: anticipates backwards before moving forward. */
export const EASE_IN_BACK = 'cubic-bezier(0.36, 0, 0.66, -0.56)';
/** Back-out: overshoots the target then settles (pop-in). */
export const EASE_OUT_BACK = 'cubic-bezier(0.34, 1.56, 0.64, 1)';
/** Back-in-out: anticipation on both ends. */
export const EASE_IN_OUT_BACK = 'cubic-bezier(0.68, -0.6, 0.32, 1.6)';
/** Gentler spring overshoot for small UI moves. */
export const EASE_SPRING_SOFT = 'cubic-bezier(0.34, 1.2, 0.64, 1)';
/** Stronger spring overshoot for badges, counters and confirmations. */
export const EASE_SPRING_BOUNCY = 'cubic-bezier(0.18, 1.6, 0.32, 1)';

/** Named cubic-bezier presets, keyed by anime.js-style ease names. */
export const EASES = Object.freeze({
  linear: 'linear',
  inQuad: 'cubic-bezier(0.11, 0, 0.5, 0)',
  outQuad: 'cubic-bezier(0.5, 1, 0.89, 1)',
  inOutQuad: 'cubic-bezier(0.45, 0, 0.55, 1)',
  inCubic: 'cubic-bezier(0.32, 0, 0.67, 0)',
  outCubic: 'cubic-bezier(0.33, 1, 0.68, 1)',
  inOutCubic: 'cubic-bezier(0.65, 0, 0.35, 1)',
  inQuart: EASE_IN_QUART,
  outQuart: EASE_OUT_QUART,
  inOutQuart: EASE_IN_OUT_QUART,
  inQuint: 'cubic-bezier(0.64, 0, 0.78, 0)',
  outQuint: 'cubic-bezier(0.22, 1, 0.36, 1)',
  inOutQuint: 'cubic-bezier(0.83, 0, 0.17, 1)',
  inExpo: EASE_IN_EXPO,
  outExpo: EASE_OUT_EXPO,
  inOutExpo: EASE_IN_OUT_EXPO,
  inSine: 'cubic-bezier(0.12, 0, 0.39, 0)',
  outSine: 'cubic-bezier(0.61, 1, 0.88, 1)',
  inOutSine: 'cubic-bezier(0.37, 0, 0.63, 1)',
  inCirc: EASE_IN_CIRC,
  outCirc: EASE_OUT_CIRC,
  inOutCirc: EASE_IN_OUT_CIRC,
  inBack: EASE_IN_BACK,
  outBack: EASE_OUT_BACK,
  inOutBack: EASE_IN_OUT_BACK,
  spring: EASE_SPRING,
  springSoft: EASE_SPRING_SOFT,
  springBouncy: EASE_SPRING_BOUNCY,
});

/**
 * Resolve an ease name or raw CSS easing string to a WAAPI easing value.
 * @param {string} [value] Preset key from {@link EASES} or any CSS easing string.
 * @returns {string} A valid WAAPI easing string (falls back to {@link EASE_OUT}).
 */
export function ease(value) {
  if (typeof value !== 'string') return EASE_OUT;
  const key = value.trim();
  if (!key) return EASE_OUT;
  if (Object.prototype.hasOwnProperty.call(EASES, key)) return EASES[key];
  if (key === 'none') return 'linear';
  if (key.startsWith('cubic-bezier(') || key.startsWith('steps(')) return key;
  if (key === 'linear' || key === 'ease' || key === 'ease-in' || key === 'ease-out' || key === 'ease-in-out') return key;
  return EASE_OUT;
}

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
const inflight = new Set();
const counters = new Set();
const timers = new Set();
const updaters = new Set();
let rafId = 0;

/**
 * Whether the user currently prefers reduced motion.
 * @returns {boolean} True when motion should be skipped.
 */
export function reduced() {
  return !!(media && media.matches);
}

function canAnimate() {
  return typeof document !== 'undefined' && !!document.body
    && typeof Element !== 'undefined' && typeof Element.prototype.animate === 'function';
}

function track(anim, settle) {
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

function cancelFor(el) {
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
function toTargets(targets) {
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
function sanitizeFrames(keyframes) {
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
function evalParam(value, target, index, list, fallback) {
  if (value === undefined || value === null) return fallback;
  const result = typeof value === 'function' ? value(target, index, list) : value;
  const n = Number(result);
  return Number.isFinite(n) ? n : fallback;
}

/** Resolve a per-target easing param (string preset | CSS string | function returning one). */
function resolveTargetEase(value, target, index, list, fallback) {
  const raw = typeof value === 'function' ? value(target, index, list) : value;
  return typeof raw === 'string' ? ease(raw) : fallback;
}

/** Map anime-style iterations params (iterations | loop: true | loop: n) to WAAPI iterations. */
function toIterations(settings) {
  if (settings.iterations !== undefined) {
    const n = Number(settings.iterations);
    return Number.isFinite(n) && n >= 0 ? n : 1;
  }
  if (settings.loop === true) return Infinity;
  if (typeof settings.loop === 'number' && settings.loop > 0) return Math.max(1, Math.floor(settings.loop));
  return 1;
}

/** Tracked setTimeout used by timeline `.call()`; cancelAll() clears these too. */
function later(fn, ms, onCancel) {
  const entry = { id: 0, cancelled: false, onCancel: onCancel || null };
  entry.id = setTimeout(() => {
    timers.delete(entry);
    if (!entry.cancelled) fn();
  }, Math.max(0, ms));
  timers.add(entry);
  return entry;
}

function clearTimer(entry) {
  if (!entry || entry.cancelled) return;
  entry.cancelled = true;
  clearTimeout(entry.id);
  timers.delete(entry);
  if (entry.onCancel) {
    try { entry.onCancel(); } catch (_) { /* ignore */ }
  }
}

// --------------------------------------------------------------- stagger

const EASE_FNS = {
  linear: (t) => t,
  inQuad: (t) => t * t,
  outQuad: (t) => 1 - (1 - t) * (1 - t),
  inOutQuad: (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2),
  inCubic: (t) => t * t * t,
  outCubic: (t) => 1 - Math.pow(1 - t, 3),
  inOutCubic: (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
  inQuart: (t) => t * t * t * t,
  outQuart: (t) => 1 - Math.pow(1 - t, 4),
  inOutQuart: (t) => (t < 0.5 ? 8 * t * t * t * t : 1 - Math.pow(-2 * t + 2, 4) / 2),
  inExpo: (t) => (t === 0 ? 0 : Math.pow(2, 10 * t - 10)),
  outExpo: (t) => (t === 1 ? 1 : 1 - Math.pow(2, -10 * t)),
  inOutExpo: (t) => (t <= 0 ? 0 : t >= 1 ? 1 : t < 0.5 ? Math.pow(2, 20 * t - 10) / 2 : (2 - Math.pow(2, -20 * t + 10)) / 2),
  inSine: (t) => 1 - Math.cos((t * Math.PI) / 2),
  outSine: (t) => Math.sin((t * Math.PI) / 2),
  inOutSine: (t) => -(Math.cos(Math.PI * t) - 1) / 2,
  inCirc: (t) => 1 - Math.sqrt(Math.max(0, 1 - t * t)),
  outCirc: (t) => Math.sqrt(Math.max(0, 1 - Math.pow(t - 1, 2))),
  inOutCirc: (t) => (t < 0.5 ? (1 - Math.sqrt(1 - Math.pow(2 * t, 2))) / 2 : (Math.sqrt(1 - Math.pow(-2 * t + 2, 2)) + 1) / 2),
};

function resolveEaseFn(value) {
  if (typeof value === 'function') return value;
  if (typeof value === 'string' && Object.prototype.hasOwnProperty.call(EASE_FNS, value)) return EASE_FNS[value];
  return null;
}

/**
 * anime.js-style stagger: distribute `value` across targets by index or grid distance.
 * @param {number|number[]} value Spacing in ms, or `[fromMs, toMs]` total spread.
 * @param {object} [params]
 * @param {'first'|'center'|'last'|'random'|number|number[]} [params.from] Origin (number = index; `[x,y]` = 0..1 grid fraction).
 * @param {number[]|true} [params.grid] `[columns, rows]` grid, or `true` to measure element centers.
 * @param {'x'|'y'} [params.axis] Axis distance for grids.
 * @param {boolean} [params.reversed] Reverse the delay order.
 * @param {number} [params.start=0] Offset added to every delay.
 * @param {number|number[]} [params.jitter] Random ±ms (or `[from, to]` by progress).
 * @param {number} [params.total] Override the target count.
 * @param {string|function} [params.ease] Ease name from {@link EASE_FNS} or function applied to normalized distance.
 * @param {function(number):number} [params.modifier] Transform the final delay.
 * @returns {function(Element, number, Element[]): number} Per-target delay function; also has `.resolve(targets)` and `.stagger = true`.
 */
export function stagger(value, params) {
  const settings = params || {};
  const isRange = Array.isArray(value);
  const val1 = Number(isRange ? value[0] : value) || 0;
  const val2 = Number(isRange ? value[1] : 0) || 0;
  const fromParam = settings.from;
  const grid = settings.grid;
  const axis = settings.axis;
  const reversed = !!settings.reversed;
  const start = Number(settings.start) || 0;
  const customTotal = settings.total;
  const jitter = settings.jitter;
  const hasJitter = jitter !== undefined && jitter !== null && jitter !== false;
  const jitterArr = Array.isArray(jitter);
  const jitterA = jitterArr ? Number(jitter[0]) || 0 : Number(jitter) || 0;
  const jitterB = jitterArr ? Number(jitter[1]) || 0 : Number(jitter) || 0;
  const modifier = typeof settings.modifier === 'function' ? settings.modifier : null;
  const easeFn = resolveEaseFn(settings.ease);
  const fromCenter = fromParam === 'center';
  const fromLast = fromParam === 'last';
  const fromRandom = fromParam === 'random';
  const fromArr = Array.isArray(fromParam);
  let cache = null;

  function build(list) {
    const total = customTotal !== undefined ? customTotal : list.length;
    let origin = 0;
    if (typeof fromParam === 'number') origin = fromParam;
    else if (fromCenter) origin = (total - 1) / 2;
    else if (fromLast) origin = total - 1;
    const values = [];
    const margin = (i) => (i < 0 || i >= total ? 0 : i);

    if (grid === true) {
      const cx = [];
      const cy = [];
      let ok = total > 0;
      for (let i = 0; i < total && ok; i++) {
        const el = list[i];
        if (el && typeof el.getBoundingClientRect === 'function') {
          const r = el.getBoundingClientRect();
          cx.push(r.left + r.width / 2);
          cy.push(r.top + r.height / 2);
        } else {
          ok = false;
        }
      }
      if (ok) {
        let minX = Infinity; let maxX = -Infinity; let minY = Infinity; let maxY = -Infinity;
        for (let i = 0; i < total; i++) {
          if (cx[i] < minX) minX = cx[i];
          if (cx[i] > maxX) maxX = cx[i];
          if (cy[i] < minY) minY = cy[i];
          if (cy[i] > maxY) maxY = cy[i];
        }
        let fx = cx[0];
        let fy = cy[0];
        if (fromArr) {
          fx = minX + (Number(fromParam[0]) || 0) * (maxX - minX);
          fy = minY + (Number(fromParam[1] !== undefined ? fromParam[1] : fromParam[0]) || 0) * (maxY - minY);
        } else if (fromCenter) {
          fx = (minX + maxX) / 2;
          fy = (minY + maxY) / 2;
        } else if (fromLast) {
          fx = cx[total - 1];
          fy = cy[total - 1];
        } else if (typeof fromParam === 'number' && fromParam >= 0 && fromParam < total) {
          fx = cx[fromParam];
          fy = cy[fromParam];
        }
        let minDist = Infinity;
        for (let i = 0; i < total; i++) {
          const dx = fx - cx[i];
          const dy = fy - cy[i];
          const d = axis === 'x' ? Math.abs(dx) : axis === 'y' ? Math.abs(dy) : Math.sqrt(dx * dx + dy * dy);
          values.push(d);
          if (d > 0 && d < minDist) minDist = d;
        }
        if (minDist > 0 && minDist < Infinity) {
          for (let i = 0; i < total; i++) values[i] /= minDist;
        }
      } else {
        for (let i = 0; i < total; i++) values.push(Math.abs(origin - i));
      }
    } else if (Array.isArray(grid) && grid.length >= 2) {
      const cols = Math.max(1, Math.floor(Number(grid[0]) || 1));
      const rows = Math.max(1, Math.floor(Number(grid[1]) || 1));
      let fx;
      let fy;
      if (fromArr) {
        fx = (Number(fromParam[0]) || 0) * (cols - 1);
        fy = (Number(fromParam[1] !== undefined ? fromParam[1] : fromParam[0]) || 0) * (rows - 1);
      } else if (fromCenter) {
        fx = (cols - 1) / 2;
        fy = (rows - 1) / 2;
      } else {
        fx = origin % cols;
        fy = Math.floor(origin / cols) % rows;
      }
      for (let i = 0; i < total; i++) {
        const x = i % cols;
        const y = Math.floor(i / cols) % rows;
        const dx = fx - x;
        const dy = fy - y;
        if (axis === 'x') values.push(Math.abs(dx));
        else if (axis === 'y') values.push(Math.abs(dy));
        else values.push(Math.sqrt(dx * dx + dy * dy));
      }
    } else {
      for (let i = 0; i < total; i++) {
        values.push(Math.abs(origin - margin(i)));
      }
    }

    let max = 0;
    for (let i = 0; i < values.length; i++) if (values[i] > max) max = values[i];
    if (easeFn && max > 0) {
      for (let i = 0; i < values.length; i++) values[i] = easeFn(values[i] / max) * max;
    }
    if (reversed && max > 0) {
      for (let i = 0; i < values.length; i++) values[i] = max - values[i];
    }
    if (fromRandom) {
      for (let i = values.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        const tmp = values[i];
        values[i] = values[j];
        values[j] = tmp;
      }
    }
    return { values, max };
  }

  function fn(target, index, targets) {
    const list = targets || [];
    if (!cache || cache.list !== list) {
      cache = Object.assign({ list }, build(list));
    }
    const count = cache.values.length;
    const i = index >= 0 && index < count ? index : 0;
    const spacing = isRange && cache.max > 0 ? (val2 - val1) / cache.max : val1;
    let out = start + (isRange ? val1 : 0) + spacing * (count ? cache.values[i] : 0);
    if (hasJitter) {
      const progress = cache.max > 0 ? cache.values[i] / cache.max : 0;
      const magnitude = jitterA + (jitterB - jitterA) * progress;
      out += (Math.random() * 2 - 1) * magnitude;
    }
    out = Math.round(out * 1e6) / 1e6;
    if (modifier) out = Number(modifier(out)) || 0;
    return out;
  }
  fn.stagger = true;
  fn.resolve = (targets) => {
    const list = toTargets(targets);
    cache = null;
    return list.map((el, i) => fn(el, i, list));
  };
  return fn;
}

/**
 * Resolve a number, per-target function or {@link stagger} function into one delay per target.
 * @param {number|function} value Delay spec.
 * @param {Element|Element[]|NodeList|string} targets Targets to resolve against.
 * @returns {number[]} Delay in ms for each target, in target order.
 */
export function resolveStagger(value, targets) {
  const list = toTargets(targets);
  if (typeof value === 'function') {
    if (typeof value.resolve === 'function') return value.resolve(list);
    return list.map((el, i) => {
      const n = Number(value(el, i, list));
      return Number.isFinite(n) ? n : 0;
    });
  }
  const fixed = Number.isFinite(Number(value)) ? Number(value) : 0;
  return list.map(() => fixed);
}

// ------------------------------------------------------------- animate()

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

function startUpdater(entry) {
  updaters.add(entry);
  if (!rafId && typeof requestAnimationFrame === 'function') rafId = requestAnimationFrame(tickUpdaters);
}

function stopUpdater(entry) {
  if (!entry) return;
  entry.active = false;
  updaters.delete(entry);
}

/** Build the control handle shared by animate() and playEnter(). */
function makeHandle(anims, targets, opts) {
  const settings = opts || {};
  let onComplete = typeof settings.onComplete === 'function' ? settings.onComplete : null;
  const onBegin = typeof settings.onBegin === 'function' ? settings.onBegin : null;
  let updateEntry = null;
  if (typeof settings.onUpdate === 'function' && anims.length) {
    updateEntry = { fn: settings.onUpdate, anim: anims[0], active: true };
  }
  let settled = false;
  let cancelled = false;
  let remaining = anims.length;
  let resolveFinished = null;
  const finished = new Promise((resolve) => { resolveFinished = resolve; });

  function settle(ok) {
    if (settled) return;
    settled = true;
    for (let i = 0; i < anims.length; i++) inflight.delete(anims[i]);
    stopUpdater(updateEntry);
    const cb = onComplete;
    onComplete = null;
    if (ok && cb) {
      try { cb(handle); } catch (_) { /* listener errors are isolated */ }
    }
    resolveFinished({ cancelled: !ok, finished: ok });
  }

  const handle = {
    id: settings.id,
    targets,
    animations: anims,
    /** Promise resolving to `{cancelled, finished}` when every animation settles. */
    get finished() { return finished; },
    /** Current WAAPI play state of the first animation. */
    get playState() { return anims.length ? anims[0].playState : settled ? 'finished' : 'idle'; },
    /** Resume playback. */
    play() {
      for (let i = 0; i < anims.length; i++) { try { anims[i].play(); } catch (_) { /* idle */ } }
      if (updateEntry) startUpdater(updateEntry);
      return handle;
    },
    /** Pause playback, keeping the current progress. */
    pause() {
      for (let i = 0; i < anims.length; i++) { try { anims[i].pause(); } catch (_) { /* idle */ } }
      return handle;
    },
    /** Jump to the final state of every animation. */
    finish() {
      for (let i = 0; i < anims.length; i++) { try { anims[i].finish(); } catch (_) { /* infinite */ } }
      return handle;
    },
    /** Cancel playback; resolves `finished` with `{cancelled: true}`. */
    cancel() {
      for (let i = 0; i < anims.length; i++) { try { anims[i].cancel(); } catch (_) { /* idle */ } }
      return handle;
    },
    /** Seek every animation to `ms` (local time, including delays). */
    seek(ms) {
      for (let i = 0; i < anims.length; i++) { try { anims[i].currentTime = ms; } catch (_) { /* idle */ } }
      return handle;
    },
    then(onFulfilled, onRejected) { return finished.then(onFulfilled, onRejected); },
  };

  if (!anims.length) {
    if (onBegin) { try { onBegin(handle); } catch (_) { /* isolated */ } }
    settle(true);
    return handle;
  }

  for (let i = 0; i < anims.length; i++) {
    const anim = anims[i];
    inflight.add(anim);
    anim.addEventListener('finish', () => {
      if (settled) return;
      remaining -= 1;
      if (remaining <= 0) settle(!cancelled);
    });
    anim.addEventListener('cancel', () => {
      if (settled) return;
      cancelled = true;
      remaining -= 1;
      if (remaining <= 0) settle(false);
    });
  }
  if (onBegin) { try { onBegin(handle); } catch (_) { /* isolated */ } }
  if (updateEntry) startUpdater(updateEntry);
  return handle;
}

/**
 * Low-level anime.js-style animate on WAAPI; transform/opacity keyframes only.
 * Under reduced motion (or with no targets) no animation is created: `onBegin` and
 * `onComplete` fire synchronously and `finished` resolves immediately.
 * @param {Element|Element[]|NodeList|string} targets Target element(s) or selector.
 * @param {Array<object>|{from: object, to: object}} keyframes WAAPI keyframes (only transform/opacity/offset/easing/composite kept).
 * @param {object} [params]
 * @param {number|function} [params.duration=DURATION_MED] Ms or per-target resolver.
 * @param {number|function} [params.delay=0] Ms, per-target resolver, or {@link stagger} result.
 * @param {number} [params.endDelay=0] Extra ms held after the last iteration.
 * @param {string} [params.ease] Ease preset key or CSS easing string (alias: `easing`).
 * @param {'normal'|'reverse'|'alternate'|'alternate-reverse'} [params.direction] Playback direction.
 * @param {boolean} [params.alternate] Shortcut for `direction: 'alternate'`.
 * @param {boolean} [params.reversed] Shortcut for `direction: 'reverse'`.
 * @param {number|boolean} [params.iterations|params.loop] Iterations; `loop: true` = infinite, `loop: n` = n iterations.
 * @param {'none'|'forwards'|'backwards'|'both'} [params.fill='backwards'] WAAPI fill mode.
 * @param {'replace'|'add'|'accumulate'} [params.composite='replace'] Effect composite operation.
 * @param {number} [params.playbackRate=1] Playback speed multiplier.
 * @param {boolean} [params.autoplay=true] Start paused when false.
 * @param {function} [params.onBegin] Called with the handle when the animation is created.
 * @param {function(number, Animation)} [params.onUpdate] Called each frame with progress 0..1 while running.
 * @param {function} [params.onComplete] Called when every animation finishes naturally (not on cancel).
 * @param {string} [params.id] Optional id echoed on the handle.
 * @returns {object} Handle: `{animations, targets, finished, playState, play(), pause(), finish(), cancel(), seek(ms), then(), id}`.
 */
export function animate(targets, keyframes, params) {
  const settings = params || {};
  const list = toTargets(targets);
  const frames = sanitizeFrames(keyframes);
  if (!list.length || !frames.length || reduced() || !canAnimate()) {
    return makeHandle([], list, { id: settings.id, onBegin: settings.onBegin, onComplete: settings.onComplete });
  }
  const durationParam = settings.duration === undefined ? DURATION_MED : settings.duration;
  const delays = resolveStagger(settings.delay === undefined ? 0 : settings.delay, list);
  const endDelay = Number(settings.endDelay) || 0;
  const easeParam = settings.ease !== undefined ? settings.ease : settings.easing !== undefined ? settings.easing : EASE_OUT;
  const direction = settings.direction || (settings.alternate ? 'alternate' : settings.reversed ? 'reverse' : 'normal');
  const iterations = toIterations(settings);
  const fill = settings.fill || 'backwards';
  const composite = settings.composite || 'replace';
  const rate = Number(settings.playbackRate);
  const anims = [];
  for (let i = 0; i < list.length; i++) {
    const el = list[i];
    const dur = Math.max(0, evalParam(durationParam, el, i, list, DURATION_MED));
    const delay = Math.max(0, delays[i] || 0);
    let anim;
    try {
      anim = el.animate(frames, {
        duration: dur,
        delay,
        endDelay,
        easing: resolveTargetEase(easeParam, el, i, list, EASE_OUT),
        direction,
        iterations,
        fill,
        composite,
      });
    } catch (_) {
      continue;
    }
    if (Number.isFinite(rate) && rate > 0 && rate !== 1) anim.playbackRate = rate;
    if (settings.autoplay === false) anim.pause();
    anims.push(anim);
  }
  return makeHandle(anims, list, {
    id: settings.id,
    onBegin: settings.onBegin,
    onComplete: settings.onComplete,
    onUpdate: settings.onUpdate,
  });
}

// ------------------------------------------------------------- timeline()

/**
 * Create an anime.js-style sequence builder. Children are paused WAAPI animations
 * scheduled at timeline offsets; nothing runs until `.play()` is called.
 * Under reduced motion `.play()` skips visuals, runs `.call()` callbacks in insertion
 * order synchronously and fires `onComplete`.
 * @param {object} [options]
 * @param {string} [options.id] Optional timeline id.
 * @param {object} [options.defaults] Params merged into every `.add()` (e.g. `{ease: 'outQuart', duration: 240}`).
 * @param {function} [options.onComplete] Called with the timeline when all children finish naturally.
 * @returns {object} Timeline: `{id, add, call, label, play, pause, cancel, finish, seek, duration, progress, playState, finished, then}`.
 */
export function timeline(options) {
  const settings = options || {};
  const defaults = settings.defaults || {};
  const labels = Object.create(null);
  const anims = [];
  const calls = [];
  const ownTimers = new Set();
  let cursor = 0;
  let lastStart = 0;
  let total = 0;
  let pending = 0;
  let cancelled = false;
  let settled = false;
  let started = false;
  let onComplete = typeof settings.onComplete === 'function' ? settings.onComplete : null;
  let resolveFinished = null;
  const finished = new Promise((resolve) => { resolveFinished = resolve; });

  function settle(ok) {
    if (settled) return;
    settled = true;
    const cb = onComplete;
    onComplete = null;
    if (ok && cb) {
      try { cb(tl); } catch (_) { /* isolated */ }
    }
    resolveFinished({ cancelled: !ok, finished: ok });
  }

  function checkDone() {
    if (settled || pending > 0) return;
    if (!started && !cancelled) return;
    settle(!cancelled);
  }

  function onAnimFinish(event) {
    if (settled) return;
    const anim = event.currentTarget || event.target;
    if (anim) inflight.delete(anim);
    pending -= 1;
    checkDone();
  }

  function onAnimCancel(event) {
    if (settled) return;
    cancelled = true;
    onAnimFinish(event);
  }

  // Position grammar: ms number | '<' prev start | '>' prev end | '+=n' | '-=n' | '*=n'
  // | 'label' | 'label+=n' | omitted = end of timeline so far.
  function parsePosition(position) {
    if (position === undefined || position === null) return cursor;
    if (typeof position === 'number') return Number.isFinite(position) ? position : cursor;
    if (typeof position !== 'string') return cursor;
    const text = position.trim();
    if (text === '<' || text === '<<') return lastStart;
    if (text === '>' || text === '>>') return cursor;
    const rel = /^([A-Za-z_][\w-]*)?\s*([+\-*])=\s*(-?[\d.]+)$/.exec(text);
    if (rel) {
      const base = rel[1] ? labels[rel[1]] || 0 : cursor;
      const n = parseFloat(rel[3]) || 0;
      if (rel[2] === '+') return base + n;
      if (rel[2] === '-') return base - n;
      return base * n;
    }
    if (Object.prototype.hasOwnProperty.call(labels, text)) return labels[text];
    const n = Number(text);
    return Number.isFinite(n) ? n : cursor;
  }

  function scheduleCalls() {
    for (let i = 0; i < calls.length; i++) {
      const c = calls[i];
      if (c.scheduled) continue;
      c.scheduled = true;
      pending += 1;
      const entry = later(() => {
        ownTimers.delete(entry);
        pending -= 1;
        if (!cancelled && !settled) {
          try { c.fn(tl); } catch (_) { /* isolated */ }
        }
        checkDone();
      }, Math.max(0, c.at), () => {
        ownTimers.delete(entry);
        cancelled = true;
        pending -= 1;
        checkDone();
      });
      ownTimers.add(entry);
    }
  }

  function runReduced() {
    for (let i = 0; i < calls.length; i++) {
      try { calls[i].fn(tl); } catch (_) { /* isolated */ }
    }
    pending = 0;
    settle(true);
  }

  function add(targets, keyframes, params, position) {
    const config = Object.assign({}, defaults, params || {});
    const list = toTargets(targets);
    const frames = sanitizeFrames(keyframes);
    const durParam = config.duration === undefined ? DURATION_MED : config.duration;
    const delays = resolveStagger(config.delay === undefined ? 0 : config.delay, list);
    const endDelay = Number(config.endDelay) || 0;
    const easeParam = config.ease !== undefined ? config.ease : config.easing !== undefined ? config.easing : EASE_OUT;
    const direction = config.direction || (config.alternate ? 'alternate' : config.reversed ? 'reverse' : 'normal');
    const iterations = toIterations(config);
    const fill = config.fill || 'backwards';
    const composite = config.composite || 'replace';
    const posFn = typeof position === 'function' ? position : null;
    const basePos = posFn ? 0 : parsePosition(position);
    const canCreate = !reduced() && canAnimate() && frames.length > 0;
    let childStart = lastStart;
    let childEnd = basePos;

    for (let i = 0; i < list.length; i++) {
      const el = list[i];
      const offset = Math.max(0, basePos + (posFn ? Number(posFn(el, i, list)) || 0 : 0));
      const delay = Math.max(0, delays[i] || 0);
      const dur = Math.max(0, evalParam(durParam, el, i, list, DURATION_MED));
      const at = offset + delay;
      const end = at + dur * iterations + endDelay;
      if (i === 0) childStart = at;
      if (end > childEnd) childEnd = end;
      if (!canCreate) continue;
      try {
        const anim = el.animate(frames, {
          duration: dur,
          delay: at,
          endDelay,
          easing: resolveTargetEase(easeParam, el, i, list, EASE_OUT),
          direction,
          iterations,
          fill,
          composite,
        });
        anim.pause();
        anim.addEventListener('finish', onAnimFinish);
        anim.addEventListener('cancel', onAnimCancel);
        anims.push(anim);
        inflight.add(anim);
        pending += 1;
      } catch (_) {
        /* skip invalid target */
      }
    }

    lastStart = childStart;
    if (childEnd > cursor) cursor = childEnd;
    if (childEnd > total) total = childEnd;
    return tl;
  }

  function call(fn, position) {
    if (typeof fn !== 'function') return tl;
    const at = Math.max(0, parsePosition(position));
    calls.push({ at, fn, scheduled: false });
    if (at > total) total = at;
    if (at > cursor) cursor = at;
    return tl;
  }

  function label(name, position) {
    if (typeof name !== 'string' || !name) return tl;
    labels[name] = parsePosition(position);
    return tl;
  }

  function play() {
    if (settled) return tl;
    if (!started) {
      started = true;
      if (reduced() || (anims.length === 0 && !canAnimate())) {
        runReduced();
        return tl;
      }
      for (let i = 0; i < anims.length; i++) { try { anims[i].play(); } catch (_) { /* idle */ } }
      scheduleCalls();
      if (pending === 0) settle(true);
      return tl;
    }
    if (reduced()) {
      cancel();
      return tl;
    }
    for (let i = 0; i < anims.length; i++) {
      try {
        if (anims[i].playState === 'paused') anims[i].play();
      } catch (_) { /* idle */ }
    }
    return tl;
  }

  function pause() {
    for (let i = 0; i < anims.length; i++) { try { anims[i].pause(); } catch (_) { /* idle */ } }
    return tl;
  }

  function finish() {
    for (let i = 0; i < anims.length; i++) { try { anims[i].finish(); } catch (_) { /* infinite */ } }
    if (started && pending === 0) checkDone();
    return tl;
  }

  function cancel() {
    cancelled = true;
    Array.from(ownTimers).forEach(clearTimer);
    for (let i = 0; i < anims.length; i++) { try { anims[i].cancel(); } catch (_) { /* idle */ } }
    checkDone();
    return tl;
  }

  function seek(ms) {
    const t = Math.max(0, Number(ms) || 0);
    for (let i = 0; i < anims.length; i++) {
      const anim = anims[i];
      try {
        anim.pause();
        let end = t;
        if (anim.effect) {
          const measured = Number(anim.effect.getComputedTiming().endTime);
          if (Number.isFinite(measured)) end = Math.min(t, measured);
        }
        anim.currentTime = end;
      } catch (_) { /* idle */ }
    }
    return tl;
  }

  const tl = {
    id: settings.id,
    add,
    call,
    label,
    play,
    pause,
    finish,
    cancel,
    seek,
    /** Total timeline duration in ms (max child end, including call positions). */
    get duration() { return total; },
    /** Overall progress 0..1 based on the furthest-running child. */
    get progress() {
      if (total <= 0) return settled && !cancelled ? 1 : 0;
      let t = 0;
      for (let i = 0; i < anims.length; i++) {
        const cur = Number(anims[i].currentTime);
        if (Number.isFinite(cur) && cur > t) t = cur;
      }
      return Math.max(0, Math.min(1, t / total));
    },
    /** Aggregate play state: 'idle' | 'running' | 'paused' | 'finished'. */
    get playState() {
      if (settled) return cancelled ? 'idle' : 'finished';
      if (!started) return 'idle';
      let state = 'finished';
      for (let i = 0; i < anims.length; i++) {
        const s = anims[i].playState;
        if (s === 'running') return 'running';
        if (s === 'paused') state = 'paused';
      }
      return state;
    },
    /** Promise resolving to `{cancelled, finished}` when the timeline settles. */
    get finished() { return finished; },
    then(onFulfilled, onRejected) { return finished.then(onFulfilled, onRejected); },
  };
  return tl;
}

/** Alias of {@link timeline} (anime.js naming). */
export const createTimeline = timeline;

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

if (media) {
  const onChange = () => {
    if (reduced()) cancelAll();
  };
  if (typeof media.addEventListener === 'function') media.addEventListener('change', onChange);
  else if (typeof media.addListener === 'function') media.addListener(onChange);
}
