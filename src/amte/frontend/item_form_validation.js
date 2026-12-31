// Pure validation helpers for the assessment create/edit modal. Every helper
// returns a plain message string (empty when valid); the modal renders those
// strings via textContent, never as HTML.
export const ID_PATTERN = /^[a-z0-9][a-z0-9_-]{1,63}$/;
export const FN_PATTERN = /^[A-Za-z_][A-Za-z0-9_]{0,60}$/;
const CRITERION_ID_PATTERN = /^[A-Za-z0-9_-]{1,40}$/;
const EVALUATIONS = ['concepts', 'tests', 'forbidden_pattern'];
const MAX_JSON_LIST = 40;
const MAX_ALT_ANSWERS = 10;

let fieldSeq = 0;

export function nextId(prefix) {
  fieldSeq += 1;
  return `${prefix}-${fieldSeq}`;
}

export function lineCountProblem(text) {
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

export function rubricProblem(raw, programming) {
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

export function hasProgramCode(raw, functionName) {
  const text = String(raw || '');
  const fenced = text.match(/```[^\n]*\r?\n([\s\S]*?)```/);
  if (fenced && fenced[1].trim()) return true;
  const fn = String(functionName || '').trim();
  const safe = fn.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  if (safe && new RegExp(`\\bdef\\s+${safe}\\b`).test(text)) return true;
  return /^(def|class|import|from)\s/m.test(text.trim());
}

export function alternativesProblem(raw) {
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

export function testsProblem(raw, programming) {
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

export function inputPatternProblem(value, test, message) {
  const text = String(value || '').trim();
  if (!text) return '';
  return test.test(text) ? '' : message;
}
