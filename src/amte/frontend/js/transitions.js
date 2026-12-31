// View and sidebar transition helpers: AutoAnimate-style add / remove / remain
// semantics built on the WAAPI helpers in js/motion.js (every helper is a no-op
// under prefers-reduced-motion, so the DOM still updates synchronously).
// Dynamic text is always written by the views via textContent.

import { h } from '../ui.js';
import { playExit } from './motion.js';
import { initStatusVisuals } from './visuals.js';

//   add    -> scale(.98) + opacity 0, held hidden briefly, then scale(1) + opacity 1
//   remain -> flipList slides surviving regions from their previous box
//   remove -> the leaving node is pinned (position:absolute, old rect, inert,
//             pointer-events:none) and animated scale(1)->scale(.98) + fade
//             while the new content is already in place underneath it.
export const AA_ENTER = [
  { transform: 'scale(0.98)', opacity: 0 },
  { transform: 'scale(0.98)', opacity: 0, offset: 0.45 },
  { transform: 'scale(1)', opacity: 1 },
];
export const AA_EXIT = [
  { transform: 'scale(1)', opacity: 1 },
  { transform: 'scale(0.98)', opacity: 0 },
];
export const AA_ENTER_MS = 240;
export const AA_EXIT_MS = 150;
export const AA_EASE_OUT = 'cubic-bezier(0.16, 1, 0.3, 1)';
export const AA_EXIT_EASE = 'ease-out';
// Renders that land this soon after a view swap (for example selectItem's
// follow-up render once the report arrives) are folded into the same entrance
// instead of FLIP-ing from a half-finished enter animation.
export const AA_FRESH_WINDOW_MS = 350;

export function ensurePositioned(node) {
  if (!node) return;
  try {
    if (window.getComputedStyle(node).position === 'static') node.style.position = 'relative';
  } catch (err) {
    // Non-fatal: ghosts just anchor to the nearest positioned ancestor.
  }
}

export function lockGhost(node) {
  node.setAttribute('aria-hidden', 'true');
  node.setAttribute('inert', '');
  try {
    node.inert = true;
  } catch (err) {
    // Older engines: the tabindex strip below still keeps it out of tab order.
  }
  Array.prototype.forEach.call(
    node.querySelectorAll('button, a[href], input, select, textarea, [tabindex]'),
    (ctrl) => ctrl.setAttribute('tabindex', '-1'),
  );
}

// Pin an outgoing node where it was (AutoAnimate's remove style).
export function pinGhost(container, node) {
  const host = container.getBoundingClientRect();
  const rect = node.getBoundingClientRect();
  const ghost = h('div', { class: 'motion-ghost', 'aria-hidden': 'true' });
  Object.assign(ghost.style, {
    position: 'absolute',
    top: `${Math.round(rect.top - host.top)}px`,
    left: `${Math.round(rect.left - host.left)}px`,
    width: `${Math.round(rect.width)}px`,
    height: `${Math.round(rect.height)}px`,
    margin: '0',
    pointerEvents: 'none',
    transformOrigin: 'center',
    zIndex: '3',
    boxSizing: 'border-box',
    overflow: 'hidden',
  });
  node.style.margin = '0';
  ghost.appendChild(node);
  lockGhost(ghost);
  return ghost;
}

// Whole-view exit layer: every current child moves into one inert overlay that
// shrinks and fades while the incoming view enters underneath.
export function ghostAll(el) {
  const ghost = h('div', { class: 'motion-ghost motion-ghost-page', 'aria-hidden': 'true' });
  Object.assign(ghost.style, {
    position: 'absolute',
    top: '0',
    left: '0',
    right: '0',
    pointerEvents: 'none',
    transformOrigin: '50% 0',
    zIndex: '3',
  });
  Array.prototype.slice.call(el.childNodes).forEach((child) => ghost.appendChild(child));
  lockGhost(ghost);
  return ghost;
}

// Cancel in-flight WAAPI enter/FLIP animations on one node (not its subtree).
// CSS keyframes and CSS transitions are left alone: they are not ours to settle.
export function cancelNodeAnimations(node) {
  if (!node || typeof node.getAnimations !== 'function') return;
  let anims;
  try {
    anims = node.getAnimations();
  } catch (err) {
    return;
  }
  for (const anim of anims) {
    if (anim.animationName !== undefined || anim.transitionProperty !== undefined) continue;
    try {
      anim.cancel();
    } catch (err) {
      // Already finished.
    }
  }
}

// Settle the direct children before flipList measures their boxes, so a box
// caught mid-enter is measured at its final (untransformed) position. Deeper
// animations (score bars, descendants) are left alone.
export function settleChildAnimations(el) {
  Array.prototype.forEach.call(el.children, cancelNodeAnimations);
}

// Mount status visuals (js/visuals.js) into [data-status-mark] placeholders.
// Decorative only: a failure must never block rendering.
export function mountStatusVisuals(root) {
  if (!root || typeof initStatusVisuals !== 'function') return;
  try {
    initStatusVisuals(root);
  } catch (err) {
    // Ignore: visuals are non-essential.
  }
}

// ------------------------------------------------- sidebar list transitions
// views.renderSidebar rebuilds #item-list through flipList (add + remain). This
// wrapper adds the AutoAnimate "remove" half: rows that disappeared are pinned
// at their old box as inert ghosts that scale down and fade while the
// surviving rows slide into the gap.
export function exitListRow(list, row, listRect) {
  const node = row.node;
  if (!node || !row.rect.width || !row.rect.height) return;
  node.classList.add('motion-ghost');
  lockGhost(node);
  // Drop the list key so the next sidebar rebuild's flipList ignores the ghost.
  node.removeAttribute('data-item-id');
  Object.assign(node.style, {
    position: 'absolute',
    top: `${Math.round(row.rect.top - listRect.top)}px`,
    left: `${Math.round(row.rect.left - listRect.left)}px`,
    width: `${Math.round(row.rect.width)}px`,
    height: `${Math.round(row.rect.height)}px`,
    margin: '0',
    pointerEvents: 'none',
    transformOrigin: 'center',
    zIndex: '2',
    boxSizing: 'border-box',
  });
  list.appendChild(node);
  playExit(node, AA_EXIT, () => node.remove(), {
    duration: AA_EXIT_MS, easing: AA_EXIT_EASE,
  });
}

export function renderSidebarAnimated(ctx, renderSidebarFn) {
  const list = document.getElementById('item-list');
  const rows = [];
  if (list) {
    Array.prototype.forEach.call(list.children, (li) => {
      if (!li.getAttribute || li.classList.contains('motion-ghost')) return;
      const id = li.getAttribute('data-item-id');
      if (!id) return;
      rows.push({ id, node: li, rect: li.getBoundingClientRect() });
    });
  }
  renderSidebarFn(ctx);
  if (!list) return;
  if (rows.length) {
    const surviving = new Set();
    Array.prototype.forEach.call(list.children, (li) => {
      const id = li.getAttribute && li.getAttribute('data-item-id');
      if (id) surviving.add(id);
    });
    const removed = rows.filter((row) => !surviving.has(row.id) && !row.node.isConnected);
    if (removed.length) {
      ensurePositioned(list);
      const listRect = list.getBoundingClientRect();
      for (const row of removed) exitListRow(list, row, listRect);
    }
  }
  mountStatusVisuals(list);
}
