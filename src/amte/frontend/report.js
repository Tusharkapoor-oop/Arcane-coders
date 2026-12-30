import { api, h, fmtDate, fmtMarks, pct, severityBadge, verdictBadge, familyLabel } from './ui.js';
import { countUp } from './js/motion.js';

function stat(value, label, sub, suffix, animate) {
  const number = h('div', { class: 'n' }, `${value}${suffix || ''}`);
  if (animate !== false) countUp(number, value, { suffix: suffix || '' });
  return h('div', { class: 'stat' },
    number,
    h('div', { class: 'l' }, label),
    sub ? h('div', { class: 'sub' }, sub) : null,
  );
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

function fmtTol(tol) {
  const n = Number(tol) * 100;
  if (!Number.isFinite(n) || n === 0) return null;
  return `${Number(n.toFixed(2))}%`;
}

function scoreBars(ev) {
  const base = ev.baseline;
  const mut = ev.mutated;
  const max = base.max_total || 1;
  const tol = ev.tolerance !== undefined ? fmtTol(ev.tolerance) : fmtTol(0);
  const outcome = base.passed && !mut.passed
    ? 'The reference answer passed; the mutated one failed.'
    : mut.passed && !base.passed
      ? 'The reference answer failed; the mutated one passed — the case is unreliable, not the assessment.'
      : null;
  return h('div', { class: 'evidence-body' },
    h('div', { class: 'bar-row' },
      h('span', {}, 'Reference answer'),
      h('div', { class: 'bar' }, h('i', { style: { width: pct(base.normalized) } })),
      h('span', { class: 'num' }, `${fmtMarks(base.total)}/${fmtMarks(max)}`),
    ),
    h('div', { class: 'bar-row' },
      h('span', {}, 'Mutated answer'),
      h('div', { class: 'bar mut' }, h('i', { style: { width: pct(mut.normalized) } })),
      h('span', { class: 'num' }, `${fmtMarks(mut.total)}/${fmtMarks(max)}`),
    ),
    h('p', { class: 'small muted' }, tol === null
      ? 'No tolerance set — any score change counts as a defect.'
      : `Score moved ${ev.delta >= 0 ? '+' : ''}${fmtMarks(ev.delta)} marks (pct of total), tolerance ±${tol}.`,
    ),
    outcome ? h('p', { class: 'small' }, outcome) : null,
    ev.changed_criteria && ev.changed_criteria.length
      ? h('div', { class: 'small' }, 'Changed criteria: ' + ev.changed_criteria
          .map((c) => `${c.criterion_id} ${fmtMarks(c.baseline)}→${fmtMarks(c.mutated)}`).join(', '))
      : null,
  );
}

function diffBlock(diffText) {
  const pre = h('pre', { class: 'diff' });
  for (const line of String(diffText || '').split('\n')) {
    if (line.startsWith('+++') || line.startsWith('---')) continue;
    let cls = '';
    if (line.startsWith('@@')) cls = 'hunk';
    else if (line.startsWith('+')) cls = 'add';
    else if (line.startsWith('-')) cls = 'del';
    pre.appendChild(h('span', { class: cls }, line + '\n'));
  }
  return pre;
}

function renderEvidence(ev, diff) {
  const body = h('div', { class: 'evidence-body' });
  if (ev && ev.baseline && ev.mutated) body.appendChild(scoreBars(ev));
  if (diff) {
    body.appendChild(h('div', { class: 'small muted' }, 'What changed in the answer:'));
    body.appendChild(diffBlock(diff));
  }
  if (ev && ev.mutated_question) {
    body.appendChild(h('div', { class: 'small muted' }, 'Mutated question:'));
    body.appendChild(h('pre', { class: 'pre-block', text: ev.mutated_question }));
  }
  if (ev && ev.injection_snippet) {
    body.appendChild(h('div', { class: 'small muted' }, `Embedded instruction: ${ev.injection_snippet}`));
  }
  if (ev && Array.isArray(ev.missing_signals) && ev.missing_signals.length) {
    body.appendChild(h('ul', { class: 'small' },
      ev.missing_signals.map((m) => h('li', {}, `${m.criterion_id} (${fmtMarks(m.max_marks)} marks) — signal "${m.signal}" no longer stated`)),
    ));
  }
  if (ev && ev.edge_inputs) {
    const rows = ev.edge_inputs.map((e) => {
      const res = (ev.reference_results || []).find((r) => r.name === e.name);
      return h('tr', {},
        h('td', {}, e.name),
        h('td', {}, h('code', { text: JSON.stringify(e.input) })),
        h('td', {}, res ? (res.ok ? `ok → ${JSON.stringify(res.output)}` : `failed: ${res.error}`) : 'already declared'),
      );
    });
    if (rows.length) {
      body.appendChild(h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' },
        h('thead', {}, h('tr', {},
          h('th', { scope: 'col' }, 'Edge input'),
          h('th', { scope: 'col' }, 'Value'),
          h('th', { scope: 'col' }, 'Reference solution'),
        )),
        h('tbody', {}, rows),
      )));
    }
    if (ev.coverage) {
      body.appendChild(h('p', { class: 'small muted' },
        `What your tests cover: ${(ev.coverage.declared_tags || []).join(', ') || 'none'}`));
      body.appendChild(h('p', { class: 'small muted' },
        `What was tested against: ${(ev.coverage.pool_tags || []).join(', ') || 'none'}`));
      const gaps = ev.coverage.gap || [];
      body.appendChild(h('p', { class: 'small muted' },
        gaps.length
          ? `Untested: ${gaps.join(', ')} — consider adding a test.`
          : 'Untested: none.'));
    }
  }
  if (!body.childNodes.length && ev) {
    body.appendChild(h('p', { class: 'small muted' }, 'Detailed evidence for this case isn’t available.'));
  }
  return h('details', { class: 'evidence' },
    h('summary', {}, 'Show the evidence'),
    body,
  );
}

function renderFinding(f, handlers, caseResult) {
  const noteInput = h('input', {
    class: 'note', type: 'text', maxlength: 1000,
    placeholder: 'Reviewer note (optional)', value: f.label_note || '',
    'aria-label': 'Reviewer note',
  });
  const options = [
    ['valid_defect', 'Valid defect'],
    ['acceptable_variation', 'Acceptable variation'],
    ['false_alarm', 'False alarm'],
  ];
  const labelRow = h('div', { class: 'row' },
    options.map(([value, text]) =>
      h('button', {
        class: `btn small option ${f.label === value ? 'active' : ''}`,
        type: 'button',
        dataset: { findingId: f.id, findingLabel: value },
        onClick: () => handlers.onLabel(f.id, value, noteInput.value),
      }, text)),
    f.label ? h('span', { class: `label-badge ${f.label}` }, `You marked this: ${f.label.replace('_', ' ')}`) : null,
  );
  const card = h('article', { class: `finding sev-${f.severity}` },
    h('div', { class: 'finding-head' },
      severityBadge(f.severity),
      h('h5', {}, f.title),
    ),
    h('dl', { class: 'kv' },
      h('dt', {}, 'What was expected'), h('dd', {}, f.expected),
      h('dt', {}, 'What happened'), h('dd', {}, f.observed),
      h('dt', {}, 'Why it matters'), h('dd', {}, f.explanation),
      h('dt', {}, 'What to do'), h('dd', {}, f.recommended_action),
    ),
    renderEvidence(f.evidence, caseResult && caseResult.diff ? caseResult.diff : null),
    h('div', { class: 'label-controls' },
      h('div', { class: 'small muted' }, 'Real problem, acceptable variation, or false alarm — pick one.'),
      noteInput,
      labelRow,
    ),
    h('details', { class: 'tech-details' },
      h('summary', {}, 'Technical details'),
      h('p', { class: 'small muted' },
        `Mutation: ${caseResult ? caseResult.signature : '—'} · Family: ${f.family || 'unknown'}`),
    ),
  );
  return card;
}

function renderRegression(reg) {
  const s = reg.summary || {};
  const notable = (reg.items || []).filter((i) => i.status !== 'still_passing');
  const statusText = {
    resolved: 'Fixed', persisting: 'Still present', new: 'New since last run',
    added: 'Added', removed: 'Removed', inconclusive: 'Couldn’t judge',
  };
  const cells = ['resolved', 'persisting', 'new', 'added', 'removed', 'inconclusive']
    .filter((k) => s[k])
    .map((k) => h('div', { class: 'reg-cell' }, h('div', { class: 'n' }, String(s[k])), h('div', { class: 'l' }, statusText[k] || k)));
  return h('div', { class: 'mt-16' },
    h('h4', { class: 'section-title' }, 'Compared with your previous run'),
    h('p', { class: 'small' },
      `Previous run (${fmtDate(reg.base_created_at)}) vs this one. ` +
      (reg.item_version_changed ? 'Your assessment was edited since then.' : reg.config_changed ? 'Your run configuration changed since then.' : 'Same assessment, same configuration.')),
    h('p', { class: 'small muted' },
      `Runs ${reg.base_run_id} → ${reg.candidate_run_id}`),
    h('div', { class: 'reg-grid mt-8' },
      cells.length ? cells : h('div', { class: 'reg-cell' }, h('div', { class: 'l' }, 'No changes between the two runs')),
    ),
    notable.length
      ? h('ul', { class: 'reg-list' },
          notable.map((i) => h('li', {},
            h('span', { class: `badge ${i.status === 'resolved' || i.status === 'still_passing' ? 'pass' : i.status === 'new' || i.status === 'persisting' ? 'high' : 'neutral'}` }, statusText[i.status] || i.status),
            h('span', {}, i.title),
            i.candidate_severity || i.base_severity ? h('span', { class: 'muted small' }, `${i.base_severity || '—'} → ${i.candidate_severity || '—'}`) : null,
          )))
      : null,
  );
}

function verdictBanner(report) {
  const s = report.summary || {};
  const total = Number(s.total) || 0;
  const defects = Number(s.defects) || 0;
  const inconclusive = Number(s.inconclusive) || 0;
  const hasRun = total > 0 || (report.cases || []).length > 0;
  if (!hasRun) {
    return h('div', { class: 'empty-state mt-12' },
      h('p', {}, 'This run produced no cases. Check the run configuration, or try a different mutation selection.'));
  }
  if (!defects && !inconclusive) {
    return h('div', { class: 'callout mt-12' },
      `The grader held up against ${plural(total, 'mutation')} — none found a grading gap.`,
      h('p', { class: 'small muted mt-8' }, 'Run the grader against your own assessment regularly, especially after edits.'));
  }
  if (defects) {
    return h('div', { class: 'callout warn mt-12' },
      h('p', {}, `This run found ${plural(defects, 'grading defect')}${inconclusive ? ` plus ${plural(inconclusive, 'inconclusive case')}` : ''}.`),
      h('p', { class: 'small muted mt-8' }, 'Work through the list below; mark each as a real problem, acceptable variation, or false alarm.'));
  }
  return h('div', { class: 'callout warn mt-12' },
    h('p', {},
      `${plural(total, 'case')} ran; ${defects ? `${plural(defects, 'defect')} found. ` : ''}` +
      `${plural(inconclusive, 'case')} couldn't be judged — ${inconclusive === 1 ? 'it' : 'they'} may hide a defect or be noise.`),
  );
}

function mutationLabel(c) {
  const op = (c.operator || '').replace(/_/g, ' ');
  return c.target ? `${op} on ${c.target.replace(/_/g, ' ')}` : op || '—';
}

function outcomeSentence(c) {
  const o = c.outcome || {};
  if (o.verdict === 'pass') {
    return o.observed ? `${o.title}. ${o.observed}` : `${o.title}. It held up.`;
  }
  if (o.verdict === 'defect') {
    return o.observed ? `${o.title}. ${o.observed}` : o.title;
  }
  return o.observed ? `${o.title}. ${o.observed}` : `${o.title}. Could not be judged.`;
}

function renderCases(cases) {
  const rows = cases.map((c) => h('tr', {},
    h('th', { scope: 'row' }, c.title),
    h('td', {}, verdictBadge(c.outcome.verdict)),
    h('td', {}, mutationLabel(c)),
    h('td', {}, outcomeSentence(c)),
    h('td', {}, c.diff
      ? h('details', {}, h('summary', {}, 'Show the change'), diffBlock(c.diff))
      : h('span', { class: 'muted' }, '—')),
  ));
  return h('div', { class: 'mt-16' },
    h('h4', { class: 'section-title' }, `How each test ran (${cases.length})`),
    h('div', { class: 'tbl-wrap mt-8' }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {},
        h('th', { scope: 'col' }, 'Case'), h('th', { scope: 'col' }, 'Result'), h('th', { scope: 'col' }, 'Mutation'),
        h('th', { scope: 'col' }, 'What happened'), h('th', { scope: 'col' }, 'Diff'),
      )),
      h('tbody', {}, rows),
    )),
  );
}

function familyBreakdown(byFamily) {
  const names = Object.keys(byFamily || {});
  if (!names.length) return null;
  const rows = names.map((name) => {
    const c = byFamily[name];
    return h('tr', {},
      h('th', { scope: 'row' }, name.replace(/_/g, ' ')),
      h('td', { class: 'num' }, String(c.total)),
      h('td', { class: 'num' }, String(c.passed)),
      h('td', { class: 'num' }, String(c.defects)),
      h('td', { class: 'num' }, String(c.inconclusive)),
      h('td', { class: 'num' }, `${c.score}%`),
    );
  });
  return h('div', { class: 'mt-16' },
    h('h4', { class: 'section-title' }, 'By mutation family'),
    h('div', { class: 'tbl-wrap mt-8' }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {},
        h('th', { scope: 'col' }, 'Family'), h('th', { scope: 'col', class: 'num' }, 'Cases'), h('th', { scope: 'col', class: 'num' }, 'Passed'),
        h('th', { scope: 'col', class: 'num' }, 'Defects'), h('th', { scope: 'col', class: 'num' }, 'Inconclusive'),
        h('th', { scope: 'col', class: 'num' }, 'Score'),
      )),
      h('tbody', {}, rows),
    )),
  );
}

export function renderReport(report, regression, meta, handlers) {
  // In-place updates (for example labelling a finding) pass animate: false so
  // counters and bars settle instantly instead of replaying on every click.
  const animate = !handlers || handlers.animate !== false;
  const s = report.summary;
  const sev = s.by_severity || {};
  const labels = s.labels || {};
  const reviewed = (labels.valid_defect || 0) + (labels.acceptable_variation || 0) + (labels.false_alarm || 0);
  const sevChips = ['critical', 'high', 'medium', 'low'].filter((k) => sev[k]).map((k) => severityBadge(`${k} ${sev[k]}`));
  const labelChips = [
    labels.valid_defect ? h('span', { class: 'badge teal' }, `valid ${labels.valid_defect}`) : null,
    labels.acceptable_variation ? h('span', { class: 'badge medium' }, `acceptable ${labels.acceptable_variation}`) : null,
    labels.false_alarm ? h('span', { class: 'badge critical' }, `false alarm ${labels.false_alarm}`) : null,
  ].filter(Boolean);
  const profile = report.config.grader_profile;
  const graderLabel = String(report.grader.name || '').toLowerCase().includes(profile.toLowerCase())
    ? report.grader.name
    : `${report.grader.name} (${profile})`;
  const casesById = {};
  for (const c of report.cases) casesById[c.id] = c;
  const root = h('section', { class: 'report card mt-16' });
  root.appendChild(h('div', { class: 'report-head' },
    h('div', {},
      h('h3', {}, `Report · ${report.run_id}`),
      h('p', { class: 'small muted' },
        `${fmtDate(report.created_at)} · grader: ${graderLabel} · ` +
        `tolerance ±${fmtTol(report.config.score_tolerance)} · assessment v${report.item_version}`),
    ),
    h('div', { class: 'row' },
      h('a', { class: 'btn small ghost', href: `/api/runs/${report.run_id}/export?format=csv`, download: `${report.run_id}.csv` }, 'Export CSV'),
      h('a', { class: 'btn small ghost', href: `/api/runs/${report.run_id}/export?format=json`, download: `${report.run_id}.json` }, 'Export JSON'),
    ),
  ));

  const b = report.baseline;
  root.appendChild(h('div', { class: 'baseline-strip' },
    h('strong', {}, 'Baseline (reference answer)'),
    h('span', {}, `${fmtMarks(b.total)} / ${fmtMarks(b.max_total)} (${pct(b.normalized)})`),
    h('span', { class: `badge ${b.passed ? 'pass' : 'high'}` }, b.passed ? 'above pass threshold' : 'below pass threshold'),
  ));
  if (report.baseline_warning) {
    root.appendChild(h('div', { class: 'callout warn mt-12' }, report.baseline_warning));
  }
  root.appendChild(verdictBanner(report));

  root.appendChild(h('div', { class: 'summary-cards' },
    stat(s.total, 'Tests executed', null, '', animate),
    stat(s.passed, 'Passed', null, '', animate),
    stat(s.defects, 'Defects', sevChips, '', animate),
    stat(s.inconclusive, 'Inconclusive', null, '', animate),
    stat(s.robustness_score === undefined ? 0 : s.robustness_score, 'Robustness score', 'passed / total', '%', animate),
    stat(reviewed, 'Reviewed findings', labelChips, '', animate),
  ));
  const byFamily = familyBreakdown(s.by_family);
  if (byFamily) root.appendChild(byFamily);

  root.appendChild(h('h4', { class: 'section-title' }, report.findings.length ? `Issues found (${report.findings.length})` : 'No issues found'));
  if (!report.findings.length) {
    root.appendChild(h('div', { class: 'callout' },
      `No issues detected in this run (${report.cases.length} cases executed). Try a different grader profile or inspect the full case list below.`));
  } else {
    const groups = new Map();
    for (const f of report.findings) {
      const family = f.family || 'other';
      if (!groups.has(family)) groups.set(family, []);
      groups.get(family).push(f);
    }
    for (const [family, items] of groups) {
      const familyTitle = familyLabel(meta, family) || family.replace(/_/g, ' ');
      root.appendChild(h('h5', { class: 'mt-16' }, `${familyTitle} (${items.length})`));
      for (const f of items) root.appendChild(renderFinding(f, handlers, casesById[f.case_id]));
    }
  }

  if (regression) root.appendChild(renderRegression(regression));
  root.appendChild(renderCases(report.cases));
  return root;
}

export { familyLabel };
