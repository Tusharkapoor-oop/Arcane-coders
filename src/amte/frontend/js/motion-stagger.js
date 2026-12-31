// Stagger distribution for the AMTE motion engine: anime.js-style delay
// functions (index / grid distance / jitter / total ranges). Pure math, no DOM
// writes; numeric read-outs elsewhere are written via textContent.

import { toTargets } from './motion-core.js';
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
