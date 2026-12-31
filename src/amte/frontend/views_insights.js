// Metrics and audit views: the faculty review dashboard and the suite audit
// ranking. Text is rendered through h(), which writes via textContent.

import { h, fmtDate, fmtMarks, pct, questionTypeLabel, severityBadge } from './ui.js';
import { countUp } from './js/motion.js';

let idSeq = 0;
const nextId = (prefix) => `${prefix}-${++idSeq}`;
const statusMark = (kind) => h('span', { 'data-status-mark': kind, 'aria-hidden': 'true' });
// --------------------------------------------------------- metrics and audit
function statCard(number, label, tone) {
  const valueEl = h('div', { class: 'n' });
  if (typeof number === 'number' && Number.isFinite(number)) {
    countUp(valueEl, number, { duration: 560 });
  } else {
    const match = /^(-?\d+)(\D.*)?$/.exec(String(number));
    if (match) countUp(valueEl, Number(match[1]), { suffix: match[2] || '', duration: 560 });
    else valueEl.textContent = String(number);
  }
  return h('div', { class: `stat${tone ? ' ' + tone : ''}` }, valueEl, h('div', { class: 'l' }, label));
}

const asCount = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : 0);

function bucketTable(title, buckets, firstCol) {
  const names = Object.keys(buckets || {});
  if (!names.length) return null;
  const titleId = nextId('bucket-title');
  const rows = names.map((name) => {
    const b = buckets[name] || {};
    const precision = b.precision === null || b.precision === undefined ? '—' : pct(b.precision);
    return h('tr', { dataset: { family: name } },
      h('th', { scope: 'row' }, name.replace(/_/g, ' ')),
      h('td', { class: 'num' }, fmtMarks(b.findings)),
      h('td', { class: 'num' }, fmtMarks(b.labelled)),
      h('td', { class: 'num' }, fmtMarks(b.valid_defect)),
      h('td', { class: 'num' }, fmtMarks(b.acceptable_variation)),
      h('td', { class: 'num' }, fmtMarks(b.false_alarm)),
      h('td', { class: 'num' }, precision),
    );
  });
  return h('div', {},
    h('h4', { class: 'section-title', id: titleId }, title),
    h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl', 'aria-labelledby': titleId },
      h('thead', {}, h('tr', {},
        h('th', { scope: 'col' }, firstCol || 'Name'), h('th', { scope: 'col', class: 'num' }, 'Findings'),
        h('th', { scope: 'col', class: 'num' }, 'Reviewed'), h('th', { scope: 'col', class: 'num' }, 'Valid'),
        h('th', { scope: 'col', class: 'num' }, 'Acceptable'), h('th', { scope: 'col', class: 'num' }, 'False alarm'),
        h('th', { scope: 'col', class: 'num' }, 'Precision'))),
      h('tbody', {}, rows))),
  );
}

export function renderMetrics(ctx) {
  const m = ctx.state.metrics;
  const titleId = nextId('metrics-title');
  const root = h('section', { class: 'card', 'aria-labelledby': titleId });
  root.appendChild(h('div', { class: 'spread' },
    h('div', {},
      h('div', { class: 'eyebrow' }, 'Faculty review'),
      h('h2', { class: 'item-title', id: titleId }, 'How often AMTE flags real problems'),
      h('p', { class: 'small muted mt-8' }, "Of the findings you've reviewed, this is the share that turned out to be real grading defects.")),
    h('div', { class: 'row' },
      h('button', { class: 'btn small', type: 'button', onClick: ctx.openMetrics }, 'Refresh'),
      h('button', { class: 'btn small ghost', type: 'button', onClick: ctx.backToItem }, 'Back to assessment'))));
  if (!m || !m.findings) {
    root.appendChild(h('div', { class: 'empty-state compact mt-16' }, h('p', {},
      statusMark('empty'),
      ' No findings to measure yet. Run mutation tests, then mark each finding as a real defect, acceptable variation, or false alarm — those marks become the numbers on this page.')));
    return root;
  }
  root.appendChild(h('div', { class: 'summary-cards' },
    statCard(m.precision === null || m.precision === undefined ? '—' : pct(m.precision), 'Precision', 'amber hero'),
    statCard(asCount(m.findings), 'Findings', 'amber'),
    statCard(asCount(m.labelled), 'Reviewed', 'teal'),
    statCard(asCount(m.unlabelled), 'Unreviewed', ''),
    statCard(asCount(m.valid_defect), 'Valid defects', 'green'),
    statCard(asCount(m.acceptable_variation), 'Acceptable variation', 'yellow'),
    statCard(asCount(m.false_alarm), 'False alarms', 'red')));
  const byFamily = bucketTable('By mutation family', m.by_family, 'Family');
  if (byFamily) root.appendChild(byFamily);
  const byGrader = bucketTable('By grader profile', m.by_grader, 'Grader profile');
  if (byGrader) root.appendChild(byGrader);
  return root;
}

export function renderAudit(ctx) {
  const { state } = ctx;
  const cfg = state.config;
  const audit = state.audit;
  const busy = !!state.auditBusy;
  const titleId = nextId('audit-title');
  const root = h('section', {
    class: 'card',
    'aria-labelledby': titleId,
    'aria-busy': busy ? 'true' : null,
  });
  root.appendChild(h('div', { class: 'spread' },
    h('div', {},
      h('div', { class: 'eyebrow' }, 'Suite audit'),
      h('h2', { class: 'item-title', id: titleId }, 'Rank assessments by robustness'),
      h('p', { class: 'small muted mt-8' },
        'Tests every assessment with the mutation families and grader you last chose, weakest first. ' +
        'Assessments with no testable cases are listed last.')),
    h('div', { class: 'row' },
      h('button', {
        class: 'btn primary',
        type: 'button', disabled: busy, onClick: ctx.runAudit,
      }, busy ? [statusMark('busy'), 'Auditing…'] : 'Run suite audit'),
      h('button', { class: 'btn small ghost', type: 'button', onClick: ctx.backToItem }, 'Back to assessment'))));
  root.appendChild(h('p', { class: 'small muted mt-8' },
    `Profile: ${cfg.profile} · tolerance ±${cfg.tolerance}% · families: ${cfg.families.join(', ') || 'none'}`));

  if (!audit) {
    const note = busy
      ? [statusMark('busy'), ' Auditing every assessment. Each one runs the full mutation suite, so this can take a while — results will appear here when it finishes.']
      : [statusMark('empty'), ' No audit run yet. Open any assessment, pick its mutation families and grader in "Run mutation tests", then come back here.'];
    root.appendChild(h('div', { class: 'empty-state compact mt-16' }, h('p', {}, note)));
    return root;
  }
  if (busy) root.appendChild(h('div', { class: 'busy-strip', 'aria-hidden': 'true' }, h('i', {})));

  const t = audit.totals || {};
  const mean = t.robustness_score === null || t.robustness_score === undefined
    ? 'n/a'
    : `${t.robustness_score}%`;
  root.appendChild(h('p', { class: 'audit-meta' }, `Last audit ${fmtDate(audit.created_at)}`));
  root.appendChild(h('div', { class: 'summary-cards' },
    statCard(mean, 'Mean robustness', 'amber hero'),
    statCard(asCount(t.items), 'Assessments tested', ''),
    statCard(asCount(t.covered_items), 'Had testable cases', 'teal'),
    statCard(asCount(t.cases), 'Mutation cases', 'amber'),
    statCard(asCount(t.passed), 'Passed', 'green'),
    statCard(asCount(t.defects), 'Defects found', 'red'),
    statCard(asCount(t.inconclusive), "Couldn't judge", 'yellow')));

  const items = Array.isArray(audit.items) ? audit.items : [];
  if (!items.length) {
    root.appendChild(h('div', { class: 'empty-state compact mt-16' },
      h('p', {}, statusMark('empty'), ' The audit finished but no assessments were available to rank.'),
    ));
    return root;
  }
  const tableId = nextId('audit-table');
  const rows = items.map((row, index) => h('tr', { dataset: { itemId: row.item_id } },
    h('td', { class: 'num' }, String(index + 1)),
    h('th', { scope: 'row' }, h('button', {
      class: 'btn small ghost', type: 'button',
      onClick: () => ctx.selectItem(row.item_id, row.run_id),
    }, row.item_id)),
    h('td', {}, row.title, index === 0 && row.total ? [' ', h('span', { class: 'badge accent' }, 'Weakest')] : null),
    h('td', {}, questionTypeLabel(row.question_type)),
    h('td', { class: 'num' }, row.total ? `${row.robustness_score}%` : 'n/a'),
    h('td', { class: 'num' }, String(row.total)),
    h('td', { class: 'num' }, String(row.defects)),
    h('td', {}, row.worst_severity ? severityBadge(row.worst_severity) : '—'),
  ));
  root.appendChild(h('div', { class: 'section-head' },
    h('h3', { class: 'section-title', id: tableId }, 'Ranking'),
    h('span', { class: 'section-meta' }, 'Weakest first')));
  root.appendChild(h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl', 'aria-labelledby': tableId },
    h('thead', {}, h('tr', {},
      h('th', { scope: 'col', class: 'num' }, '#'), h('th', { scope: 'col' }, 'Assessment'),
      h('th', { scope: 'col' }, 'Title'), h('th', { scope: 'col' }, 'Type'),
      h('th', { scope: 'col', class: 'num' }, 'Robustness'), h('th', { scope: 'col', class: 'num' }, 'Cases'),
      h('th', { scope: 'col', class: 'num' }, 'Defects'), h('th', { scope: 'col' }, 'Worst severity'))),
    h('tbody', {}, rows))));
  return root;
}
