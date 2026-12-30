// Zero-dependency motion helpers (Web Animations API), imported as an ES module.
// Every helper is a no-op under prefers-reduced-motion, checked at call time so
// an OS setting change mid-session takes effect immediately. In-flight work is
// tracked and cancelled so content is never stranded at opacity 0.

const DURATION_MED = 200;
const DURATION_FAST = 120;
export const EASE_OUT = 'cubic-bezier(0.16, 1, 0.3, 1)';
export const EASE_IN = 'cubic-bezier(0.4, 0, 1, 1)';
export const EASE_SPRING = 'cubic-bezier(0.34, 1.4, 0.64, 1)';

let media = null;
try {
  media = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-reduced-motion: reduce)')
    : null;
} catch (_) {
  media = null;
}

// In-flight animations and numeric read-outs, tracked so a mid-flight
// reduced-motion change (or an early close) can settle them cleanly.
const inflight = new Set();
const counters = new Set();

export function reduced() {
  return !!(media && media.matches);
}

function canAnimate() {
  return typeof document !== 'undefined' && !!document.body
    && typeof Element !== 'undefined' && typeof Element.prototype.animate === 'function';
}

function track(anim, settle) {
  inflight.add(anim);
  const finish = () => {
    inflight.delete(anim);
    if (settle) settle();
  };
  anim.addEventListener('finish', finish);
  anim.addEventListener('cancel', finish);
  return anim;
}

// Cancel everything and apply its final visual state synchronously.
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

// Staggered fade+rise on the children of a container. Cancels any prior
// animation in the subtree so rapid re-renders cannot stack.
export function enterStagger(el, opts) {
  if (!el || reduced() || !canAnimate()) return { cancel() {} };
  const settings = opts || {};
  const y = settings.y === undefined ? 8 : settings.y;
  const dur = settings.dur === undefined ? DURATION_MED : settings.dur;
  const stagger = settings.stagger === undefined ? 40 : settings.stagger;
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
      delay: Math.min(i * stagger, cap),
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

// FLIP a list rebuild. `mutate()` performs the synchronous clear+rebuild;
// nodes present before and after (matched by keyAttr) slide from their old
// position, and new nodes fade in. Exiting nodes simply disappear.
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

// Runs `done` immediately when motion is off; otherwise at animation end.
// `done` is only ever called once per call.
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
  const anim = el.animate(keyframes, {
    duration: settings.duration === undefined ? DURATION_FAST : settings.duration,
    delay: settings.delay === undefined ? 0 : settings.delay,
    easing: settings.easing || EASE_IN,
    fill: 'forwards',
  });
  track(anim, () => settle());
  // Safety net: a cancelled or background-throttled animation must not
  // strand the element in the DOM.
  setTimeout(() => settle(), (settings.duration === undefined ? DURATION_FAST : settings.duration) + 120);
  return anim;
}

// Scale score bars in from the left. The inline width on `.bar > i` is the
// layout size, so only transform animates (transform-origin lives in CSS).
export function animateBars(root) {
  if (!root || reduced() || !canAnimate()) return;
  const bars = root.querySelectorAll('.bar > i');
  Array.prototype.forEach.call(bars, (bar, i) => {
    playEnter(bar, [
      { transform: 'scaleX(0)' },
      { transform: 'scaleX(1)' },
    ], {
      duration: 320,
      delay: 80 + Math.min(i * 40, 240),
      fill: 'backwards',
    });
  });
}

function formatNumber(value) {
  if (!Number.isFinite(value)) return String(value);
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 10) / 10);
}

// Count a numeric read-out up to `value`. The final text is written
// synchronously first, so screen readers and reduced-motion users always get
// the exact value even if the count is cancelled mid-flight.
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
  const duration = settings.duration === undefined ? 560 : settings.duration;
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
