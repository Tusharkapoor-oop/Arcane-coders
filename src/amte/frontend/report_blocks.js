// Report building blocks: small presentational helpers shared by the report
// chapters (stat cards, score bars, diff blocks, evidence details, finding cards).
// Values are inserted through h(), which writes text via textContent; countUp and
// enterStagger animate transform/opacity only.

import { h, fmtMarks, pct, severityBadge } from './ui.js';
import { animateBars, countUp, enterStagger } from './js/motion.js';

export const SEVERITY_RANK = { critical: 0, high: 1, medium: 2, low: 3 };
export const STATUS_TEXT = {
  resolved: 'Fixed', persisting: 'Still present', new: 'New since last run',
  added: 'Added', removed: 'Removed', inconclusive: 'Couldn’t judge',
};
export const STATUS_TONE = {
  resolved: 'green', persisting: 'red', new: 'yellow', added: 'yellow', removed: 'neutral', inconclusive: 'neutral',
};

export function num(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

// --- Building blocks --------------------------------------------------------

export function kicker(text) {
  return h('p', { class: 'eyebrow' }, text);
}

export function stat(value, label, sub, suffix, animate, tone) {
  const number = h('div', { class: 'n' }, `${value}${suffix || ''}`);
  if (animate !== false) countUp(number, value, { suffix: suffix || '' });
  return h('div', { class: `stat${tone ? ` ${tone}` : ''}`, 'data-reveal': '' },
    number,
    h('div', { class: 'l' }, label),
    sub ? h('div', { class: 'sub' }, sub) : null,
  );
}

export function plural(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

export function fmtTol(tol) {
  const n = Number(tol) * 100;
  if (!Number.isFinite(n) || n === 0) return null;
  return `${Number(n.toFixed(2))}%`;
}

export function scoreBars(ev) {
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

export function diffBlock(diffText) {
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

export function renderEvidence(ev, diff, motionOn) {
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

export function renderFinding(f, handlers, caseResult, ordinal, total, motionOn) {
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

export function mutationLabel(c) {
  const op = (c.operator || '').replace(/_/g, ' ');
  return c.target ? `${op} on ${c.target.replace(/_/g, ' ')}` : op || '—';
}

export function outcomeSentence(c) {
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
