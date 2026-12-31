// Secondary views: sidebar, assessment sheet, run config, history, metrics, audit.
//
// Component patterns adapted from skills/motio-ui/skills/react-bits (plain DOM,
// no effects added): still frame first (every region shares one anatomy: eyebrow
// -> heading -> one supporting line -> actions); group by proximity (chips by
// kind, families under one label, audit headline as a stat card); state changes
// read through words first, paired with decorative js/visuals.js marks via
// `[data-status-mark]` placeholders; sections/tables named by their headings.
// Every dynamic value is inserted as text nodes (textContent), never as HTML.
import { h, clear, fmtDate, fmtMarks, questionTypeLabel } from './ui.js';
import { flipList } from './js/motion.js';
import { familyApplicable } from './logic.js';

// Unique ids for aria-labelledby / for / aria-describedby across re-renders.
let idSeq = 0;
const nextId = (prefix) => `${prefix}-${++idSeq}`;

// Decorative status mark host (filled in by js/visuals.js). The visible word
// always lives in the surrounding text so meaning never depends on the glyph.
const statusMark = (kind) => h('span', { 'data-status-mark': kind, 'aria-hidden': 'true' });

// --------------------------------------------------------------- sidebar
export function renderSidebar(ctx) {
  const { state } = ctx;
  const list = document.getElementById('item-list');
  if (!list) return;
  if (!state.items.length) {
    flipList(list, 'data-item-id', () => {
      clear(list);
      list.appendChild(h('li', { class: 'side-empty' },
        h('p', { class: 'side-empty-title' }, statusMark('empty'), ' No assessments yet'),
        h('p', { class: 'small muted mt-8' }, 'Create one, or load the demo set to see how AMTE works.'),
        h('div', { class: 'side-empty-actions' },
          h('button', { class: 'btn small primary', type: 'button', onClick: () => ctx.seedDemo() }, 'Load demo assessments'),
          h('button', { class: 'btn small ghost', type: 'button', onClick: () => ctx.openItemModal(null) }, 'New assessment'),
        ),
      ));
    });
    return;
  }
  flipList(list, 'data-item-id', () => {
    clear(list);
    for (const it of state.items) {
      const active = it.id === state.activeId && state.view === 'item';
      const runCount = Number(it.run_count) || 0;
      const btn = h('button', {
        class: `item-btn${active ? ' active' : ''}`,
        type: 'button',
        'aria-current': active ? 'true' : null,
        onClick: () => ctx.selectItem(it.id),
      },
        h('span', { class: 't' }, it.title),
        h('span', { class: 'm' },
          h('span', { class: 'badge neutral' }, questionTypeLabel(it.question_type)),
          h('span', {}, `v${it.version}`),
          h('span', {}, `· ${runCount} run${runCount === 1 ? '' : 's'}`),
        ),
      );
      list.appendChild(h('li', { 'data-item-id': it.id }, btn));
    }
  });
}

// --------------------------------------------------------------- item sheet
function rubricTable(spec, labelledBy) {
  const rows = spec.rubric.map((c) => {
    const detail = [];
    if (c.evaluation === 'concepts' && c.concept_groups.length) {
      detail.push('Concepts: ' + c.concept_groups.map((g) => `(${g.join(' | ')})`).join(' & '));
    }
    if (c.evaluation === 'forbidden_pattern' && c.forbidden_patterns.length) {
      detail.push('Forbids: ' + c.forbidden_patterns.join(', '));
    }
    if (c.question_signals.length) detail.push('Question signals: ' + c.question_signals.join(', '));
    return h('tr', {},
      h('td', {}, h('code', { text: c.id })),
      h('td', {}, c.name, detail.length ? h('div', { class: 'small muted' }, detail.join(' · ')) : null),
      h('td', {}, c.evaluation.replace('_', ' ')),
      h('td', { class: 'num' }, fmtMarks(c.max_marks)),
    );
  });
  return h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl', 'aria-labelledby': labelledBy },
    h('thead', {}, h('tr', {},
      h('th', { scope: 'col' }, 'ID'), h('th', { scope: 'col' }, 'Criterion'),
      h('th', { scope: 'col' }, 'Evaluation'), h('th', { scope: 'col', class: 'num' }, 'Marks'))),
    h('tbody', {}, rows)));
}

function testsTable(spec) {
  if (!spec.tests.length) return null;
  return h('details', { class: 'mt-12' },
    h('summary', {}, `Author-declared tests (${spec.tests.length})`),
    h('div', { class: 'tbl-wrap mt-8' }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {},
        h('th', { scope: 'col' }, 'Name'), h('th', { scope: 'col' }, 'Input'), h('th', { scope: 'col' }, 'Expected'))),
      h('tbody', {}, spec.tests.map((t) => h('tr', {},
        h('td', {}, t.name || '—'),
        h('td', {}, h('code', { text: JSON.stringify(t.input) })),
        h('td', {}, h('code', { text: JSON.stringify(t.expected) }))))))),
  );
}

// One metadata group: a single label names the kind once, so chips stay short.
function chipGroup(label, values) {
  const list = (Array.isArray(values) ? values : [])
    .map((v) => (v === null || v === undefined ? '' : String(v).trim()))
    .filter(Boolean);
  if (!list.length) return null;
  return [
    h('div', { class: 'eyebrow mt-16' }, label),
    h('div', { class: 'chips' }, list.map((v) => h('span', { class: 'chip' }, v))),
  ];
}

export function renderItemCard(ctx) {
  const rec = ctx.state.item;
  const spec = rec.spec;
  const totalMarks = spec.rubric.reduce((a, c) => a + c.max_marks, 0);
  const titleId = nextId('item-title');
  const rubricId = nextId('rubric-title');
  return h('section', { class: 'card item-card', 'aria-labelledby': titleId },
    h('div', { class: 'item-head' },
      h('div', { class: 'item-heading' },
        h('div', { class: 'eyebrow' }, `Assessment · ${rec.id}`),
        h('h2', { class: 'item-title', id: titleId }, spec.title),
        h('p', { class: 'item-comp' }, `Competency: ${spec.intended_competency}`),
      ),
      h('div', { class: 'row item-actions' },
        h('span', { class: 'badge accent' }, questionTypeLabel(spec.question_type)),
        h('span', { class: 'badge neutral' }, `v${rec.version}`),
        spec.bloom_level ? h('span', { class: 'badge neutral' }, `Bloom: ${spec.bloom_level}`) : null,
        rec.version > 1
          ? h('button', {
            class: 'btn small ghost', type: 'button',
            'aria-label': `Compare with previous version of ${spec.title}`,
            onClick: () => ctx.showDiff(rec),
          }, 'Compare with previous version')
          : null,
        h('button', {
          class: 'btn small', type: 'button',
          'aria-label': `Edit ${spec.title}`,
          onClick: () => ctx.openItemModal(rec),
        }, 'Edit'),
      ),
    ),
    h('div', { class: 'question-block' },
      h('div', { class: 'eyebrow' }, 'Question'),
      h('p', { class: 'question-text' }, spec.question_text),
    ),
    h('div', { class: 'section-head' },
      h('h3', { class: 'section-title', id: rubricId }, `Rubric · ${fmtMarks(totalMarks)} marks`),
      h('span', { class: 'section-meta' }, `${spec.rubric.length} criteria`),
    ),
    rubricTable(spec, rubricId),
    chipGroup('Constraints', spec.constraints),
    chipGroup('Competency signals', spec.competency_signals),
    chipGroup('Acceptable alternative methods', spec.acceptable_alternative_methods),
    testsTable(spec),
    h('details', { class: 'reference mt-12' },
      h('summary', {}, 'Reference answer'),
      h('pre', { class: 'pre-block', text: spec.reference_answer }),
    ),
    spec.alternative_answers.length
      ? h('details', { class: 'mt-12' },
          h('summary', {}, `Alternative answers (${spec.alternative_answers.length})`),
          ...spec.alternative_answers.map((a) => h('pre', { class: 'pre-block', text: a })),
        )
      : null,
  );
}

// --------------------------------------------------------------- run config
export function renderConfig(ctx) {
  const { state } = ctx;
  const meta = state.meta || {};
  const families = Array.isArray(meta.families) ? meta.families : [];
  const profiles = Array.isArray(meta.grader_profiles) ? meta.grader_profiles : [];
  const titleId = nextId('run-title');
  const familyLabelId = nextId('family-label');
  const profileId = nextId('cfg-profile');
  const profileDescId = nextId('cfg-profile-desc');
  const tolId = nextId('cfg-tolerance');
  const tolHelpId = nextId('cfg-tolerance-help');
  const qtype = state.item ? state.item.spec.question_type : 'short_answer';
  const bgDisabled = meta.background_jobs === false;

  const familyOpts = families.map((f) => {
    const applies = familyApplicable(f.id, qtype);
    const cb = h('input', {
      type: 'checkbox',
      checked: applies && state.config.families.includes(f.id),
      disabled: !applies,
    });
    cb.addEventListener('change', () => {
      const next = new Set(state.config.families);
      if (cb.checked) next.add(f.id);
      else next.delete(f.id);
      state.config.families = families.map((x) => x.id).filter((id) => next.has(id));
    });
    return h('label', { class: `family-opt${applies ? '' : ' disabled'}` },
      cb,
      h('div', {},
        h('strong', {}, f.name),
        h('span', {}, applies ? f.description : 'Only applies to programming items.'),
      ),
    );
  });

  const profileSel = h('select', {
    id: profileId,
    'aria-describedby': profileDescId,
  },
    profiles.map((p) => h('option', {
      value: p.id,
      selected: p.id === state.config.profile,
      disabled: !p.available,
    }, `${p.name}${p.available ? '' : ' — not set up yet'}`)),
  );
  const profileDesc = h('div', { class: 'small muted profile-desc', id: profileDescId });
  const syncProfileDesc = () => {
    const p = profiles.find((x) => x.id === state.config.profile);
    const text = p && p.description ? p.description : '';
    profileDesc.textContent = text;
    profileDesc.hidden = !text;
  };
  syncProfileDesc();
  profileSel.addEventListener('change', () => {
    state.config.profile = profileSel.value;
    syncProfileDesc();
  });

  const tolInput = h('input', {
    id: tolId, type: 'number', min: '0', max: '50', step: '1',
    value: String(state.config.tolerance),
    'aria-describedby': tolHelpId,
  });
  const tolRange = h('input', {
    type: 'range', class: 'range', min: '0', max: '50', step: '1',
    value: String(state.config.tolerance),
    'aria-label': 'Score tolerance slider',
    'aria-describedby': tolHelpId,
  });
  const setTolerance = (raw) => {
    let n = Math.round(Number(raw));
    if (Number.isNaN(n)) n = 0;
    n = Math.max(0, Math.min(50, n));
    state.config.tolerance = n;
    tolInput.value = String(n);
    tolRange.value = String(n);
  };
  tolInput.addEventListener('change', () => setTolerance(tolInput.value));
  tolRange.addEventListener('input', () => setTolerance(tolRange.value));

  const bgInput = h('input', {
    type: 'checkbox',
    class: 'switch',
    checked: !!state.config.background && !bgDisabled,
    disabled: bgDisabled,
  });
  bgInput.addEventListener('change', () => { state.config.background = bgInput.checked; });
  const bgNote = bgDisabled
    ? " — unavailable (the server can't run background jobs right now)"
    : '';

  return h('section', {
    class: 'card control-panel',
    'aria-labelledby': titleId,
    'aria-busy': state.busy ? 'true' : null,
  },
    h('div', { class: 'panel-head' },
      h('div', {},
        h('div', { class: 'eyebrow' }, 'Mutation run'),
        h('h3', { id: titleId }, 'Run mutation tests'),
        h('p', { class: 'small muted mt-8' }, 'Pick what to test against, which grader to test, and how much score wiggle room to allow.'),
      ),
      h('button', {
        class: 'btn primary',
        type: 'button', disabled: state.busy, onClick: ctx.runMutations,
        id: 'run-mutations-button',
      }, state.busy ? [statusMark('busy'), 'Running mutations…'] : 'Run mutation tests'),
    ),
    state.busy
      ? h('div', { class: 'busy-strip', 'aria-hidden': 'true' }, h('i', {}))
      : null,
    h('div', { class: 'eyebrow mt-16', id: familyLabelId }, 'Mutation families'),
    h('div', { class: 'family-grid', role: 'group', 'aria-labelledby': familyLabelId }, familyOpts),
    h('div', { class: 'config-row' },
      h('div', { class: 'field' }, h('label', { for: profileId }, 'Grader under test'), profileSel),
      h('div', { class: 'field' },
        h('label', { for: tolId }, 'Score tolerance (%)'),
        h('div', { class: 'tol-group' }, tolRange, tolInput),
        h('p', { class: 'field-help', id: tolHelpId }, 'How far the score may move before a change counts as a defect.'),
      ),
      profileDesc,
    ),
    h('label', { class: `switch-row${bgDisabled ? ' disabled' : ''}` },
      bgInput,
      h('span', {},
        h('strong', {}, 'Run in background'),
        h('span', { class: 'small muted' }, ` Keep this tab responsive${bgNote}`),
      ),
    ),
  );
}

// ------------------------------------------------------------------ history
export function renderHistory(ctx) {
  const { state } = ctx;
  const runs = Array.isArray(state.runs) ? state.runs : [];
  const titleId = nextId('history-title');
  const head = h('div', { class: 'section-head' },
    h('h3', { class: 'section-title', id: titleId }, 'Run history'),
    h('span', { class: 'section-meta' }, `${runs.length} run${runs.length === 1 ? '' : 's'}`));
  if (!runs.length) {
    return h('section', { class: 'card mt-16', 'aria-labelledby': titleId },
      head,
      h('div', { class: 'empty-state compact' },
        h('p', {}, statusMark('empty'), ' No runs yet. Run mutation tests above to create the first report for this assessment.'),
      ),
    );
  }
  // Newest first; each row states its verdict in words, with a matching mark.
  const rows = runs.slice().reverse().map((r) => {
    const active = !!(state.report && state.report.run_id === r.run_id);
    const kind = r.defects ? 'defect' : 'pass';
    return h('li', {}, h('button', {
      class: `run-btn${active ? ' active' : ''}`,
      type: 'button',
      'aria-current': active ? 'true' : null,
      onClick: () => ctx.loadRun(r.run_id),
    },
      h('span', { class: 'run-id' }, r.run_id),
      h('span', { class: 'run-date' }, fmtDate(r.created_at)),
      h('span', { class: 'badge neutral' }, r.grader_profile.replace(/_/g, ' ')),
      h('span', { class: `badge ${r.defects ? 'high' : 'pass'}` },
        statusMark(kind), `${r.defects} defect${r.defects === 1 ? '' : 's'}`),
      r.inconclusive
        ? h('span', { class: 'badge inconclusive' }, statusMark('inconclusive'), `${r.inconclusive} inconclusive`)
        : null,
      h('span', { class: 'run-date' }, `v${r.item_version}`),
    ));
  });
  return h('section', { class: 'card mt-16', 'aria-labelledby': titleId },
    head,
    h('p', { class: 'small muted' }, 'Pick a run to open its report. "Regression" compares a run against the one before it.'),
    h('ul', { class: 'run-list mt-12' }, rows),
  );
}


// Shimmer placeholder shown while a view is fetching.
export function renderSkeleton() {
  const cards = [0, 1, 2].map(() => h('div', { class: 'skeleton-card' },
    h('div', { class: 'sk sk-line sk-w40' }),
    h('div', { class: 'sk sk-line sk-w70' }),
    h('div', { class: 'sk sk-block' }),
  ));
  return h('div', {},
    h('p', { class: 'sr-only' }, 'Loading review metrics'),
    h('div', { class: 'skeleton-view', 'aria-hidden': 'true' }, cards),
  );
}
export { renderAudit, renderMetrics } from './views_insights.js';
