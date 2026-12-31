// AMTE single-page app entry point. Dynamic text is only rendered via textContent.
import {
  h, toast, openModal, closeModal,
} from './ui.js';
import { api, getApiKey, setApiKey } from './js/api.js';
import { applicableFamilies, configPayload, jobIsActive } from './logic.js';
import { openItemModal } from './item_form.js';
import { renderSidebar } from './views.js';
import { createContentController, setMetricsLoading } from './js/content.js';
import { renderSidebarAnimated } from './js/transitions.js';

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

const enc = (value) => encodeURIComponent(value);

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
  content.renderContent();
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
  content.renderContent();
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
    content.renderContent({ motion: false });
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
  content.renderContent();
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
    content.renderContent();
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
    if (state.activeId === itemId && state.view === 'item') content.renderContent();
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
      h('div', { class: 'modal-head' },
        h('h3', {}, `Changes v${diff.from_version} → v${diff.to_version}`),
        h('button', { class: 'btn small ghost', type: 'button', onClick: closeModal }, 'Close'),
      ),
      h('div', { class: 'modal-body' },
        h('ul', { class: 'run-list mt-12' }, rows),
      ),
    ));
  } catch (err) {
    toast(err.message, 'error');
  }
}

// ----------------------------------------------------------- metrics and audit
async function openMetrics() {
  state.view = 'metrics';
  state.loadToken += 1;
  setMetricsLoading(true);
  ctx.renderSidebar();
  content.renderContent();
  try {
    state.metrics = await api('/api/metrics');
  } catch (err) {
    setMetricsLoading(false);
    toast(err.message, 'error');
    if (state.view === 'metrics') {
      state.view = 'item';
      ctx.renderSidebar();
      content.renderContent();
    }
    return;
  }
  setMetricsLoading(false);
  if (state.view === 'metrics') content.renderContent();
}

function openAudit() {
  state.view = 'audit';
  state.loadToken += 1;
  ctx.renderSidebar();
  content.renderContent();
}

function backToItem() {
  state.view = 'item';
  state.loadToken += 1;
  ctx.renderSidebar();
  content.renderContent();
}

async function runAudit() {
  if (state.auditBusy) return;
  const families = state.config.families.slice();
  if (!families.length) {
    toast('Select at least one mutation family.', 'error');
    return;
  }
  state.auditBusy = true;
  content.renderContent();
  try {
    state.audit = await api('/api/audit', { method: 'POST', body: { config: configPayload(state.config, families) } });
    await refreshItems();
    ctx.renderSidebar();
  } catch (err) {
    toast(err.message, 'error');
  }
  state.auditBusy = false;
  if (state.view === 'audit') content.renderContent();
}

function promptApiKey() {
  const current = getApiKey();
  const value = window.prompt('API key for this tab (kept in sessionStorage until the tab closes):', current || '');
  if (value === null) return;
  setApiKey(value.trim());
  toast(value.trim() ? 'API key saved for this tab.' : 'API key cleared.');
  api('/api/meta')
    .then((meta) => { state.meta = meta; content.renderContent(); })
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
  renderSidebar: () => renderSidebarAnimated(ctx, renderSidebar),
  renderContent: (options) => content.renderContent(options),
  openItemModal: (existing) => openItemModal(ctx, existing),
};

const content = createContentController({
  state,
  getCtx: () => ctx,
  seedDemo,
  labelFinding,
});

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
      content.renderContent();
      if (state.items.length) await selectItem(state.items[0].id);
    })
    .catch((err) => {
      content.renderBootError(err);
    });
}

boot();
