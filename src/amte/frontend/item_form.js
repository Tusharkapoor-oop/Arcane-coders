// Assessment create/edit modal. Dynamic text is written with textContent.
import { h, openModal, closeModal, toast } from './ui.js';
import { buildSpecFromForm } from './logic.js';

const ID_PATTERN = /^[a-z0-9][a-z0-9_-]{1,63}$/;
const FN_PATTERN = /^[A-Za-z_][A-Za-z0-9_]{0,60}$/;
const CRITERION_ID_PATTERN = /^[A-Za-z0-9_-]{1,40}$/;
const EVALUATIONS = ['concepts', 'tests', 'forbidden_pattern'];
const MAX_JSON_LIST = 40;
const MAX_ALT_ANSWERS = 10;

let fieldSeq = 0;

function nextId(prefix) {
  fieldSeq += 1;
  return `${prefix}-${fieldSeq}`;
}

function lineCountProblem(text) {
  const rawLines = String(text || '').split(/\r?\n/);
  const kept = [];
  rawLines.forEach((line, index) => {
    const value = line.trim();
    if (value) kept.push({ value, lineNo: index + 1 });
  });
  if (kept.length > 20) return `Use at most 20 lines — this has ${kept.length}.`;
  const longOne = kept.find((entry) => entry.value.length > 300);
  if (longOne) return `Line ${longOne.lineNo} is longer than 300 characters. Shorten it or split it into two lines.`;
  return '';
}

function rubricProblem(raw, programming) {
  const text = String(raw || '').trim();
  if (!text) return 'Enter at least one rubric criterion as a JSON list.';
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    return `Not valid JSON: ${err.message}. Check the quotes, commas and brackets.`;
  }
  if (!Array.isArray(parsed)) return 'The rubric must be a JSON list — wrap the criteria in [ ] square brackets.';
  if (!parsed.length) return 'Add at least one criterion to the rubric.';
  if (parsed.length > MAX_JSON_LIST) return `A rubric can hold at most ${MAX_JSON_LIST} criteria.`;
  const seen = new Set();
  let hasTestsCriterion = false;
  for (let i = 0; i < parsed.length; i += 1) {
    const c = parsed[i];
    const at = `Criterion ${i + 1}`;
    if (!c || typeof c !== 'object' || Array.isArray(c)) {
      return `${at} must be a JSON object in { } braces.`;
    }
    if (typeof c.id !== 'string' || !CRITERION_ID_PATTERN.test(c.id)) {
      return `${at} needs an "id" of 1–40 letters, digits, hyphens or underscores.`;
    }
    if (seen.has(c.id)) return `${at} reuses the id "${c.id}". Give every criterion its own id.`;
    seen.add(c.id);
    if (typeof c.name !== 'string' || !c.name.trim()) return `${at} ("${c.id}") needs a "name".`;
    if (c.name.length > 160) return `${at} ("${c.id}") has a name longer than 160 characters.`;
    if (c.description !== undefined && (typeof c.description !== 'string' || c.description.length > 1000)) {
      return `${at} ("${c.id}") has a "description" that isn’t text under 1,000 characters.`;
    }
    if (typeof c.max_marks !== 'number' || !Number.isFinite(c.max_marks) || c.max_marks <= 0 || c.max_marks > 1000) {
      return `${at} ("${c.id}") needs "max_marks" as a number above 0 and up to 1000.`;
    }
    const evaluation = c.evaluation === undefined ? 'concepts' : c.evaluation;
    if (!EVALUATIONS.includes(evaluation)) {
      return `${at} ("${c.id}") has an unknown "evaluation". Use "concepts", "tests" or "forbidden_pattern".`;
    }
    if (evaluation === 'concepts') {
      const groups = c.concept_groups;
      if (!Array.isArray(groups) || !groups.length) {
        return `${at} ("${c.id}") is marked with "concepts", so it needs a non-empty "concept_groups" list.`;
      }
      for (const group of groups) {
        if (!Array.isArray(group) || !group.length || group.some((t) => typeof t !== 'string' || !t.trim())) {
          return `${at} ("${c.id}") has an empty or invalid entry in "concept_groups". Each group is a list of alternative terms to look for.`;
        }
      }
    }
    if (evaluation === 'forbidden_pattern') {
      if (!programming) return `${at} ("${c.id}") uses "forbidden_pattern", which only works for programming items.`;
      if (!Array.isArray(c.forbidden_patterns) || !c.forbidden_patterns.length || c.forbidden_patterns.some((t) => typeof t !== 'string' || !t.trim())) {
        return `${at} ("${c.id}") needs "forbidden_patterns" as a non-empty list of strings.`;
      }
    }
    if (evaluation === 'tests') {
      if (!programming) return `${at} ("${c.id}") uses "tests" marking, which only works for programming items.`;
      hasTestsCriterion = true;
    }
    if (c.question_signals !== undefined) {
      if (!Array.isArray(c.question_signals) || c.question_signals.some((t) => typeof t !== 'string' || !t.trim())) {
        return `${at} ("${c.id}") has "question_signals" that isn’t a list of non-empty strings.`;
      }
    }
  }
  if (programming && !hasTestsCriterion) {
    return 'Programming items need at least one rubric criterion with "evaluation": "tests".';
  }
  return '';
}

function hasProgramCode(raw, functionName) {
  const text = String(raw || '');
  const fenced = text.match(/```[^\n]*\r?\n([\s\S]*?)```/);
  if (fenced && fenced[1].trim()) return true;
  const fn = String(functionName || '').trim();
  const safe = fn.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  if (safe && new RegExp(`\\bdef\\s+${safe}\\b`).test(text)) return true;
  return /^(def|class|import|from)\s/m.test(text.trim());
}

function alternativesProblem(raw) {
  const text = String(raw || '').trim();
  if (!text) return '';
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    return `Not valid JSON: ${err.message}. Write each answer in quotes, separated by commas inside [ ].`;
  }
  if (!Array.isArray(parsed)) {
    return 'Alternative answers must be a JSON list of strings, like ["first answer", "second answer"].';
  }
  if (parsed.length > MAX_ALT_ANSWERS) return `List at most ${MAX_ALT_ANSWERS} alternative answers.`;
  for (let i = 0; i < parsed.length; i += 1) {
    const value = parsed[i];
    if (typeof value !== 'string') return `Alternative answer ${i + 1} must be text in quotes.`;
    if (!value.trim()) return `Alternative answer ${i + 1} is empty. Remove it or write the answer.`;
    if (value.length > 40000) return `Alternative answer ${i + 1} is longer than 40,000 characters.`;
  }
  return '';
}

function testsProblem(raw, programming) {
  if (!programming) return '';
  const text = String(raw || '').trim();
  if (!text) return 'Add at least one example test case for this programming item.';
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    return `Not valid JSON: ${err.message}. Check the quotes, commas and brackets.`;
  }
  if (!Array.isArray(parsed)) {
    return 'Example test cases must be a JSON list, like [{"name": "basic case", "input": [3, 1, 2], "expected": [1, 2, 3]}].';
  }
  if (!parsed.length) return 'Add at least one example test case for this programming item.';
  if (parsed.length > MAX_JSON_LIST) return `List at most ${MAX_JSON_LIST} example test cases.`;
  for (let i = 0; i < parsed.length; i += 1) {
    const t = parsed[i];
    const at = `Test case ${i + 1}`;
    if (!t || typeof t !== 'object' || Array.isArray(t)) return `${at} must be a JSON object with "input" and "expected".`;
    if (!Object.prototype.hasOwnProperty.call(t, 'input')) return `${at} needs an "input" value.`;
    if (!Object.prototype.hasOwnProperty.call(t, 'expected')) return `${at} needs an "expected" value.`;
    if (t.name !== undefined && (typeof t.name !== 'string' || t.name.length > 80)) {
      return `${at} has a "name" that isn’t text under 80 characters.`;
    }
  }
  return '';
}

function inputPatternProblem(value, test, message) {
  const text = String(value || '').trim();
  if (!text) return '';
  return test.test(text) ? '' : message;
}

export function openItemModal(ctx, existing) {
  const s = existing ? existing.spec : null;
  const defaultRubric = JSON.stringify([
    { id: 'c_main', name: 'Main concept', description: '', max_marks: 6, evaluation: 'concepts', concept_groups: [['main concept']], question_signals: [] },
  ], null, 2);

  const titleIn = h('input', {
    type: 'text',
    value: s ? s.title : '',
    placeholder: 'e.g. Quicksort average-case complexity',
    maxlength: '200',
    autofocus: '',
  });
  const typeSel = h('select', {},
    h('option', { value: 'short_answer', selected: !s || s.question_type === 'short_answer' }, 'Short answer'),
    h('option', { value: 'programming', selected: !!s && s.question_type === 'programming' }, 'Programming'),
  );
  const fnIn = h('input', { type: 'text', value: s && s.function_name ? s.function_name : '', placeholder: 'e.g. sort_numbers', maxlength: '61' });
  const compIn = h('input', {
    type: 'text',
    value: s ? s.intended_competency : '',
    placeholder: 'e.g. Explain average-case and worst-case quicksort complexity',
    maxlength: '500',
  });
  const bloomIn = h('input', { type: 'text', value: s && s.bloom_level ? s.bloom_level : '', placeholder: 'e.g. Analyze', maxlength: '60' });
  const questionIn = h('textarea', {
    rows: '4',
    value: s ? s.question_text : '',
    placeholder: 'Write the question exactly as a student will see it.',
  });
  const refIn = h('textarea', {
    class: 'code',
    value: s ? s.reference_answer : '',
    placeholder: 'Paste a full-credit model answer. For code, wrap it in a ``` fenced block.',
  });
  const constraintsIn = h('textarea', {
    rows: '3',
    value: s ? (s.constraints || []).join('\n') : '',
    placeholder: 'One per line, e.g.\nmust state the worst-case complexity',
  });
  const signalsIn = h('textarea', {
    rows: '3',
    value: s ? (s.competency_signals || []).join('\n') : '',
    placeholder: 'One per line, e.g.\nExplain\ncomplexity',
  });
  const methodsIn = h('textarea', {
    rows: '3',
    value: s ? (s.acceptable_alternative_methods || []).join('\n') : '',
    placeholder: 'One per line, e.g.\nRecurrence-tree explanation\nMaster theorem',
  });
  const altsIn = h('textarea', {
    class: 'code',
    value: s ? JSON.stringify(s.alternative_answers || [], null, 2) : '[]',
    placeholder: '[\n  "A full-credit answer phrased another way"\n]',
  });
  const testsIn = h('textarea', {
    class: 'code',
    value: s ? JSON.stringify(s.tests || [], null, 2) : '[]',
    placeholder: '[\n  { "name": "basic case", "input": [3, 1, 2], "expected": [1, 2, 3] }\n]',
  });
  const rubricIn = h('textarea', { class: 'code', value: s ? JSON.stringify(s.rubric, null, 2) : defaultRubric });
  const idIn = existing ? null : h('input', { type: 'text', value: '', placeholder: 'e.g. quicksort-complexity', maxlength: '64' });

  const errorBox = h('div', { class: 'form-error', role: 'alert', style: { display: 'none' } });
  const saveLabel = existing ? 'Save as new version' : 'Create assessment';
  const saveBtn = h('button', { class: 'btn primary', type: 'button' }, saveLabel);
  const cancelBtn = h('button', { class: 'btn ghost', type: 'button', onClick: closeModal }, 'Cancel');
  const closeBtn = h('button', { class: 'btn small ghost', type: 'button', 'aria-label': 'Close dialog', onClick: closeModal }, 'Close');

  const entries = [];

  function field(options) {
    const input = options.input;
    if (!input.id) input.id = nextId('item-field');
    const helpId = options.help ? nextId('item-help') : '';
    const errId = nextId('item-err');
    if (options.required) {
      input.setAttribute('required', '');
      input.setAttribute('aria-required', 'true');
    }
    const describedBy = [helpId, errId].filter(Boolean).join(' ');
    input.setAttribute('aria-describedby', describedBy);
    const errEl = h('p', { class: 'field-error', id: errId, hidden: true, style: { display: 'none' } });
    const wrap = h('div', { class: `field${options.full ? ' full' : ''}` },
      h('label', { for: input.id },
        options.label,
        options.required ? h('span', { class: 'req', 'aria-hidden': 'true' }, ' *') : null,
      ),
      input,
      options.help ? h('p', { class: 'field-help', id: helpId, text: options.help }) : null,
      errEl,
    );
    const entry = { input, wrap, errEl, name: options.label };
    entries.push(entry);
    input.addEventListener('input', () => clearFieldError(entry));
    // Editing any field clears the stale error summary so it never contradicts the form.
    input.addEventListener('input', hideSummary);
    return entry;
  }

  function setFieldError(entry, message) {
    entry.errEl.textContent = message;
    entry.errEl.hidden = false;
    entry.errEl.style.display = '';
    entry.wrap.classList.add('has-error');
    entry.input.setAttribute('aria-invalid', 'true');
  }

  function clearFieldError(entry) {
    if (!entry) return;
    entry.errEl.textContent = '';
    entry.errEl.hidden = true;
    entry.errEl.style.display = 'none';
    entry.wrap.classList.remove('has-error');
    entry.input.removeAttribute('aria-invalid');
  }

  function hideSummary() {
    errorBox.style.display = 'none';
    errorBox.textContent = '';
  }

  function showSummary(message) {
    errorBox.textContent = message;
    errorBox.style.display = 'block';
  }

  function focusInput(input) {
    if (!input) return;
    try {
      input.focus({ preventScroll: false });
    } catch (err) {
      input.focus();
    }
  }

  const fTitle = field({
    label: 'Title',
    input: titleIn,
    required: true,
    help: 'Short name for the assessment list.',
  });
  const fType = field({
    label: 'Question type',
    input: typeSel,
    help: 'Programming items add a function name, example test cases and at least one "tests" rubric criterion; short answers are marked against the rubric alone.',
  });
  const fId = idIn ? field({
    label: 'Assessment ID (optional)',
    input: idIn,
    help: 'Leave blank to let AMTE generate one. Use 2–64 lowercase letters, digits, hyphens or underscores, starting with a letter or digit. It can’t be changed later.',
  }) : null;
  const fComp = field({
    label: 'Intended competency',
    input: compIn,
    required: true,
    full: true,
    help: 'What a strong answer should demonstrate. The grader compares answers against this.',
  });
  const fBloom = field({
    label: 'Bloom level (optional)',
    input: bloomIn,
    help: 'Optional difficulty tag, such as Remember, Understand, Apply, Analyze, Evaluate or Create.',
  });
  const fQuestion = field({
    label: 'Question text',
    input: questionIn,
    required: true,
    full: true,
    help: 'Include everything a student needs to answer, including any wording the rubric looks for.',
  });
  const fRef = field({
    label: 'Reference answer',
    input: refIn,
    required: true,
    full: true,
    help: 'The full-credit model answer that AMTE mutates and marks other answers against. For programming items, include the implementation in a fenced code block.',
  });
  const fRubric = field({
    label: 'Grading rubric (JSON)',
    input: rubricIn,
    required: true,
    full: true,
    help: 'A JSON list of criteria. Each needs id, name, max_marks and evaluation ("concepts", "tests" or "forbidden_pattern"). "concepts" needs concept_groups (lists of alternative terms to look for); "forbidden_pattern" needs forbidden_patterns. Programming items need at least one "tests" criterion.',
  });
  const fConstraints = field({
    label: 'Constraints',
    input: constraintsIn,
    help: 'Rules a full-credit answer must follow, one per line (up to 20).',
  });
  const fSignals = field({
    label: 'Competency signals',
    input: signalsIn,
    help: 'Words or phrases the question text should contain, one per line. AMTE flags any signal your question never mentions.',
  });
  const fMethods = field({
    label: 'Acceptable alternative methods',
    input: methodsIn,
    full: true,
    help: 'Other valid approaches that should earn full credit, one per line.',
  });
  const fAlts = field({
    label: 'Alternative answers (JSON)',
    input: altsIn,
    full: true,
    help: 'A JSON list of full-credit answers phrased differently from the reference. Leave as [] if there are none.',
  });
  const fFn = field({
    label: 'Function name',
    input: fnIn,
    required: true,
    help: 'The function tests call and AMTE pulls out of the reference answer. Letters, digits and underscores; can’t start with a digit.',
  });
  const fTests = field({
    label: 'Example test cases (JSON)',
    input: testsIn,
    required: true,
    full: true,
    help: 'A JSON list of {"name", "input", "expected"} checks run against the reference answer. At least one is required for programming items.',
  });

  const programSection = h('p', { class: 'form-section', text: 'Programming details' });

  function isProgramming() {
    return typeSel.value === 'programming';
  }

  function syncType() {
    const prog = isProgramming();
    for (const part of [programSection, fFn.wrap, fTests.wrap]) {
      part.hidden = !prog;
      part.style.display = prog ? '' : 'none';
    }
    if (!prog) {
      clearFieldError(fFn);
      clearFieldError(fTests);
    }
  }
  typeSel.addEventListener('change', syncType);
  syncType();

  function validate() {
    for (const entry of entries) clearFieldError(entry);
    const problems = [];
    const fail = (entry, msg) => problems.push({ entry, msg });

    if (!titleIn.value.trim()) fail(fTitle, 'Enter a title.');
    else if (titleIn.value.trim().length > 200) fail(fTitle, 'Keep the title to 200 characters or fewer.');

    if (fId) {
      const idMsg = inputPatternProblem(idIn.value, ID_PATTERN, 'Use 2–64 lowercase letters, digits, hyphens or underscores, starting with a letter or digit.');
      if (idMsg) fail(fId, idMsg);
    }

    if (!compIn.value.trim()) fail(fComp, 'Describe what a strong answer should demonstrate.');

    if (!questionIn.value.trim()) fail(fQuestion, 'Enter the question text students will see.');
    if (!refIn.value.trim()) fail(fRef, 'Enter a full-credit reference answer.');
    else if (isProgramming() && !hasProgramCode(refIn.value, fnIn.value)) {
      fail(fRef, 'Add the implementation as a fenced code block, like ```python … ```, so AMTE can pull out the function.');
    }

    const rubricMsg = rubricProblem(rubricIn.value, isProgramming());
    if (rubricMsg) fail(fRubric, rubricMsg);

    const constraintMsg = lineCountProblem(constraintsIn.value);
    if (constraintMsg) fail(fConstraints, constraintMsg);
    const signalMsg = lineCountProblem(signalsIn.value);
    if (signalMsg) fail(fSignals, signalMsg);
    const methodMsg = lineCountProblem(methodsIn.value);
    if (methodMsg) fail(fMethods, methodMsg);

    const altMsg = alternativesProblem(altsIn.value);
    if (altMsg) fail(fAlts, altMsg);

    if (isProgramming()) {
      const fnValue = fnIn.value.trim();
      if (!fnValue) fail(fFn, 'Programming items need a function name.');
      else {
        const fnMsg = inputPatternProblem(fnValue, FN_PATTERN, 'Use letters, digits and underscores only, and don’t start with a digit.');
        if (fnMsg) fail(fFn, fnMsg);
      }
      const testMsg = testsProblem(testsIn.value, true);
      if (testMsg) fail(fTests, testMsg);
    }
    return problems;
  }

  function applyServerErrors(message) {
    const lines = String(message || '').split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    let first = null;
    for (const line of lines) {
      const lower = line.toLowerCase();
      const entry = entries.find((e) => {
        if (e.wrap.hidden) return false;
        const n = e.name.toLowerCase();
        return lower === n || lower.startsWith(`${n} `) || lower.startsWith(`${n}:`) || lower.startsWith(`${n} (`);
      });
      if (!entry || entry.errEl.textContent) continue;
      setFieldError(entry, line);
      if (!first) first = entry;
    }
    if (first) focusInput(first.input);
    return !!first;
  }

  function mapLogicError(err) {
    const msg = String(err && err.message ? err.message : '');
    if (/^Rubric\b/i.test(msg)) return fRubric;
    if (/^Tests\b/i.test(msg)) return fTests;
    if (/^Alternative answers\b/i.test(msg)) return fAlts;
    return null;
  }

  let saving = false;

  function setSaving(on) {
    saving = on;
    saveBtn.disabled = on;
    cancelBtn.disabled = on;
    closeBtn.disabled = on;
    saveBtn.setAttribute('aria-busy', on ? 'true' : 'false');
    saveBtn.textContent = on ? (existing ? 'Saving new version…' : 'Creating…') : saveLabel;
    if (on) modal.dataset.busy = 'true';
    else delete modal.dataset.busy;
    if (on) {
      try {
        modal.focus({ preventScroll: true });
      } catch (err) {
        modal.focus();
      }
    }
  }

  async function save() {
    if (saving) return;
    hideSummary();
    const problems = validate();
    if (problems.length) {
      for (const problem of problems) setFieldError(problem.entry, problem.msg);
      const names = problems.map((problem) => problem.entry.name);
      const summary = problems.length === 1
        ? `Fix one field before saving: ${names[0]}.`
        : `Fix ${problems.length} fields before saving: ${names.join(', ')}.`;
      showSummary(summary);
      focusInput(problems[0].entry.input);
      return;
    }

    setSaving(true);
    try {
      const spec = buildSpecFromForm({
        title: titleIn.value,
        questionType: typeSel.value,
        questionText: questionIn.value,
        referenceAnswer: refIn.value,
        competency: compIn.value,
        bloom: bloomIn.value,
        rubric: rubricIn.value,
        constraints: constraintsIn.value,
        signals: signalsIn.value,
        methods: methodsIn.value,
        alternatives: altsIn.value,
        tests: testsIn.value,
        functionName: fnIn.value,
      });
      let saved;
      if (existing) {
        saved = await ctx.api(`/api/items/${ctx.enc(existing.id)}`, { method: 'PUT', body: spec });
      } else {
        const idValue = idIn.value.trim() || null;
        saved = await ctx.api('/api/items', { method: 'POST', body: { id: idValue, spec } });
      }
      setSaving(false);
      closeModal();
      toast(
        existing
          ? `Saved ${saved.id} as v${saved.version}. Earlier versions and their reports are unchanged.`
          : `Created ${saved.id} (v${saved.version}).`,
        'success',
      );
      try {
        await ctx.refreshItems();
        ctx.renderSidebar();
        await ctx.selectItem(saved.id);
      } catch (err) {
        toast(`Saved, but the list didn’t refresh: ${err.message}`, 'error');
      }
    } catch (err) {
      setSaving(false);
      const message = err && err.message ? err.message : 'Something went wrong while saving. Try again.';
      showSummary(message);
      const logicEntry = mapLogicError(err);
      if (logicEntry) {
        setFieldError(logicEntry, message);
        focusInput(logicEntry.input);
      } else {
        const mapped = applyServerErrors(message);
        if (!mapped) saveBtn.focus();
      }
    }
  }
  saveBtn.addEventListener('click', save);

  const modal = h('div', { class: 'modal' },
    h('div', { class: 'modal-head' },
      h('div', {},
        h('h3', {}, existing ? `Edit assessment: ${existing.id}` : 'New assessment'),
        h('p', {
          class: 'modal-desc',
          text: existing
            ? `You’re editing v${existing.version}. Saving creates a new version and leaves earlier versions and their reports untouched.`
            : 'Fields marked * are required. The grading rubric tells AMTE how to mark answers.',
        }),
      ),
      closeBtn,
    ),
    errorBox,
    h('div', { class: 'form-grid' },
      h('p', { class: 'form-section', text: 'The question' }),
      fTitle.wrap,
      fType.wrap,
      fId ? fId.wrap : null,
      fBloom.wrap,
      fComp.wrap,
      fQuestion.wrap,
      fRef.wrap,
      h('p', { class: 'form-section', text: 'How it is marked' }),
      fRubric.wrap,
      fConstraints.wrap,
      fSignals.wrap,
      fMethods.wrap,
      fAlts.wrap,
      programSection,
      fFn.wrap,
      fTests.wrap,
    ),
    h('div', { class: 'modal-actions' },
      cancelBtn,
      saveBtn,
    ),
  );
  // Enter in a single-line field saves; textareas keep Enter for new lines.
  modal.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
    const target = e.target;
    if (!target || target.tagName !== 'INPUT') return;
    if (target.type === 'checkbox' || target.type === 'radio' || target.type === 'button' || target.type === 'submit') return;
    e.preventDefault();
    save();
  });

  openModal(modal);
}
