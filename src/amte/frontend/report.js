// Report view. Renders one mutation run as a staged story:
//   01 Outcome  → did the grader hold up? (the verdict leads)
//   02 Evidence → baseline strip, six headline numbers, per-family table
//   03 Review   → what to do next, then issues grouped + ordered for the reviewer
//   04 Test log → how every case ran (raw detail)
//   05 Last run → what changed since the previous run
// Sequencing follows GSAP's timeline model (beats placed at offsets, "each"
// staggers on siblings, once-only scroll triggers, power-out eases) rebuilt on
// the native WAAPI helpers in js/motion.js. Zero dependencies; transform and
// opacity only; a no-op under prefers-reduced-motion; nothing is pre-hidden.

import { api, h, fmtDate, fmtMarks, pct, severityBadge, verdictBadge, familyLabel } from './ui.js';
import { countUp, enterStagger, playEnter, animateBars } from './js/motion.js';

// GSAP default ease is quad.out; the story uses a power-style out curve.
const STORY_EASE = 'cubic-bezier(0.16, 1, 0.3, 1)';
const SEVERITY_RANK = { critical: 0, high: 1, medium: 2, low: 3 };
const STATUS_TEXT = {
  resolved: 'Fixed', persisting: 'Still present', new: 'New since last run',
  added: 'Added', removed: 'Removed', inconclusive: 'Couldn’t judge',
};
const STATUS_TONE = {
  resolved: 'green', persisting: 'red', new: 'yellow', added: 'yellow', removed: 'neutral', inconclusive: 'neutral',
};

function num(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function prefersReduced() {
  try {
    return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch (_) {
    return false;
  }
}

function rise(el, delay, duration) {
  playEnter(el, [
    { opacity: 0, transform: 'translateY(10px)' },
    { opacity: 1, transform: 'translateY(0)' },
  ], { duration, delay, easing: STORY_EASE, fill: 'backwards' });
}

// --- Story sequencing -------------------------------------------------------
// Every narrative beat is a [data-beat] block; its headline carries
// [data-beat-head] and its sibling units carry [data-reveal]. Beats already in
// view play on a shared timeline cursor (position offsets, capped); beats below
// the fold wait for a once-only IntersectionObserver trigger so the story
// unfolds as the reviewer scrolls. Content is never hidden up front: only
// WAAPI's `fill: 'backwards'` masks an element while its own delay runs.
function revealBeat(beat, base) {
  if (beat.hasAttribute('data-beat-head')) rise(beat, base, 300);
  const heads = beat.querySelectorAll('[data-beat-head]');
  Array.prototype.forEach.call(heads, (el) => rise(el, base, 300));
  const units = beat.querySelectorAll('[data-reveal]');
  Array.prototype.forEach.call(units, (el, i) => {
    rise(el, base + 40 + Math.min(i * 45, 280), 260);
  });
}

function revealStory(root, animate) {
  if (!animate || prefersReduced()) return;
  if (typeof window === 'undefined' || typeof window.requestAnimationFrame !== 'function') return;
  const run = () => {
    if (!root || !root.isConnected) return;
    if (prefersReduced()) return;
    const vh = window.innerHeight || 800;
    const beats = Array.prototype.slice.call(root.querySelectorAll('[data-beat]'));
    const observer = typeof window.IntersectionObserver === 'function'
      ? new window.IntersectionObserver((entries) => {
          entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            observer.unobserve(entry.target);
            if (entry.target.isConnected) revealBeat(entry.target, 0);
          });
        }, { threshold: 0.05, rootMargin: '0px 0px -6% 0px' })
      : null;
    let cursor = 0;
    beats.forEach((beat) => {
      const rect = beat.getBoundingClientRect();
      const inView = rect.top < vh * 0.9 && rect.bottom > 0;
      if (inView) {
        revealBeat(beat, cursor);
        cursor = Math.min(cursor + 60, 320);
      } else if (observer) {
        observer.observe(beat);
      }
    });
  };
  window.requestAnimationFrame(() => window.requestAnimationFrame(run));
}

// --- Building blocks --------------------------------------------------------

function kicker(text) {
  return h('p', { class: 'eyebrow' }, text);
}

function stat(value, label, sub, suffix, animate, tone) {
  const number = h('div', { class: 'n' }, `${value}${suffix || ''}`);
  if (animate !== false) countUp(number, value, { suffix: suffix || '' });
  return h('div', { class: `stat${tone ? ` ${tone}` : ''}`, 'data-reveal': '' },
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
      h('div', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: { width: pct(base.normalized) } })),
      h('span', { class: 'num' }, `${fmtMarks(base.total)}/${fmtMarks(max)}`),
    ),
    h('div', { class: 'bar-row' },
      h('span', {}, 'Mutated answer'),
      h('div', { class: 'bar mut', 'aria-hidden': 'true' }, h('i', { style: { width: pct(mut.normalized) } })),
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

function renderEvidence(ev, diff, motionOn) {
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
  // Opening the evidence is a second beat: rows cascade in and score bars grow.
  const details = h('details', {
    class: 'evidence',
    onToggle: (event) => {
      const el = event.currentTarget;
      if (!motionOn || !el || !el.open) return;
      enterStagger(body, { y: 6, dur: 180, stagger: 30, cap: 180 });
      animateBars(body);
    },
  },
    h('summary', {}, 'Show the evidence'),
    body,
  );
  return details;
}

function renderFinding(f, handlers, caseResult, ordinal, total, motionOn) {
  const onLabel = handlers && typeof handlers.onLabel === 'function' ? handlers.onLabel : null;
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
        'data-finding-id': f.id,
        'data-finding-label': value,
        'aria-pressed': f.label === value ? 'true' : 'false',
        onClick: () => {
          if (onLabel && f.id !== undefined) onLabel(f.id, value, noteInput.value);
        },
      }, text)),
    f.label ? h('span', { class: `label-badge ${f.label}` }, `You marked this: ${String(f.label).replace('_', ' ')}`) : null,
  );
  const card = h('article', { class: `finding sev-${f.severity || 'none'}`, 'data-reveal': '' },
    h('div', { class: 'finding-head' },
      severityBadge(f.severity),
      h('h5', {}, f.title),
      h('span', { class: 'finding-index small muted', title: `Issue ${ordinal} of ${total}` }, `#${ordinal}`),
    ),
    h('dl', { class: 'kv' },
      h('dt', {}, 'What was expected'), h('dd', {}, f.expected),
      h('dt', {}, 'What happened'), h('dd', {}, f.observed),
      h('dt', {}, 'Why it matters'), h('dd', {}, f.explanation),
      h('dt', {}, 'What to do'), h('dd', {}, f.recommended_action),
    ),
    renderEvidence(f.evidence, caseResult && caseResult.diff ? caseResult.diff : null, motionOn),
    h('div', { class: 'label-controls' },
      h('div', { class: 'small muted label-controls-title' }, 'Real problem, acceptable variation, or false alarm — pick one.'),
      noteInput,
      labelRow,
    ),
    h('details', { class: 'tech-details' },
      h('summary', {}, 'Technical details'),
      h('p', { class: 'small muted' },
        `Mutation: ${caseResult ? caseResult.signature : '—'} · Family: ${f.family || 'unknown'} · Issue ${ordinal} of ${total}`),
    ),
  );
  return card;
}

function mutationLabel(c) {
  const op = (c.operator || '').replace(/_/g, ' ');
  return c.target ? `${op} on ${c.target.replace(/_/g, ' ')}` : op || '—';
}

function outcomeSentence(c) {
  const o = (c && c.outcome) || {};
  const title = o.title || (c && c.title) || 'This case';
  if (o.verdict === 'pass') {
    return o.observed ? `${title}. ${o.observed}` : `${title}. It held up.`;
  }
  if (o.verdict === 'defect') {
    return o.observed ? `${title}. ${o.observed}` : title;
  }
  return o.observed ? `${title}. ${o.observed}` : `${title}. Could not be judged.`;
}

// --- Chapters ---------------------------------------------------------------

function renderReportHead(report, graderLabel) {
  const toler = fmtTol(report.config && report.config.score_tolerance);
  return h('header', { class: 'report-head' },
    h('div', {},
      kicker('Run report'),
      h('h3', {}, `Report · ${report.run_id || '—'}`),
      h('p', { class: 'report-meta' },
        `${fmtDate(report.created_at)} · grader: ${graderLabel} · ` +
        `tolerance ${toler === null ? 'not set' : `±${toler}`} · assessment v${report.item_version === undefined ? '—' : report.item_version}`),
    ),
    h('div', { class: 'row' },
      h('a', { class: 'btn small ghost', href: `/api/runs/${report.run_id}/export?format=csv`, download: `${report.run_id}.csv` }, 'Export CSV'),
      h('a', { class: 'btn small ghost', href: `/api/runs/${report.run_id}/export?format=json`, download: `${report.run_id}.json` }, 'Export JSON'),
    ),
  );
}

function renderToc(hasRegression, nFindings, nCases) {
  const links = [
    ['report-outcome', 'Outcome', ''],
    ['report-evidence', 'Evidence', ''],
    ['report-issues', 'Review', String(nFindings)],
    ['report-cases', 'Test log', String(nCases)],
    hasRegression ? ['report-regression', 'Last run', ''] : null,
  ].filter(Boolean);
  return h('nav', { class: 'report-toc', 'aria-label': 'Report contents', 'data-reveal': '' },
    links.map(([id, label, count]) => h('a', { class: 'report-toc-link', href: `#${id}` },
      h('span', {}, label),
      count ? h('span', { class: 'report-toc-count', 'aria-hidden': 'true' }, count) : null,
    )),
  );
}

function verdictHero(total, defects, inconclusive, casesLength) {
  const hasRun = total > 0 || casesLength > 0;
  if (!hasRun) {
    return h('div', { class: 'empty-state compact' },
      h('p', { class: 'empty-glyph', 'aria-hidden': 'true' }, '∅'),
      h('h4', { class: 'verdict-title', id: 'report-outcome-title' }, 'No cases ran'),
      h('p', { class: 'small muted mt-8' }, 'This run produced no cases. Check the run configuration, or try a different mutation selection.'),
    );
  }
  if (!defects && !inconclusive) {
    return h('div', { class: 'verdict ok' },
      h('div', { class: 'verdict-icon', 'aria-hidden': 'true' }, '✓'),
      h('div', {},
        h('h4', { class: 'verdict-title', id: 'report-outcome-title' },
          `The grader held up against ${plural(total, 'mutation')} — none found a grading gap.`),
        h('p', { class: 'small muted mt-8' }, 'Run the grader against your own assessment regularly, especially after edits.'),
      ),
    );
  }
  if (defects) {
    return h('div', { class: 'verdict danger' },
      h('div', { class: 'verdict-icon', 'aria-hidden': 'true' }, '!'),
      h('div', {},
        h('h4', { class: 'verdict-title', id: 'report-outcome-title' },
          `This run found ${plural(defects, 'grading defect')}${inconclusive ? ` plus ${plural(inconclusive, 'inconclusive case')}` : ''}.`),
        h('p', { class: 'small muted mt-8' }, 'Work through the list below; mark each as a real problem, acceptable variation, or false alarm.'),
      ),
    );
  }
  return h('div', { class: 'verdict warn' },
    h('div', { class: 'verdict-icon', 'aria-hidden': 'true' }, '?'),
    h('div', {},
      h('h4', { class: 'verdict-title', id: 'report-outcome-title' },
        `${plural(total, 'case')} ran; ${plural(inconclusive, 'case')} couldn't be judged — ` +
        `${inconclusive === 1 ? 'it' : 'they'} may hide a defect or be noise.`),
      h('p', { class: 'small muted mt-8' }, 'Read the inconclusive rows in the test log before deciding whether the grader or the case needs work.'),
    ),
  );
}

function nextStepsBlock(report, s, reviewed, findingsCount) {
  const defects = num(s.defects);
  const inconclusive = num(s.inconclusive);
  const hasRun = num(s.total) > 0 || (report.cases || []).length > 0;
  const steps = [];
  if (!hasRun) {
    steps.push(['No cases executed. Adjust the run configuration — mutation families, grader profile, or mutation selection — then run again.', null]);
  } else if (defects > 0 || findingsCount > 0) {
    steps.push([
      `Work through the ${plural(findingsCount, 'issue')} under “Issues found” below: open the evidence, then mark each one as a real problem, acceptable variation, or false alarm.`,
      { href: '#report-issues', label: 'Jump to issues' },
    ]);
    if (reviewed > 0) {
      const remaining = Math.max(0, findingsCount - reviewed);
      steps.push([
        remaining > 0
          ? `You have labelled ${reviewed} of ${findingsCount} findings — ${remaining} still need a decision.`
          : `All ${findingsCount} findings have a decision.`,
        null,
      ]);
    }
    if (inconclusive > 0) {
      steps.push([
        `${plural(inconclusive, 'case')} could not be judged. Read ${inconclusive === 1 ? 'that row' : 'those rows'} in the test log — ${inconclusive === 1 ? 'it' : 'they'} may hide a defect or be noise.`,
        { href: '#report-cases', label: 'Jump to test log' },
      ]);
    }
    steps.push([`After you edit the assessment, run again — this report becomes the baseline for the next comparison.`, null]);
  } else {
    steps.push(['Nothing to label — every mutation in this run was caught by the grader.', null]);
    steps.push(['Re-run after editing the assessment, or try a different grader profile to probe further.', null]);
    steps.push(['Export CSV or JSON above to keep a record of this run.', null]);
  }
  return h('div', { class: 'next-steps', 'data-reveal': '' },
    kicker('What to do next'),
    h('ol', { class: 'next-steps-list' },
      steps.map(([text, link]) => h('li', {},
        h('span', {}, text),
        link ? h('a', { class: 'next-steps-link', href: link.href }, link.label) : null,
      )),
    ),
  );
}

function familyBreakdown(byFamily) {
  const names = Object.keys(byFamily || {});
  if (!names.length) return null;
  const numOr = (v) => num(v);
  const rows = names.map((name) => {
    const c = byFamily[name] || {};
    return h('tr', {},
      h('th', { scope: 'row' }, name.replace(/_/g, ' ')),
      h('td', { class: 'num' }, String(numOr(c.total))),
      h('td', { class: 'num' }, String(numOr(c.passed))),
      h('td', { class: 'num' }, String(numOr(c.defects))),
      h('td', { class: 'num' }, String(numOr(c.inconclusive))),
      h('td', { class: 'num' }, `${numOr(c.score)}%`),
    );
  });
  const totalDefects = names.reduce((sum, name) => sum + num((byFamily[name] || {}).defects), 0);
  const worst = names
    .filter((name) => num((byFamily[name] || {}).defects) > 0)
    .sort((a, b) => num(byFamily[b].defects) - num(byFamily[a].defects))[0];
  const lead = worst
    ? `Where the defects cluster: ${worst.replace(/_/g, ' ')} accounts for ${num(byFamily[worst].defects)} of ${plural(totalDefects, 'defect')}.`
    : 'No family produced a defect in this run.';
  return h('div', { class: 'mt-16', 'data-reveal': '' },
    h('h4', { class: 'section-title' }, 'By mutation family'),
    h('p', { class: 'small muted mt-8' }, lead),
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

function renderRegression(reg) {
  const s = reg.summary || {};
  const notable = (reg.items || []).filter((i) => i && i.status !== 'still_passing');
  const cells = ['resolved', 'persisting', 'new', 'added', 'removed', 'inconclusive']
    .filter((k) => s[k])
    .map((k) => h('div', { class: `reg-cell ${STATUS_TONE[k] || 'neutral'}`, 'data-reveal': '' },
      h('div', { class: 'n' }, String(s[k])), h('div', { class: 'l' }, STATUS_TEXT[k] || k)));
  return h('section', { class: 'report-chapter', id: 'report-regression', 'data-beat': 'regression', 'aria-labelledby': 'report-regression-title' },
    h('div', { 'data-beat-head': '' },
      kicker('Chapter 05 · Against last run'),
      h('h4', { class: 'section-title', id: 'report-regression-title' }, 'Compared with your previous run'),
      h('p', { class: 'small mt-8' },
        `Previous run (${fmtDate(reg.base_created_at)}) vs this one. ` +
        (reg.item_version_changed ? 'Your assessment was edited since then.' : reg.config_changed ? 'Your run configuration changed since then.' : 'Same assessment, same configuration.')),
      h('p', { class: 'small muted' }, `Runs ${reg.base_run_id} → ${reg.candidate_run_id}`),
    ),
    h('div', { class: 'reg-grid mt-8' },
      cells.length ? cells : h('div', { class: 'reg-cell', 'data-reveal': '' }, h('div', { class: 'l' }, 'No changes between the two runs')),
    ),
    notable.length
      ? h('ul', { class: 'reg-list', 'data-reveal': '' },
          notable.map((i) => h('li', {},
            h('span', { class: `badge ${i.status === 'resolved' || i.status === 'still_passing' ? 'pass' : i.status === 'new' || i.status === 'persisting' ? 'high' : 'neutral'}` }, STATUS_TEXT[i.status] || i.status),
            h('span', {}, i.title),
            i.candidate_severity || i.base_severity ? h('span', { class: 'muted small' }, `${i.base_severity || '—'} → ${i.candidate_severity || '—'}`) : null,
          )))
      : null,
  );
}

function renderCases(cases) {
  const rows = cases.map((c) => {
    const o = (c && c.outcome) || {};
    return h('tr', {},
      h('th', { scope: 'row' }, c.title || '—'),
      h('td', {}, verdictBadge(o.verdict)),
      h('td', {}, mutationLabel(c)),
      h('td', {}, outcomeSentence(c)),
      h('td', {}, c.diff
        ? h('details', {}, h('summary', {}, 'Show the change'), diffBlock(c.diff))
        : h('span', { class: 'muted' }, '—')),
    );
  });
  return h('section', { class: 'report-chapter', id: 'report-cases', 'data-beat': 'cases', 'aria-labelledby': 'report-cases-title' },
    h('div', { 'data-beat-head': '' },
      kicker('Chapter 04 · Test log'),
      h('h4', { class: 'section-title', id: 'report-cases-title' }, `How each test ran (${cases.length})`),
      h('p', { class: 'small muted mt-8' },
        cases.length
          ? 'Every case that executed, in run order — the raw detail behind the issues above. Open “Show the change” to see the mutated answer.'
          : 'No cases were executed in this run.'),
    ),
    h('div', { class: 'tbl-wrap mt-8', 'data-reveal': '' }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {},
        h('th', { scope: 'col' }, 'Case'), h('th', { scope: 'col' }, 'Result'), h('th', { scope: 'col' }, 'Mutation'),
        h('th', { scope: 'col' }, 'What happened'), h('th', { scope: 'col' }, 'Diff'),
      )),
      h('tbody', {}, rows),
    )),
  );
}

// ------------------------------------------------------------------- report

export function renderReport(report, regression, meta, handlers) {
  // In-place updates (for example labelling a finding) pass animate: false so
  // counters, bars and reveals settle instantly instead of replaying on every click.
  const animate = !handlers || handlers.animate !== false;
  const rpt = report || {};
  const s = rpt.summary || {};
  const sev = s.by_severity || {};
  const labels = s.labels || {};
  const cases = (Array.isArray(rpt.cases) ? rpt.cases : []).filter(Boolean);
  const findings = (Array.isArray(rpt.findings) ? rpt.findings : []).filter(Boolean);
  const config = rpt.config || {};
  const grader = rpt.grader || {};
  const metaSafe = meta || {};

  const total = num(s.total);
  const passed = num(s.passed);
  const defects = num(s.defects);
  const inconclusive = num(s.inconclusive);
  const robustness = s.robustness_score === undefined || s.robustness_score === null ? 0 : s.robustness_score;
  const reviewed = num(labels.valid_defect) + num(labels.acceptable_variation) + num(labels.false_alarm);

  const sevChips = ['critical', 'high', 'medium', 'low'].filter((k) => sev[k]).map((k) => severityBadge(`${k} ${sev[k]}`));
  const labelChips = [
    labels.valid_defect ? h('span', { class: 'badge teal' }, `valid ${labels.valid_defect}`) : null,
    labels.acceptable_variation ? h('span', { class: 'badge medium' }, `acceptable ${labels.acceptable_variation}`) : null,
    labels.false_alarm ? h('span', { class: 'badge critical' }, `false alarm ${labels.false_alarm}`) : null,
  ].filter(Boolean);

  const profile = String(config.grader_profile || '');
  const graderName = String(grader.name || 'grader');
  const graderLabel = !profile || graderName.toLowerCase().includes(profile.toLowerCase())
    ? graderName
    : `${graderName} (${profile})`;

  const casesById = {};
  for (const c of cases) {
    if (c && c.id !== undefined) casesById[c.id] = c;
  }

  const root = h('section', { class: 'report card mt-16', 'data-report': '' });

  // --- Header beat: identity, exports, and a map of the story ---------------
  root.appendChild(h('div', { class: 'report-top', 'data-beat': 'header' },
    h('div', { 'data-beat-head': '' }, renderReportHead(rpt, graderLabel)),
    renderToc(!!regression, findings.length, cases.length),
  ));

  // --- Chapter 01 · Outcome --------------------------------------------------
  root.appendChild(h('section', { class: 'report-chapter', id: 'report-outcome', 'data-beat': 'outcome', 'aria-labelledby': 'report-outcome-title' },
    h('div', { 'data-beat-head': '' },
      kicker('Chapter 01 · Outcome'),
      verdictHero(total, defects, inconclusive, cases.length),
    ),
  ));

  // --- Chapter 02 · Evidence -------------------------------------------------
  const b = rpt.baseline || {};
  const evidence = h('section', { class: 'report-chapter', id: 'report-evidence', 'data-beat': 'evidence', 'aria-labelledby': 'report-evidence-title' },
    h('div', { 'data-beat-head': '' },
      kicker('Chapter 02 · Evidence'),
      h('h4', { class: 'section-title', id: 'report-evidence-title' }, 'What the numbers say'),
      h('p', { class: 'small muted mt-8' }, 'The baseline answer, six headline numbers, and where the cases landed.'),
    ),
  );
  if (rpt.baseline) {
    evidence.appendChild(h('div', { class: 'baseline-strip', 'data-reveal': '' },
      h('strong', {}, 'Baseline (reference answer)'),
      h('span', {}, `${fmtMarks(b.total)} / ${fmtMarks(b.max_total)} (${pct(b.normalized)})`),
      h('span', { class: `badge ${b.passed ? 'pass' : 'high'}` }, b.passed ? 'above pass threshold' : 'below pass threshold'),
    ));
  }
  if (rpt.baseline_warning) {
    evidence.appendChild(h('div', { class: 'callout warn mt-12', 'data-reveal': '' }, rpt.baseline_warning));
  }
  evidence.appendChild(h('div', { class: 'summary-cards' },
    stat(total, 'Tests executed', null, '', animate, 'amber'),
    stat(passed, 'Passed', null, '', animate, 'green'),
    stat(defects, 'Defects', sevChips, '', animate, defects > 0 ? 'red' : ''),
    stat(inconclusive, 'Inconclusive', null, '', animate, inconclusive > 0 ? 'yellow' : ''),
    stat(robustness, 'Robustness score', 'passed / total', '%', animate, defects > 0 ? 'yellow' : 'green'),
    stat(reviewed, 'Reviewed findings', labelChips, '', animate, 'teal'),
  ));
  const byFamily = familyBreakdown(s.by_family);
  if (byFamily) evidence.appendChild(byFamily);
  root.appendChild(evidence);

  // --- Chapter 03 · Review ---------------------------------------------------
  const review = h('section', { class: 'report-chapter', id: 'report-issues', 'data-beat': 'issues', 'aria-labelledby': 'report-issues-title' },
    h('div', { 'data-beat-head': '' },
      kicker('Chapter 03 · Review'),
      h('h4', { class: 'section-title', id: 'report-issues-title' }, findings.length ? `Issues found (${findings.length})` : 'No issues found'),
      h('p', { class: 'small muted mt-8' }, findings.length
        ? 'Grouped by mutation family and ordered by severity — the costliest grading gaps first. Each card holds what was expected, what happened, and the evidence.'
        : 'Nothing in this run needs a human decision.'),
    ),
  );
  review.appendChild(nextStepsBlock(rpt, s, reviewed, findings.length));
  if (!findings.length) {
    review.appendChild(h('div', { class: 'callout mt-12', 'data-reveal': '' },
      `No issues detected in this run (${cases.length} cases executed). Try a different grader profile or inspect the full case list below.`));
  } else {
    const groups = new Map();
    for (const f of findings) {
      const family = (f && f.family) || 'other';
      if (!groups.has(family)) groups.set(family, []);
      groups.get(family).push(f);
    }
    const ordered = Array.from(groups.entries()).map(([family, items]) => ({
      family,
      items: items.slice().sort((x, y) => {
        const rx = SEVERITY_RANK[x && x.severity];
        const ry = SEVERITY_RANK[y && y.severity];
        return (rx === undefined ? 4 : rx) - (ry === undefined ? 4 : ry);
      }),
    })).sort((x, y) => {
      const rx = SEVERITY_RANK[x.items[0] && x.items[0].severity];
      const ry = SEVERITY_RANK[y.items[0] && y.items[0].severity];
      return (rx === undefined ? 4 : rx) - (ry === undefined ? 4 : ry) || String(x.family).localeCompare(String(y.family));
    });
    let ordinal = 0;
    for (const group of ordered) {
      const familyTitle = familyLabel(metaSafe, group.family) || String(group.family).replace(/_/g, ' ');
      const worst = group.items[0] && group.items[0].severity;
      review.appendChild(h('h5', { class: 'finding-group', 'data-reveal': '' },
        h('span', {}, `${familyTitle} (${group.items.length})`),
        worst ? h('span', { class: 'count' }, worst) : null,
      ));
      for (const f of group.items) {
        ordinal += 1;
        review.appendChild(renderFinding(f, handlers, casesById[f.case_id], ordinal, findings.length, animate));
      }
    }
  }
  root.appendChild(review);

  // --- Chapter 04 · Test log -------------------------------------------------
  root.appendChild(renderCases(cases));

  // --- Chapter 05 · Against last run -----------------------------------------
  if (regression) root.appendChild(renderRegression(regression));

  // --- Closing beat ----------------------------------------------------------
  root.appendChild(h('footer', { class: 'report-end', 'data-beat': 'closing', 'data-beat-head': '' },
    h('p', { class: 'small muted' },
      `End of report · run ${rpt.run_id || '—'} · ${plural(cases.length, 'case')} executed · ${plural(defects, 'defect')} found`),
  ));

  revealStory(root, animate);
  return root;
}

export { familyLabel };
