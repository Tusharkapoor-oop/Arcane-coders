// Secondary views: sidebar, assessment card, history, metrics and audit.
// Every dynamic value is inserted as text nodes (textContent), never as HTML.
import { h, clear, fmtDate, fmtMarks, pct, questionTypeLabel, severityBadge } from './ui.js';
import { flipList } from './js/motion.js';
import { familyApplicable } from './logic.js';

export function renderSidebar(ctx) {
  const { state } = ctx;
  const list = document.getElementById('item-list');
  if (!list) return;
  if (!state.items.length) {
    flipList(list, 'data-item-id', () => {
      clear(list);
      list.appendChild(h('li', { class: 'small muted' }, 'No assessments yet. Create one, or load the demo set to see how AMTE works.'));
    });
    return;
  }
  flipList(list, 'data-item-id', () => {
    clear(list);
    for (const it of state.items) {
      const btn = h('button', {
        class: `item-btn ${it.id === state.activeId && state.view === 'item' ? 'active' : ''}`,
        type: 'button',
        onClick: () => ctx.selectItem(it.id),
      },
        h('span', { class: 't' }, it.title),
        h('span', { class: 'm' },
          h('span', { class: 'badge neutral' }, questionTypeLabel(it.question_type)),
          h('span', {}, `v${it.version}`),
          h('span', {}, `· ${it.run_count} run${it.run_count === 1 ? '' : 's'}`),
        ),
      );
      list.appendChild(h('li', { 'data-item-id': it.id }, btn));
    }
  });
}

// --------------------------------------------------------------- item header
function rubricTable(spec) {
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
  return h('div', { class: 'tbl-wrap mt-12' }, h('table', { class: 'tbl' },
    h('thead', {}, h('tr', {}, h('th', {}, 'ID'), h('th', {}, 'Criterion'), h('th', {}, 'Evaluation'), h('th', { class: 'num' }, 'Marks'))),
    h('tbody', {}, rows),
  ));
}

function testsTable(spec) {
  if (!spec.tests.length) return null;
  return h('details', { class: 'mt-12' },
    h('summary', {}, `Author-declared tests (${spec.tests.length})`),
    h('div', { class: 'tbl-wrap mt-8' }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'Input'), h('th', {}, 'Expected'))),
      h('tbody', {}, spec.tests.map((t) => h('tr', {},
        h('td', {}, t.name || '—'),
        h('td', {}, h('code', { text: JSON.stringify(t.input) })),
        h('td', {}, h('code', { text: JSON.stringify(t.expected) })),
      ))),
    )),
  );
}

export function renderItemCard(ctx) {
  const rec = ctx.state.item;
  const spec = rec.spec;
  const chips = [
    ...(spec.constraints || []).map((c) => h('span', { class: 'chip' }, `constraint: ${c}`)),
    ...(spec.competency_signals || []).map((s) => h('span', { class: 'chip' }, `competency signal: ${s}`)),
    ...(spec.acceptable_alternative_methods || []).map((m) => h('span', { class: 'chip' }, `alt method: ${m}`)),
  ];
  return h('section', { class: 'card' },
    h('div', { class: 'item-head' },
      h('div', {},
        h('div', { class: 'eyebrow' }, `Assessment · ${rec.id}`),
        h('h2', { class: 'item-title' }, spec.title),
        h('p', { class: 'item-comp' }, `Competency: ${spec.intended_competency}`),
      ),
      h('div', { class: 'row' },
        h('span', { class: 'badge accent' }, questionTypeLabel(spec.question_type)),
        h('span', { class: 'badge neutral' }, `v${rec.version}`),
        spec.bloom_level ? h('span', { class: 'badge neutral' }, spec.bloom_level) : null,
        rec.version > 1
          ? h('button', { class: 'btn small ghost', type: 'button', onClick: () => ctx.showDiff(rec) }, 'Compare versions')
          : null,
        h('button', { class: 'btn small', type: 'button', onClick: () => ctx.openItemModal(rec) }, 'Edit'),
      ),
    ),
    h('div', { class: 'eyebrow' }, 'Question'),
    h('p', { class: 'question-text' }, spec.question_text),
    h('div', { class: 'eyebrow mt-16' }, `Rubric · ${fmtMarks(spec.rubric.reduce((a, c) => a + c.max_marks, 0))} marks`),
    rubricTable(spec),
    chips.length ? h('div', { class: 'chips' }, chips) : null,
    testsTable(spec),
    h('details', { class: 'reference mt-12' },
      h('summary', {}, 'Reference answer'),
      h('pre', { class: 'pre-block', text: spec.reference_answer }),
    ),
    spec.alternative_answers.length
      ? h('details', { class: 'mt-8' },
          h('summary', {}, `Alternative answers (${spec.alternative_answers.length})`),
          ...spec.alternative_answers.map((a) => h('pre', { class: 'pre-block', text: a })),
        )
      : null,
  );
}

// --------------------------------------------------------------- run config
export function renderConfig(ctx) {
  const { state } = ctx;
  const meta = state.meta;
  const qtype = state.item ? state.item.spec.question_type : 'short_answer';
  const familyOpts = meta.families.map((f) => {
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
      state.config.families = meta.families.map((x) => x.id).filter((id) => next.has(id));
    });
    return h('label', { class: `family-opt${applies ? '' : ' disabled'}` },
      cb,
      h('div', {},
        h('strong', {}, f.name),
        h('span', {}, applies ? f.description : 'Only applies to programming items.'),
      ),
    );
  });

  const profileSel = h('select', { 'aria-label': 'Grader profile' },
    meta.grader_profiles.map((p) => h('option', {
      value: p.id,
      selected: p.id === state.config.profile,
      disabled: !p.available,
    }, `${p.name}${p.available ? '' : ' — not set up yet'}`)),
  );
  profileSel.addEventListener('change', () => { state.config.profile = profileSel.value; });

  const tolInput = h('input', {
    type: 'number', min: '0', max: '50', step: '1', value: String(state.config.tolerance),
    'aria-label': 'Score tolerance percent', style: { width: '90px' },
  });
  tolInput.addEventListener('change', () => {
    let n = Math.round(Number(tolInput.value));
    if (Number.isNaN(n)) n = 0;
    n = Math.max(0, Math.min(50, n));
    state.config.tolerance = n;
    tolInput.value = String(n);
  });

  const bgInput = h('input', {
    type: 'checkbox',
    checked: !!state.config.background,
  });
  bgInput.addEventListener('change', () => { state.config.background = bgInput.checked; });
  const bgNote = state.meta && state.meta.background_jobs === false
    ? " — unavailable (the server can't run background jobs right now)"
    : '';

  const selectedProfile = meta.grader_profiles.find((p) => p.id === state.config.profile);
  return h('section', { class: 'card mt-16' },
    h('div', { class: 'spread' },
      h('div', {},
        h('h3', {}, 'Run mutation tests'),
        h('p', { class: 'small muted mt-8' }, 'Pick what to test against, which grader to test, and how much score wiggle room to allow.'),
      ),
      h('button', {
        class: 'btn primary', type: 'button', disabled: state.busy, onClick: ctx.runMutations,
        id: 'run-mutations-button',
      }, state.busy ? 'Running mutations…' : 'Run mutation tests'),
    ),
    state.busy
      ? h('div', { class: 'busy-strip', 'aria-hidden': 'true' }, h('i', {}))
      : null,
    h('div', { class: 'family-grid' }, familyOpts),
    h('div', { class: 'config-row' },
      h('div', { class: 'field' }, h('label', {}, 'Grader under test'), profileSel),
      h('div', { class: 'field' }, h('label', {}, 'Score tolerance (%)'), tolInput),
      selectedProfile ? h('div', { class: 'small muted', style: { flex: '1 1 260px' } }, selectedProfile.description) : null,
    ),
    h('label', { class: 'small muted mt-8', style: { display: 'inline-flex', gap: '6px', alignItems: 'center' } },
      bgInput,
      `Run in background and keep this tab responsive${bgNote}`,
    ),
  );
}

// ------------------------------------------------------------------ history
export function renderHistory(ctx) {
  const { state } = ctx;
  if (!state.runs.length) return null;
  const rows = state.runs.slice().reverse().map((r) =>
    h('li', {}, h('button', {
      class: `run-btn ${state.report && state.report.run_id === r.run_id ? 'active' : ''}`,
      type: 'button',
      onClick: () => ctx.loadRun(r.run_id),
    },
      h('strong', {}, r.run_id),
      h('span', { class: 'muted' }, fmtDate(r.created_at)),
      h('span', { class: 'badge neutral' }, r.grader_profile.replace(/_/g, ' ')),
      h('span', { class: `badge ${r.defects ? 'high' : 'pass'}` }, `${r.defects} defect${r.defects === 1 ? '' : 's'}`),
      h('span', { class: 'muted' }, `v${r.item_version}`),
    )),
  );
  return h('section', { class: 'card mt-16' },
    h('h3', {}, 'Run history'),
    h('p', { class: 'small muted mt-8' }, 'Pick a run to open its report. "Regression" compares a run against the one before it.'),
    h('ul', { class: 'run-list mt-12' }, rows),
  );
}

// --------------------------------------------------------- metrics and audit
function statCard(number, label) {
  return h('div', { class: 'stat' },
    h('div', { class: 'n' }, String(number)),
    h('div', { class: 'l' }, label),
  );
}

function bucketTable(title, buckets) {
  const names = Object.keys(buckets || {});
  if (!names.length) return null;
  const rows = names.map((name) => {
    const b = buckets[name];
    return h('tr', { dataset: { family: name } },
      h('th', { scope: 'row' }, name.replace(/_/g, ' ')),
      h('td', { class: 'num' }, fmtMarks(b.findings)),
      h('td', { class: 'num' }, fmtMarks(b.labelled)),
      h('td', { class: 'num' }, fmtMarks(b.valid_defect)),
      h('td', { class: 'num' }, fmtMarks(b.acceptable_variation)),
      h('td', { class: 'num' }, fmtMarks(b.false_alarm)),
      h('td', { class: 'num' }, b.precision === null ? '—' : pct(b.precision)),
    );
  });
  return h('div', { class: 'mt-16' },
    h('h4', { class: 'section-title' }, title),
    h('div', { class: 'tbl-wrap mt-8' }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {},
        h('th', { scope: 'col' }, 'Name'), h('th', { scope: 'col', class: 'num' }, 'Findings'), h('th', { scope: 'col', class: 'num' }, 'Reviewed'),
        h('th', { scope: 'col', class: 'num' }, 'Valid'), h('th', { scope: 'col', class: 'num' }, 'Acceptable'),
        h('th', { scope: 'col', class: 'num' }, 'False alarm'), h('th', { scope: 'col', class: 'num' }, 'Precision'),
      )),
      h('tbody', {}, rows),
    )),
  );
}

export function renderMetrics(ctx) {
  const m = ctx.state.metrics;
  const root = h('section', { class: 'card' });
  root.appendChild(h('div', { class: 'spread' },
    h('div', {},
      h('div', { class: 'eyebrow' }, 'Faculty review'),
      h('h2', { class: 'item-title' }, 'How often AMTE flags real problems'),
      h('p', { class: 'small muted mt-8' }, "Of the findings you've reviewed, this is the share that turned out to be real grading defects."),
    ),
    h('div', { class: 'row' },
      h('button', { class: 'btn small', type: 'button', onClick: ctx.openMetrics }, 'Refresh'),
      h('button', { class: 'btn small ghost', type: 'button', onClick: ctx.backToItem }, 'Back to assessment'),
    ),
  ));
  if (!m || !m.findings) {
    root.appendChild(h('div', { class: 'callout mt-16' },
      'Nothing here yet. Run mutation tests, then mark each finding as a real defect, acceptable variation, or false alarm — your marks power the metrics above.'));
    return root;
  }
  root.appendChild(h('div', { class: 'summary-cards' },
    statCard(m.findings, 'Findings'),
    statCard(m.labelled, 'Reviewed'),
    statCard(m.unlabelled, 'Unreviewed'),
    statCard(m.valid_defect, 'Valid defects'),
    statCard(m.acceptable_variation, 'Acceptable variation'),
    statCard(m.false_alarm, 'False alarms'),
    statCard(m.precision === null ? '—' : pct(m.precision), 'Precision'),
  ));
  const byFamily = bucketTable('By mutation family', m.by_family);
  if (byFamily) root.appendChild(byFamily);
  const byGrader = bucketTable('By grader profile', m.by_grader);
  if (byGrader) root.appendChild(byGrader);
  return root;
}

export function renderAudit(ctx) {
  const { state } = ctx;
  const cfg = state.config;
  const audit = state.audit;
  const root = h('section', { class: 'card' });
  root.appendChild(h('div', { class: 'spread' },
    h('div', {},
      h('div', { class: 'eyebrow' }, 'Suite audit'),
      h('h2', { class: 'item-title' }, 'Rank assessments by robustness'),
      h('p', { class: 'small muted mt-8' },
        'Tests every assessment with the mutation families and grader you last chose, weakest first. ' +
        'Assessments with no testable cases are listed last.'),
    ),
    h('div', { class: 'row' },
      h('button', {
        class: 'btn primary', type: 'button', disabled: state.auditBusy, onClick: ctx.runAudit,
      }, state.auditBusy ? 'Auditing…' : 'Run suite audit'),
      h('button', { class: 'btn small ghost', type: 'button', onClick: ctx.backToItem }, 'Back to assessment'),
    ),
  ));
  root.appendChild(h('p', { class: 'small muted mt-8' },
    `Profile: ${cfg.profile} · tolerance ±${cfg.tolerance}% · families: ${cfg.families.join(', ') || 'none'}`));
  if (!audit) {
    root.appendChild(h('div', { class: 'callout mt-16' },
      'No audit run yet. Open any assessment, pick its mutation families and grader in "Run mutation tests", then come back here.'));
    return root;
  }
  const t = audit.totals;
  const mean = t.robustness_score === null ? 'n/a' : `${t.robustness_score}%`;
  root.appendChild(h('p', { class: 'small muted mt-12' },
    `Last audit: ${fmtDate(audit.created_at)}. ${t.items} assessments tested (${t.covered_items} had testable cases), ` +
    `${t.cases} mutation cases run — ${t.passed} passed, ${t.defects} found defects, ${t.inconclusive} couldn't be judged. ` +
    `Mean robustness: ${mean}.`));
  const rows = audit.items.map((row, index) => h('tr', { dataset: { itemId: row.item_id } },
    h('td', { class: 'num' }, String(index + 1)),
    h('th', { scope: 'row' }, h('button', {
      class: 'btn small ghost', type: 'button',
      onClick: () => ctx.selectItem(row.item_id, row.run_id),
    }, row.item_id)),
    h('td', {}, row.title),
    h('td', {}, questionTypeLabel(row.question_type)),
    h('td', { class: 'num' }, row.total ? `${row.robustness_score}%` : 'n/a'),
    h('td', { class: 'num' }, String(row.total)),
    h('td', { class: 'num' }, String(row.defects)),
    h('td', {}, row.worst_severity ? severityBadge(row.worst_severity) : '—'),
  ));
  root.appendChild(h('div', { class: 'tbl-wrap mt-12' }, h('table', { class: 'tbl' },
    h('thead', {}, h('tr', {},
      h('th', { scope: 'col', class: 'num' }, '#'), h('th', { scope: 'col' }, 'Assessment'), h('th', { scope: 'col' }, 'Title'), h('th', { scope: 'col' }, 'Type'),
      h('th', { scope: 'col', class: 'num' }, 'Robustness'), h('th', { scope: 'col', class: 'num' }, 'Cases'),
      h('th', { scope: 'col', class: 'num' }, 'Defects'), h('th', { scope: 'col' }, 'Worst severity'),
    )),
    h('tbody', {}, rows),
  )));
  return root;
}
