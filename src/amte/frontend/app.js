// AMTE single-page app entry point. Dynamic text is only rendered via textContent.
import {
  h, clear, api, toast, openModal, closeModal, getApiKey, setApiKey,
} from './ui.js';
import { renderReport } from './report.js';
import { applicableFamilies, configPayload, jobIsActive } from './logic.js';
import { openItemModal } from './item_form.js';
import {
  animateBars, enterStagger, flipList, playEnter, playExit,
} from './js/motion.js';
import { initStatusVisuals } from './js/visuals.js';
import {
  renderSidebar, renderItemCard, renderConfig, renderHistory, renderMetrics, renderAudit,
} from './views.js';

const state = {
  meta: null,
  items: [],
  activeId: null,
  item: null,
  runs: [],
  report: null,
  regression: null,
  busy: false,
  view: 'item',
  loadToken: 0,
  metrics: null,
  audit: null,
  auditBusy: false,
  config: { families: [], profile: 'robust', tolerance: 2, background: false },
};

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function waitForJob(jobId) {
  for (let attempt = 0; attempt < 900; attempt += 1) {
    const job = await api(`/api/jobs/${enc(jobId)}`);
    if (!jobIsActive(job)) return job;
    await sleep(500);
  }
  throw new Error('The background run is still executing. Reopen the assessment shortly to view the result.');
}

const contentEl = () => document.getElementById('content');
const enc = (value) => encodeURIComponent(value);

// ------------------------------------------------------- motion (AutoAnimate)
// AutoAnimate-style add / remove / remain semantics, built from the existing
// WAAPI helpers in js/motion.js (every helper is a no-op under
// prefers-reduced-motion, so the DOM still updates synchronously):
//   add    -> scale(.98) + opacity 0, held hidden briefly, then scale(1) + opacity 1
//   remain -> flipList slides surviving regions from their previous box
//   remove -> the leaving node is pinned (position:absolute, old rect, inert,
//             pointer-events:none) and animated scale(1)->scale(.98) + fade
//             while the new content is already in place underneath it.
const AA_ENTER = [
  { transform: 'scale(0.98)', opacity: 0 },
  { transform: 'scale(0.98)', opacity: 0, offset: 0.45 },
  { transform: 'scale(1)', opacity: 1 },
];
const AA_EXIT = [
  { transform: 'scale(1)', opacity: 1 },
  { transform: 'scale(0.98)', opacity: 0 },
];
const AA_ENTER_MS = 240;
const AA_EXIT_MS = 150;
const AA_EASE_OUT = 'cubic-bezier(0.16, 1, 0.3, 1)';
const AA_EXIT_EASE = 'ease-out';
// Renders that land this soon after a view swap (for example selectItem's
// follow-up render once the report arrives) are folded into the same entrance
// instead of FLIP-ing from a half-finished enter animation.
const AA_FRESH_WINDOW_MS = 350;

let metricsLoading = false;
let freshUntil = 0;
const viewMemory = { rendered: false, kind: null, itemId: null, reportKey: null };

function ensurePositioned(node) {
  if (!node) return;
  try {
    if (window.getComputedStyle(node).position === 'static') node.style.position = 'relative';
  } catch (err) {
    // Non-fatal: ghosts just anchor to the nearest positioned ancestor.
  }
}

function lockGhost(node) {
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
function pinGhost(container, node) {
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
function ghostAll(el) {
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
function cancelNodeAnimations(node) {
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
function settleChildAnimations(el) {
  Array.prototype.forEach.call(el.children, cancelNodeAnimations);
}

// Mount status visuals (js/visuals.js) into [data-status-mark] placeholders.
// Decorative only: a failure must never block rendering.
function mountStatusVisuals(root) {
  if (!root || typeof initStatusVisuals !== 'function') return;
  try {
    initStatusVisuals(root);
  } catch (err) {
    // Ignore: visuals are non-essential.
  }
}

// ------------------------------------------------------------------- actions
async function refreshItems() {
  state.items = await api('/api/items');
}

async function selectItem(id, keepRunId) {
  const token = ++state.loadToken;
  state.view = 'item';
  state.activeId = id;
  state.report = null;
  state.regression = null;
  let item;
  let runs;
  try {
    item = await api(`/api/items/${enc(id)}`);
    runs = await api(`/api/items/${enc(id)}/runs`);
  } catch (err) {
    toast(err.message, 'error');
    return;
  }
  if (token !== state.loadToken || state.view !== 'item') return;
  state.item = item;
  state.runs = runs;
  ctx.renderSidebar();
  renderContent();
  const target = keepRunId || (state.runs.length ? state.runs[state.runs.length - 1].run_id : null);
  if (target) await loadRun(target);
}

async function loadRun(runId) {
  const token = state.loadToken;
  const itemId = state.activeId;
  let report;
  try {
    report = await api(`/api/runs/${enc(runId)}`);
  } catch (err) {
    toast(err.message, 'error');
    return;
  }
  if (token !== state.loadToken || state.view !== 'item' || itemId !== state.activeId) return;
  if (report.item_id !== itemId) {
    toast('That run belongs to a different assessment.', 'error');
    return;
  }
  state.report = report;
  const idx = state.runs.findIndex((r) => r.run_id === runId);
  state.regression = null;
  if (idx > 0) {
    const base = state.runs[idx - 1].run_id;
    try {
      const reg = await api(
        `/api/items/${enc(itemId)}/regression?base=${enc(base)}&candidate=${enc(runId)}`,
      );
      if (token === state.loadToken && state.view === 'item' && state.activeId === itemId) {
        state.regression = reg;
      }
    } catch (err) {
      state.regression = null;
    }
  }
  if (token !== state.loadToken || state.view !== 'item' || state.activeId !== itemId) return;
  renderContent();
  window.scrollTo(0, 0);
}

async function seedDemo() {
  try {
    const res = await api('/api/seed', { method: 'POST' });
    await refreshItems();
    ctx.renderSidebar();
    const created = res.created.length;
    toast(created ? `Loaded ${created} demo assessment(s).` : 'Demo assessments are already loaded.');
    if (created && !state.activeId) await selectItem(res.created[0]);
    else if (!state.activeId && state.items.length) await selectItem(state.items[0].id);
  } catch (err) {
    toast(err.message, 'error');
  }
}

async function labelFinding(findingId, label, note) {
  try {
    await api(`/api/findings/${enc(findingId)}/label`, { method: 'POST', body: { label, note: note || '' } });
    const runId = state.report.run_id;
    state.report = await api(`/api/runs/${enc(runId)}`);
    state.runs = await api(`/api/items/${enc(state.activeId)}/runs`);
    ctx.renderSidebar();
    renderContent({ motion: false });
    requestAnimationFrame(() => {
      const replacement = Array.from(document.querySelectorAll('[data-finding-id]'))
        .find((button) => button.dataset.findingId === findingId && button.dataset.findingLabel === label);
      if (replacement) replacement.focus();
    });
  } catch (err) {
    toast(err.message, 'error');
  }
}

function setRunStatus(message) {
  const status = document.getElementById('run-status');
  if (status) status.textContent = message;
}

async function runMutations() {
  if (state.busy || !state.activeId) return;
  const itemId = state.activeId;
  const families = applicableFamilies(state.config, state.item);
  if (!families.length) {
    toast('Select at least one mutation family that applies to this assessment.', 'error');
    return;
  }
  const config = configPayload(state.config, families);
  const token = state.loadToken;
  const useBackground = !!state.config.background && !(state.meta && state.meta.background_jobs === false);
  state.busy = true;
  setRunStatus('Mutation run started.');
  renderContent();
  try {
    let report;
    if (useBackground) {
      const job = await api(`/api/items/${enc(itemId)}/runs?background=true`, { method: 'POST', body: config });
      const finished = await waitForJob(job.job_id);
      if (finished.status !== 'succeeded' || !finished.run_id) {
        throw new Error(finished.error || 'background run did not complete');
      }
      report = await api(`/api/runs/${enc(finished.run_id)}`);
    } else {
      report = await api(`/api/items/${enc(itemId)}/runs`, { method: 'POST', body: config });
    }
    state.busy = false;
    await refreshItems();
    // The user may have navigated away while the run was executing: never attach
    // this report to a different assessment's view.
    if (state.activeId !== itemId || state.view !== 'item' || token !== state.loadToken) {
      ctx.renderSidebar();
      const d = report.summary.defects;
      setRunStatus(`Run complete: ${report.summary.total} tests, ${d} defects.`);
      toast(`Run complete for ${itemId}: ${report.summary.total} tests, ${d} defect${d === 1 ? '' : 's'}. Open the assessment to view the report.`);
      return;
    }
    state.report = report;
    state.runs = await api(`/api/items/${enc(itemId)}/runs`);
    state.regression = null;
    const idx = state.runs.findIndex((r) => r.run_id === report.run_id);
    if (idx > 0) {
      try {
        state.regression = await api(
          `/api/items/${enc(itemId)}/regression?base=${enc(state.runs[idx - 1].run_id)}&candidate=${enc(report.run_id)}`,
        );
      } catch (err) {
        state.regression = null;
      }
    }
    ctx.renderSidebar();
    renderContent();
    requestAnimationFrame(() => document.getElementById('run-mutations-button')?.focus());
    const d = report.summary.defects;
    if (report.summary.total === 0) {
      setRunStatus('Run complete: no test cases apply to this assessment.');
      toast('Run complete: no test cases apply to this assessment for the selected families.');
    } else {
      setRunStatus(`Run complete: ${report.summary.total} tests, ${d} defects.`);
      toast(`Run complete: ${report.summary.total} tests, ${d} defect${d === 1 ? '' : 's'}.`);
    }
  } catch (err) {
    state.busy = false;
    if (state.activeId === itemId && state.view === 'item') renderContent();
    setRunStatus(`Mutation run failed: ${err.message}`);
    toast(err.message, 'error');
  }
}

async function showDiff(rec) {
  try {
    const diff = await api(`/api/items/${enc(rec.id)}/diff`);
    const rows = diff.changes.length
      ? diff.changes.map((c) => h('li', { class: 'mt-8' },
          h('span', { class: 'badge neutral' }, c.kind),
          ' ',
          h('code', { text: c.path }),
          h('div', { class: 'small muted' }, `${JSON.stringify(c.before)} → ${JSON.stringify(c.after)}`),
        ))
      : [h('li', { class: 'small muted' }, 'No field-level changes between these versions.')];
    openModal(h('div', { class: 'modal' },
      h('div', { class: 'spread' },
        h('h3', {}, `Changes v${diff.from_version} → v${diff.to_version}`),
        h('button', { class: 'btn small ghost', type: 'button', onClick: closeModal }, 'Close'),
      ),
      h('ul', { class: 'run-list mt-12' }, rows),
    ));
  } catch (err) {
    toast(err.message, 'error');
  }
}

// ----------------------------------------------------------- metrics and audit
async function openMetrics() {
  state.view = 'metrics';
  state.loadToken += 1;
  metricsLoading = true;
  ctx.renderSidebar();
  renderContent();
  try {
    state.metrics = await api('/api/metrics');
  } catch (err) {
    metricsLoading = false;
    toast(err.message, 'error');
    if (state.view === 'metrics') {
      state.view = 'item';
      ctx.renderSidebar();
      renderContent();
    }
    return;
  }
  metricsLoading = false;
  if (state.view === 'metrics') renderContent();
}

function openAudit() {
  state.view = 'audit';
  state.loadToken += 1;
  ctx.renderSidebar();
  renderContent();
}

function backToItem() {
  state.view = 'item';
  state.loadToken += 1;
  ctx.renderSidebar();
  renderContent();
}

async function runAudit() {
  if (state.auditBusy) return;
  const families = state.config.families.slice();
  if (!families.length) {
    toast('Select at least one mutation family.', 'error');
    return;
  }
  state.auditBusy = true;
  renderContent();
  try {
    state.audit = await api('/api/audit', { method: 'POST', body: { config: configPayload(state.config, families) } });
    await refreshItems();
    ctx.renderSidebar();
  } catch (err) {
    toast(err.message, 'error');
  }
  state.auditBusy = false;
  if (state.view === 'audit') renderContent();
}

// -------------------------------------------------------------------- render
function viewSnapshot() {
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

// Builds the next content tree without touching the live DOM, so the current
// children can be measured (FLIP) or ghosted (exit) before they are replaced.
function buildContent(next, options = {}) {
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
  const next = viewSnapshot();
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

// ------------------------------------------------- sidebar list transitions
// views.renderSidebar rebuilds #item-list through flipList (add + remain). This
// wrapper adds the AutoAnimate "remove" half: rows that disappeared are pinned
// at their old box as inert ghosts that scale down and fade while the
// surviving rows slide into the gap.
function exitListRow(list, row, listRect) {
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

function renderSidebarAnimated() {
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
  renderSidebar(ctx);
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

function promptApiKey() {
  const current = getApiKey();
  const value = window.prompt('API key for this tab (kept in sessionStorage until the tab closes):', current || '');
  if (value === null) return;
  setApiKey(value.trim());
  toast(value.trim() ? 'API key saved for this tab.' : 'API key cleared.');
  api('/api/meta')
    .then((meta) => { state.meta = meta; renderContent(); })
    .catch((err) => toast(err.message, 'error'));
}

const ctx = {
  state,
  enc,
  api,
  refreshItems,
  seedDemo,
  selectItem,
  loadRun,
  runMutations,
  labelFinding,
  showDiff,
  openMetrics,
  backToItem,
  runAudit,
  renderSidebar: renderSidebarAnimated,
  renderContent,
  openItemModal: (existing) => openItemModal(ctx, existing),
};

// ---------------------------------------------------------------------- boot
function boot() {
  document.getElementById('btn-seed').addEventListener('click', seedDemo);
  document.getElementById('btn-new').addEventListener('click', () => openItemModal(ctx, null));
  document.getElementById('btn-metrics').addEventListener('click', openMetrics);
  document.getElementById('btn-audit').addEventListener('click', openAudit);
  const keyBtn = document.getElementById('btn-key');
  if (keyBtn) keyBtn.addEventListener('click', promptApiKey);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
  });
  api('/api/meta')
    .then(async (meta) => {
      state.meta = meta;
      state.config.families = meta.families.map((f) => f.id);
      const preferred = meta.grader_profiles.find((p) => p.id === 'robust' && p.available)
        || meta.grader_profiles.find((p) => p.available)
        || meta.grader_profiles[0];
      state.config.profile = preferred ? preferred.id : 'robust';
      await refreshItems();
      ctx.renderSidebar();
      renderContent();
      if (state.items.length) await selectItem(state.items[0].id);
    })
    .catch((err) => {
      renderBootError(err);
    });
}

boot();
