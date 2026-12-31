// Low-level animate() for the AMTE motion engine: turns keyframes into tracked
// WAAPI animations and exposes a control handle (play/pause/finish/cancel/
// seek/finished). Never writes DOM text itself; numeric read-outs use
// textContent in countUp().

import {
  canAnimate, DURATION_MED, evalParam, inflight, reduced,
  resolveTargetEase, sanitizeFrames, startUpdater, stopUpdater, toTargets,
  toIterations,
} from './motion-core.js';
import { EASE_OUT } from './motion-easing.js';
import { resolveStagger } from './motion-stagger.js';

// ------------------------------------------------------------- animate()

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
