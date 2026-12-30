// Status visuals — zero-dependency, state-machine-shaped inline SVG marks.
// Adapted from the dotLottie model (skills/dotlottie-web): a fixed set of named
// visual states, each a tiny vector "frame" re-coloured through CSS classes (the
// slots idea), looped motion only for transient states, a one-shot settle for
// verdicts, freeze-on-offscreen and explicit teardown. The real player
// (@lottiefiles/dotlottie-web / <dotlottie-wc>) is a Rust+WASM runtime loading
// .lottie assets from a CDN onto <canvas>; AMTE is offline and zero-dependency,
// so the idea is rebuilt with hand-built 24x24 SVG + WAAPI (transform/opacity
// only). No imports, no network, no assets, no inline styles (CSP-safe).
//
// Exports: createStatusMark(kind) -> aria-hidden <span>; initStatusVisuals(root)
// -> count of marks mounted; STATUS_KINDS (frozen list of the six kinds).
//
// Classes emitted (for styles.css / S1 theming; CSS overrides the palette attrs):
//   .status-mark .status-mark--{idle|busy|empty|pass|defect|inconclusive}
//   .status-mark__svg
//   .status-mark__ring   stroked circle/rect
//   .status-mark__mark   stroked path/line (check, cross, question hook, dash)
//   .status-mark__dot    filled dot (+ .status-mark__dot--idle | --1 | --2 | --3 | --q)
//   .status-mark__dot-wrap  <g> wrapper that carries the busy translateY motion

const SVG_NS = 'http://www.w3.org/2000/svg';
const REDUCE_QUERY = '(prefers-reduced-motion: reduce)';
const EASE_SETTLE = 'cubic-bezier(0.16, 1, 0.3, 1)';
const EASE_PULSE = 'cubic-bezier(0.45, 0, 0.55, 1)';

const KINDS = ['idle', 'busy', 'empty', 'pass', 'defect', 'inconclusive'];
export const STATUS_KINDS = Object.freeze(KINDS.slice());

// Tolerant spellings a caller might pass instead of the canonical kind.
const ALIASES = {
  ok: 'pass',
  passed: 'pass',
  success: 'pass',
  fail: 'defect',
  failed: 'defect',
  error: 'defect',
  unknown: 'inconclusive',
  uncertain: 'inconclusive',
  loading: 'busy',
  running: 'busy',
  pending: 'busy',
  working: 'busy',
  ready: 'idle',
  standby: 'idle',
  none: 'empty',
  blank: 'empty',
};

// Terminal palette fallbacks (board baseline). CSS classes override these.
const PALETTE = Object.freeze({
  muted: '#7d8590',
  info: '#a5d6ff',
  accent: '#d97706',
  success: '#3fb950',
  error: '#f85149',
  warning: '#d29922',
});

function normalizeKind(kind) {
  const raw = typeof kind === 'string' ? kind.trim().toLowerCase() : '';
  if (KINDS.indexOf(raw) !== -1) return raw;
  const alias = ALIASES[raw];
  return alias || 'idle';
}

// ------------------------------------------------------------------ shapes
function shape(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const key in attrs) {
    if (Object.prototype.hasOwnProperty.call(attrs, key)) node.setAttribute(key, String(attrs[key]));
  }
  return node;
}

const STROKED = { fill: 'none', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' };

function ring(attrs) {
  return shape('circle', Object.assign({ class: 'status-mark__ring', cx: 12, cy: 12, r: 8.5, 'stroke-width': 1.7 }, STROKED, attrs));
}

function stroke(attrs) {
  return shape('path', Object.assign({ class: 'status-mark__mark', 'stroke-width': 2.2 }, STROKED, attrs));
}

// Each builder returns { nodes: SVGElement[], motion: descriptor | null }.
// The static SVG is always complete and legible; motion is layered on top.

// idle — standby ring with a quietly breathing info dot.
function buildIdle() {
  const ringEl = ring({ stroke: PALETTE.muted, 'stroke-width': 1.6 });
  const dot = shape('circle', {
    class: 'status-mark__dot status-mark__dot--idle',
    cx: 12,
    cy: 12,
    r: 2.4,
    fill: PALETTE.info,
    stroke: 'none',
  });
  return { nodes: [ringEl, dot], motion: { type: 'pulse', nodes: [dot] } };
}

// busy — three-dot terminal ellipsis; dots rise and fade in sequence (loop).
function buildBusy() {
  const nodes = [];
  const wraps = [];
  [5.6, 12, 18.4].forEach((cx, i) => {
    const wrap = shape('g', { class: `status-mark__dot-wrap status-mark__dot-wrap--${i + 1}` });
    wrap.appendChild(shape('circle', {
      class: `status-mark__dot status-mark__dot--${i + 1}`,
      cx,
      cy: 12,
      r: 2.3,
      fill: PALETTE.accent,
      stroke: 'none',
    }));
    wraps.push(wrap);
    nodes.push(wrap);
  });
  return { nodes, motion: { type: 'dots', wraps } };
}

// empty — dashed tray with a single dash: "nothing logged here".
function buildEmpty() {
  const box = shape('rect', {
    class: 'status-mark__ring',
    x: 4.2,
    y: 4.5,
    width: 15.6,
    height: 15,
    rx: 3.2,
    fill: 'none',
    stroke: PALETTE.muted,
    'stroke-width': 1.5,
    'stroke-dasharray': '2.6 2.6',
    'stroke-linecap': 'round',
  });
  const dash = shape('line', {
    class: 'status-mark__mark',
    x1: 9.2,
    y1: 12,
    x2: 14.8,
    y2: 12,
    fill: 'none',
    stroke: PALETTE.muted,
    'stroke-width': 1.8,
    'stroke-linecap': 'round',
  });
  return { nodes: [box, dash], motion: null };
}

// pass — closed ring + check.
function buildPass() {
  const ringEl = ring({ stroke: PALETTE.success, 'stroke-width': 1.8 });
  const check = stroke({ d: 'M7.9 12.2 L10.9 15.2 L16.1 9.1', stroke: PALETTE.success });
  return { nodes: [ringEl, check], motion: { type: 'settle' } };
}

// defect — closed ring + cross.
function buildDefect() {
  const ringEl = ring({ stroke: PALETTE.error, 'stroke-width': 1.8 });
  const cross = stroke({ d: 'M8.9 8.9 L15.1 15.1 M15.1 8.9 L8.9 15.1', stroke: PALETTE.error });
  return { nodes: [ringEl, cross], motion: { type: 'settle' } };
}

// inconclusive — dashed ring (undetermined) + question mark.
function buildInconclusive() {
  const ringEl = ring({ stroke: PALETTE.warning, 'stroke-width': 1.8, 'stroke-dasharray': '3.1 2.6' });
  const hook = stroke({
    d: 'M9.5 8.4 a2.94 2.94 0 1 1 4.4 3.9 c-0.9 0.5 -1.6 1.1 -1.6 2.2',
    stroke: PALETTE.warning,
    'stroke-width': 2.1,
  });
  const dot = shape('circle', {
    class: 'status-mark__dot status-mark__dot--q',
    cx: 12.3,
    cy: 17.1,
    r: 1.15,
    fill: PALETTE.warning,
    stroke: 'none',
  });
  return { nodes: [ringEl, hook, dot], motion: { type: 'settle' } };
}

const GLYPHS = {
  idle: buildIdle,
  busy: buildBusy,
  empty: buildEmpty,
  pass: buildPass,
  defect: buildDefect,
  inconclusive: buildInconclusive,
};

// ------------------------------------------------------------------ motion
// WAAPI only, transform/opacity only. Restricted to the mark's own elements;
// no timers, no rAF loops. Loop marks pause offscreen (dotLottie's
// freezeOnOffscreen) and every mark is torn down when its host is replaced.

const active = new Set(); // entries that may hold (or restart) animations
const byRoot = new WeakMap(); // mark root -> entry
const observed = new WeakMap(); // mark root -> entry (IntersectionObserver lookup)
let media = null;
let mediaBound = false;
let observer = null;

function prefersReduced() {
  try {
    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      return window.matchMedia(REDUCE_QUERY).matches;
    }
  } catch (_) {
    /* matchMedia unavailable: treat as normal motion */
  }
  return false;
}

function canAnimate() {
  return typeof document !== 'undefined'
    && typeof Element !== 'undefined'
    && typeof Element.prototype.animate === 'function';
}

// One shared media listener for the module's lifetime: flips loops off/on and
// settles one-shot animations when the OS setting changes mid-session.
function ensureMedia() {
  if (mediaBound) return;
  mediaBound = true;
  try {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    media = window.matchMedia(REDUCE_QUERY);
    const onChange = () => syncMotion();
    if (media && typeof media.addEventListener === 'function') media.addEventListener('change', onChange);
    else if (media && typeof media.addListener === 'function') media.addListener(onChange);
  } catch (_) {
    /* reduced-motion query is best-effort */
  }
}

// One shared observer: pause looped marks while they are offscreen.
function ensureObserver() {
  if (observer || typeof IntersectionObserver !== 'function') return observer;
  observer = new IntersectionObserver((records) => {
    for (const rec of records) {
      const entry = observed.get(rec.target);
      if (!entry) continue;
      if (rec.isIntersecting) {
        entry.visible = true;
        entry.wasConnected = true;
        if (entry.anims.length) entry.anims.forEach(resumeAnim);
        else playEntry(entry);
      } else {
        entry.visible = false;
        entry.anims.forEach(pauseAnim);
      }
    }
  }, { rootMargin: '96px' });
  return observer;
}

function pauseAnim(anim) {
  try {
    anim.pause();
  } catch (_) {
    /* animation already finished */
  }
}

function resumeAnim(anim) {
  try {
    anim.play();
  } catch (_) {
    /* animation already finished */
  }
}

function animsFor(motion, svgEl) {
  if (motion.type === 'dots') {
    const anims = [];
    motion.wraps.forEach((wrap, i) => {
      if (typeof wrap.animate !== 'function') return;
      anims.push(wrap.animate([
        { transform: 'translateY(0px)', opacity: 0.35 },
        { transform: 'translateY(-2.8px)', opacity: 1 },
        { transform: 'translateY(0px)', opacity: 0.35 },
      ], { duration: 960, delay: i * 150, iterations: Infinity, easing: EASE_PULSE }));
    });
    return anims;
  }
  if (motion.type === 'pulse') {
    const anims = [];
    motion.nodes.forEach((node) => {
      if (typeof node.animate !== 'function') return;
      anims.push(node.animate([
        { opacity: 0.3 },
        { opacity: 1 },
        { opacity: 0.3 },
      ], { duration: 3200, iterations: Infinity, easing: 'ease-in-out' }));
    });
    return anims;
  }
  if (motion.type === 'settle') {
    if (typeof svgEl.animate !== 'function') return [];
    return [svgEl.animate([
      { opacity: 0, transform: 'scale(0.82)' },
      { opacity: 1, transform: 'scale(1)' },
    ], { duration: 220, easing: EASE_SETTLE, fill: 'backwards' })];
  }
  return [];
}

function playEntry(entry) {
  if (entry.anims.length || prefersReduced() || !entry.visible) return;
  let anims = [];
  try {
    anims = animsFor(entry.motion, entry.svgEl).filter(Boolean);
  } catch (_) {
    anims = [];
  }
  if (!anims.length) return;
  entry.anims = anims;
  if (entry.loop) return;
  // One-shot settle: drop all bookkeeping as soon as it finishes or is cancelled.
  let settled = false;
  const settle = () => {
    if (settled) return;
    settled = true;
    entry.anims = [];
    active.delete(entry);
    releaseRefs(entry.host);
  };
  anims.forEach((anim) => {
    anim.addEventListener('finish', settle);
    anim.addEventListener('cancel', settle);
  });
}

function stopEntry(entry) {
  const anims = entry.anims;
  entry.anims = [];
  anims.forEach((anim) => {
    try {
      anim.cancel();
    } catch (_) {
      /* animation already finished */
    }
  });
}

function releaseRefs(root) {
  byRoot.delete(root);
  observed.delete(root);
  if (observer) {
    try {
      observer.unobserve(root);
    } catch (_) {
      /* not observed */
    }
  }
}

// Cancel every animation belonging to a mark root and forget it.
function releaseMark(root) {
  const entry = byRoot.get(root);
  if (entry) {
    stopEntry(entry);
    active.delete(entry);
  }
  releaseRefs(root);
  if (typeof root.getAnimations === 'function') {
    try {
      root.getAnimations({ subtree: true }).forEach((anim) => anim.cancel());
    } catch (_) {
      /* getAnimations unsupported for this subtree */
    }
  }
}

function pruneDetached() {
  active.forEach((entry) => {
    if (entry.wasConnected && !entry.host.isConnected) releaseMark(entry.host);
  });
}

function syncMotion() {
  pruneDetached();
  const reduced = prefersReduced();
  active.forEach((entry) => {
    if (reduced) stopEntry(entry);
    else if (entry.loop) playEntry(entry);
  });
}

function startMotion(markRoot, svgEl, motion) {
  if (!motion || !canAnimate()) return;
  const loop = motion.type === 'dots' || motion.type === 'pulse';
  // One-shot settles never run under reduced motion: the static SVG is final.
  if (!loop && prefersReduced()) return;
  const entry = {
    host: markRoot,
    svgEl,
    motion,
    loop,
    anims: [],
    visible: true,
    wasConnected: !!markRoot.isConnected,
  };
  active.add(entry);
  byRoot.set(markRoot, entry);
  ensureMedia();
  if (loop) {
    const io = ensureObserver();
    if (io) {
      observed.set(markRoot, entry);
      try {
        io.observe(markRoot);
      } catch (_) {
        observed.delete(markRoot);
      }
    }
  }
  playEntry(entry);
}

// ------------------------------------------------------------------ public API

// Build a decorative status mark. `kind` is one of STATUS_KINDS (unknown values
// fall back to 'idle'). The returned <span> is aria-hidden and carries
// data-status-kind so callers/tests can identify the rendered state.
export function createStatusMark(kind) {
  const k = normalizeKind(kind);
  const root = document.createElement('span');
  root.className = `status-mark status-mark--${k}`;
  root.setAttribute('aria-hidden', 'true');
  root.setAttribute('data-status-kind', k);

  const svgEl = shape('svg', {
    class: 'status-mark__svg',
    viewBox: '0 0 24 24',
    width: '1em',
    height: '1em',
    fill: 'none',
    focusable: 'false',
  });
  const glyph = GLYPHS[k]();
  glyph.nodes.forEach((node) => svgEl.appendChild(node));
  root.appendChild(svgEl);
  startMotion(root, svgEl, glyph.motion);
  return root;
}

function directMark(host) {
  const kids = host.children;
  for (let i = 0; i < kids.length; i += 1) {
    if (kids[i].classList && kids[i].classList.contains('status-mark')) return kids[i];
  }
  return null;
}

// Mount marks into every [data-status-mark] host inside `root` (including
// `root` itself). Each host gets one .status-mark child matching its value;
// re-running is idempotent (matching marks are kept, stale ones are replaced).
// Returns the number of marks mounted by this call.
export function initStatusVisuals(root) {
  pruneDetached();
  if (!root || typeof root.querySelectorAll !== 'function') return 0;
  const hosts = [];
  if (typeof root.matches === 'function' && root.matches('[data-status-mark]')) hosts.push(root);
  const nested = root.querySelectorAll('[data-status-mark]');
  for (let i = 0; i < nested.length; i += 1) hosts.push(nested[i]);

  let mounted = 0;
  for (const host of hosts) {
    if (typeof host.appendChild !== 'function' || !host.classList) continue;
    const kind = normalizeKind(host.getAttribute('data-status-mark'));
    const existing = directMark(host);
    if (existing && existing.getAttribute('data-status-kind') === kind) continue;
    Array.from(host.children).forEach((child) => {
      if (child.classList && child.classList.contains('status-mark')) releaseMark(child);
    });
    // Clearing by textContent drops any stale mark, placeholder text or
    // comment node in one step without parsing markup.
    host.textContent = '';
    host.appendChild(createStatusMark(kind));
    mounted += 1;
  }
  return mounted;
}
