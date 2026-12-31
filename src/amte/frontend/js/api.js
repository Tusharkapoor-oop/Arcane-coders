// API client for the AMTE single-page app: session-scoped API key storage,
// friendly validation/HTTP error messages and a small fetch wrapper.
// Errors are plain strings; views show them through toast(), which writes via textContent.
// ------------------------------------------------------------------- API client

const API_KEY_STORAGE = 'amte.apiKey';

export function getApiKey() {
  try {
    return window.sessionStorage.getItem(API_KEY_STORAGE) || '';
  } catch (err) {
    return '';
  }
}

export function setApiKey(value) {
  const key = value === undefined || value === null ? '' : String(value);
  try {
    if (key) window.sessionStorage.setItem(API_KEY_STORAGE, key);
    else window.sessionStorage.removeItem(API_KEY_STORAGE);
  } catch (err) {
    // Storage can be disabled by the browser; the key simply is not persisted.
  }
}

const FIELD_LABELS = {
  id: 'Assessment ID',
  title: 'Title',
  question_type: 'Question type',
  question_text: 'Question text',
  reference_answer: 'Reference answer',
  intended_competency: 'Intended competency',
  bloom_level: 'Bloom level',
  rubric: 'Grading rubric',
  constraints: 'Constraints',
  competency_signals: 'Competency signals',
  acceptable_alternative_methods: 'Acceptable alternative methods',
  alternative_answers: 'Alternative answers',
  function_name: 'Function name',
  tests: 'Example test cases',
  families: 'Mutation families',
  grader_profile: 'Grader profile',
  score_tolerance: 'Score tolerance',
  label: 'Label',
  note: 'Note',
};

const TERM_LABELS = {
  function_name: 'function name',
  reference_answer: 'reference answer',
  question_text: 'question text',
  question_type: 'question type',
  intended_competency: 'intended competency',
  bloom_level: 'Bloom level',
  competency_signals: 'competency signals',
  acceptable_alternative_methods: 'acceptable alternative methods',
  alternative_answers: 'alternative answers',
  concept_groups: 'concept groups',
  forbidden_patterns: 'forbidden patterns',
  question_signals: 'question signals',
  max_marks: 'max marks',
  grader_profile: 'grader profile',
  score_tolerance: 'score tolerance',
};

function humanizeServerText(text) {
  const msg = String(text || '').replace(/^Value error,\s*/i, '');
  return msg.replace(/\b[a-z]+(?:_[a-z]+)+\b/g, (token) => TERM_LABELS[token] || token.replace(/_/g, ' '));
}

function friendlyValidationEntry(entry) {
  if (!entry || typeof entry !== 'object') return String(entry);
  const raw = String(entry.msg || entry.message || '').trim();
  let msg = humanizeServerText(raw);
  if (/^Field required$/i.test(msg)) msg = 'is required';
  else if (/^String should have at least 1 character/i.test(msg)) msg = 'is required (it can’t be empty)';
  else if (/^String should have at most (\d+) characters?/i.test(msg)) {
    const max = msg.match(/(\d+)/);
    msg = `is too long (maximum ${max ? max[1] : '?'} characters)`;
  } else if (/^String should match pattern/i.test(msg)) {
    const loc = Array.isArray(entry.loc) ? entry.loc : [];
    const last = String(loc[loc.length - 1] || '');
    if (last === 'function_name') msg = 'can only use letters, digits and underscores, and can’t start with a digit';
    else if (last === 'id') msg = 'needs 2–64 lowercase letters, digits, hyphens or underscores, starting with a letter or digit';
    else msg = 'has an invalid format';
  } else if (/^Input should be a valid string/i.test(msg)) msg = 'must be text';
  else if (/^Input should be a valid list/i.test(msg)) msg = 'must be a JSON list';
  else if (/^JSON decode error|invalid json/i.test(msg)) msg = 'isn’t valid JSON — check the quotes, commas and brackets';
  else if (/^Input should be /i.test(msg)) msg = msg.replace(/^Input should be /i, 'must be ');

  const parts = Array.isArray(entry.loc) ? entry.loc.filter((x) => x !== 'body' && x !== 'spec') : [];
  if (!parts.length) {
    if (!msg) return 'The request was rejected.';
    return msg.charAt(0).toUpperCase() + msg.slice(1);
  }
  const first = parts[0];
  let where = FIELD_LABELS[first] || humanizeServerText(String(first));
  const rest = parts.slice(1).filter((x) => typeof x === 'string' || typeof x === 'number');
  if (rest.length) where += ` (${rest.join('.')})`;
  const linked = /^(is|are|can|must|needs|has|may)\b/i.test(msg);
  return linked ? `${where} ${msg}` : `${where}: ${msg || 'is invalid'}`;
}

function formatDetail(detail) {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map(friendlyValidationEntry).join('\n');
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string') return detail.message;
    if (typeof detail.msg === 'string') return detail.msg;
    return JSON.stringify(detail);
  }
  return detail === undefined || detail === null ? '' : String(detail);
}

const STATUS_MESSAGES = {
  400: 'The server rejected the request (HTTP 400). Check the details, then try again.',
  401: 'This needs a valid API key. Choose “API key” in the header, enter it, then try again.',
  403: 'You don’t have permission to do that (HTTP 403). Check your API key, or ask an administrator for access.',
  404: 'That record wasn’t found (HTTP 404). It may have been deleted, or the page is out of date.',
  409: 'That change conflicts with existing data (HTTP 409). Change the assessment ID or reload, then try again.',
  413: 'The request is too large (HTTP 413). Shorten the text and try again.',
  422: 'Some details need fixing (HTTP 422). Check the highlighted fields and try again.',
  429: 'Too many requests in a short time (HTTP 429). Wait a moment, then try again.',
};

function httpErrorMessage(status, detail) {
  const said = detail === undefined || detail === null ? '' : formatDetail(detail).trim();
  if (status >= 500) {
    const clean = said.replace(/[.\s]+$/, '');
    const lead = clean
      ? `The server hit an error (HTTP ${status}): ${clean}.`
      : `The server hit an error (HTTP ${status}).`;
    return `${lead} Try again; if it keeps happening, check the server log.`;
  }
  if (said) return said;
  return STATUS_MESSAGES[status] || `The request failed (HTTP ${status}). Try again.`;
}

export async function api(path, options = {}) {
  const init = { method: options.method || 'GET', headers: {} };
  const key = getApiKey();
  if (key) init.headers['X-API-Key'] = key;
  if (options.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.body);
  }
  if (options.signal) init.signal = options.signal;
  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    throw new Error('Can’t reach the AMTE server. Check that it is running, then try again.');
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (err) {
    data = null;
  }
  if (!res.ok) {
    const detail = data && data.detail !== undefined ? data.detail : null;
    throw new Error(httpErrorMessage(res.status, detail));
  }
  return data;
}
