// Content build + commit pipeline for the AMTE single-page app: snapshots the
// next view, renders it off-DOM, then swaps it in with AutoAnimate-style
// add / remove / remain transitions. Dynamic text is rendered via textContent
// by the view modules; this file only wires structure and motion.

import { h, clear } from '../ui.js';
import { renderReport } from '../report.js';
import { openItemModal } from '../item_form.js';
import { animateBars, enterStagger, flipList, playEnter, playExit } from './motion.js';
import {
  renderItemCard, renderConfig, renderHistory, renderMetrics, renderAudit,
} from '../views.js';
import {
  AA_ENTER, AA_ENTER_MS, AA_EASE_OUT, AA_EXIT, AA_EXIT_EASE, AA_EXIT_MS,
  AA_FRESH_WINDOW_MS, cancelNodeAnimations, ensurePositioned, ghostAll,
  mountStatusVisuals, pinGhost, settleChildAnimations,
} from './transitions.js';

const contentEl = () => document.getElementById('content');

const viewMemory = { rendered: false, kind: null, itemId: null, reportKey: null };
let freshUntil = 0;
let metricsLoading = false;

/** Toggle the loading placeholder for the metrics view. */
export function setMetricsLoading(flag) {
  metricsLoading = !!flag;
}

function viewSnapshot(state) {
  if (state.view === 'metrics') return { kind: 'metrics', itemId: null, reportKey: null };
  if (state.view === 'audit') return { kind: 'audit', itemId: null, reportKey: null };
  if (!state.activeId || !state.item) return { kind: 'empty', itemId: null, reportKey: null };
  return {
    kind: 'item',
    itemId: state.activeId,
    reportKey: state.report ? state.report.run_id : null,
  };
}

function tagRegion(node, region, key) {
  node.setAttribute('data-region', region);
  node.setAttribute('data-flip-key', key);
  return node;
}

/**
 * Build the content controller bound to the app's state and actions.
 * @param {object} deps
 * @param {object} deps.state Shared app state object.
 * @param {function} deps.getCtx Returns the ctx object passed to view renderers.
 * @param {function} deps.seedDemo Loads the demo assessments (empty-state action).
 * @param {function} deps.labelFinding Labels a finding (report action).
 * @returns {{renderContent: function, renderBootError: function}}
 */
export function createContentController({ state, getCtx, seedDemo, labelFinding }) {
  // Builds the next content tree without touching the live DOM, so the current
  // children can be measured (FLIP) or ghosted (exit) before they are replaced.
  function buildContent(next, options = {}) {
    const ctx = getCtx();
    const children = [];
    let reportEl = null;
    let emptyEl = null;
    if (next.kind === 'metrics') {
      const node = metricsLoading
        ? h('div', { class: 'empty-state' }, h('p', {}, 'Loading review metrics…'))
        : renderMetrics(ctx);
      const stateKey = metricsLoading ? 'loading' : (state.metrics ? 'ready' : 'empty');
      children.push(tagRegion(node, 'metrics', `metrics:${stateKey}`));
    } else if (next.kind === 'audit') {
      const node = renderAudit(ctx);
      const stateKey = state.auditBusy ? 'busy' : (state.audit ? 'ready' : 'idle');
      children.push(tagRegion(node, 'audit', `audit:${stateKey}`));
    } else if (next.kind === 'empty') {
      emptyEl = h('div', { class: 'empty-state' },
        h('h3', {}, 'No assessment selected'),
        h('p', { class: 'mt-8' }, 'Load the demo assessments to explore AMTE, or create a new assessment to run mutation tests on your own.'),
        h('div', { class: 'row mt-16', style: { justifyContent: 'center' } },
          h('button', { class: 'btn primary', type: 'button', onClick: seedDemo }, 'Load demo assessments'),
          h('button', { class: 'btn', type: 'button', onClick: () => openItemModal(ctx, null) }, 'New assessment'),
        ),
      );
      children.push(tagRegion(emptyEl, 'empty', 'empty'));
    } else {
      const card = renderItemCard(ctx);
      children.push(tagRegion(card, 'item', `item:${next.itemId}:${state.item.version}`));
      const form = renderConfig(ctx);
      children.push(tagRegion(form, 'config', `config:${next.itemId}`));
      if (state.report) {
        reportEl = renderReport(state.report, state.regression, state.meta, {
          onLabel: labelFinding,
          animate: options.animateReport !== false,
        });
        children.push(tagRegion(reportEl, 'report', `report:${state.report.run_id}`));
      }
      const history = renderHistory(ctx);
      if (history) children.push(tagRegion(history, 'history', `history:${state.runs.length}`));
    }
    return {
      kind: next.kind,
      itemId: next.itemId,
      reportKey: next.reportKey,
      children,
      reportEl,
      emptyEl,
    };
  }

  function commitContent(el, built, flags) {
    const { motion, swap, fresh, reportGhostable, reportIncoming } = flags;

    // AutoAnimate "remove" for a replaced report: the outgoing report is pinned
    // where it was (inside mutate, so flipList still measured the old layout) and
    // the incoming report takes its place without a hard cut.
    const oldReport = motion && reportGhostable ? el.querySelector('[data-region="report"]') : null;
    let reportGhost = null;

    // AutoAnimate "remove" for a whole view swap: everything on screen moves
    // into one inert overlay that shrinks and fades while the new view enters.
    let pageGhost = null;
    if (motion && swap && el.firstChild) {
      ensurePositioned(el);
      pageGhost = ghostAll(el);
    }

    const mount = () => {
      if (oldReport && el.contains(oldReport)) {
        ensurePositioned(el);
        reportGhost = pinGhost(el, oldReport);
      }
      clear(el);
      for (const child of built.children) el.appendChild(child);
    };

    if (motion && !fresh) {
      // AutoAnimate "remain"/"add": same-view update. Surviving regions slide
      // from their previous box, new regions (new run report, history, loaded
      // metrics/audit) fade in; untouched regions stay still.
      settleChildAnimations(el);
      flipList(el, 'data-flip-key', mount);
    } else {
      mount();
    }

    if (motion) {
      if (fresh) {
        // AutoAnimate "add": staggered rise for the incoming view.
        if (built.emptyEl) enterStagger(built.emptyEl, { y: 10, dur: 220, stagger: 60 });
        else enterStagger(el, { y: 6, dur: 180, stagger: 30 });
      } else if (reportIncoming && built.reportEl) {
        // AutoAnimate "add" keyframes for a report that lands in a stable view.
        // flipList already queued a generic fade for the new key; replace it so
        // the report gets the scale+hold add curve instead of two stacked fades.
        cancelNodeAnimations(built.reportEl);
        playEnter(built.reportEl, AA_ENTER, {
          duration: AA_ENTER_MS, delay: 0, easing: AA_EASE_OUT, fill: 'backwards',
        });
      }
    }

    // Visuals go in before the ghosts are attached so a leaving ghost is never
    // re-initialised mid-exit.
    mountStatusVisuals(el);

    // Ghosts are appended after the enter stagger so they are never staggered.
    if (reportGhost) {
      el.appendChild(reportGhost);
      playExit(reportGhost, AA_EXIT, () => reportGhost.remove(), {
        duration: AA_EXIT_MS, easing: AA_EXIT_EASE,
      });
    }
    if (pageGhost) {
      el.appendChild(pageGhost);
      playExit(pageGhost, AA_EXIT, () => pageGhost.remove(), {
        duration: AA_EXIT_MS + 40, easing: AA_EXIT_EASE,
      });
    }
  }

  function renderContent(options = {}) {
    const motion = options.motion !== false;
    const el = contentEl();
    if (!el) return;
    const now = performance.now();
    const prev = { ...viewMemory };
    const next = viewSnapshot(state);
    const swap = prev.rendered && (
      prev.kind !== next.kind || (next.kind === 'item' && prev.itemId !== next.itemId)
    );
    const recentSwap = !swap && freshUntil > now;
    // A real arrival at a view (first paint or view swap) versus a follow-up
    // render folded into the same entrance.
    const arrived = !prev.rendered || swap;
    const fresh = arrived || recentSwap;
    const reportSwapped = !swap && prev.kind === 'item'
      && next.kind === 'item' && prev.reportKey !== next.reportKey;
    // Replay the report's staged reveal / counters / bars only when the report
    // actually arrives, never for busy toggles or other in-place re-renders.
    const reportFresh = motion && (arrived || reportSwapped);
    const built = buildContent(next, { animateReport: reportFresh });

    commitContent(el, built, {
      motion,
      swap,
      fresh,
      reportGhostable: reportSwapped && !recentSwap && !!prev.reportKey,
      reportIncoming: reportSwapped && !fresh,
    });

    viewMemory.kind = next.kind;
    viewMemory.itemId = next.itemId;
    viewMemory.reportKey = next.reportKey;
    viewMemory.rendered = true;
    freshUntil = motion && swap ? now + AA_FRESH_WINDOW_MS : 0;

    if (reportFresh && built.reportEl) animateBars(built.reportEl);
  }

  function renderBootError(err) {
    const el = contentEl();
    if (!el) return;
    const prev = { ...viewMemory };
    const node = tagRegion(h('div', { class: 'empty-state' },
      h('h3', {}, 'Could not reach the AMTE API'),
      h('p', { class: 'mt-8' }, err.message),
    ), 'error', 'error');
    commitContent(el, {
      kind: 'error', itemId: null, reportKey: null, children: [node], reportEl: null, emptyEl: node,
    }, {
      motion: true,
      swap: !!prev.rendered,
      fresh: !prev.rendered,
      reportGhostable: false,
      reportIncoming: false,
    });
    viewMemory.kind = 'error';
    viewMemory.itemId = null;
    viewMemory.reportKey = null;
    viewMemory.rendered = true;
    freshUntil = 0;
  }

  return { renderContent, renderBootError };
}
