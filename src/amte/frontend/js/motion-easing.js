// Easing tokens and preset lookup for the AMTE motion engine.
// Adapted from anime.js v4 ease names: a named table of CSS cubic-bezier curves
// resolved to a WAAPI easing string. Motion helpers never write DOM text;
// numeric read-outs elsewhere in the frontend are written via textContent.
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
