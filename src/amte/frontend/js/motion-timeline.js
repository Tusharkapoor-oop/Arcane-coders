// Timeline builder for the AMTE motion engine: anime.js-style sequencing with
// position grammar ('<', '>', '+=n', labels) over paused WAAPI animations and
// callback slots. Never writes DOM text; numeric read-outs use textContent.

import {
  canAnimate, clearTimer, DURATION_MED, evalParam, inflight, later,
  reduced, resolveTargetEase, sanitizeFrames, toTargets, toIterations,
} from './motion-core.js';
import { EASE_OUT } from './motion-easing.js';
import { resolveStagger } from './motion-stagger.js';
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
