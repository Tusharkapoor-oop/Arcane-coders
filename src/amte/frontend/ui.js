// Small DOM helpers, API client, modal and toast primitives.
// Every dynamic string is written through textContent / setAttribute; no HTML sinks are used.
import { DURATIONS, EASE_OUT, playEnter, playExit } from './js/motion.js';

// ------------------------------------------------------------------ DOM helpers

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key === 'text') el.textContent = String(value);
      else if (key === 'on' && value && typeof value === 'object') {
        for (const [evt, fn] of Object.entries(value)) {
          if (typeof fn === 'function') el.addEventListener(evt, fn);
        }
      } else if (key.length > 2 && key.startsWith('on') && typeof value === 'function') {
        el.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (key === 'value' || key === 'checked' || key === 'disabled' || key === 'selected' || key === 'hidden') {
        el[key] = value;
      } else if (key === 'dataset' && value && typeof value === 'object') {
        for (const [dataKey, dataValue] of Object.entries(value)) {
          if (dataValue !== undefined && dataValue !== null) el.dataset[dataKey] = String(dataValue);
        }
      } else if (key === 'style' && value && typeof value === 'object') {
        Object.assign(el.style, value);
      } else if (/^on/i.test(key)) {
        // Event handlers bind only through functions above; never write string on* attributes.
        continue;
      } else {
        el.setAttribute(key, value === true ? '' : String(value));
      }
    }
  }
  appendChildren(el, children);
  return el;
}

function appendChildren(el, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) appendChildren(el, child);
    else if (child instanceof Node) el.appendChild(child);
    else el.appendChild(document.createTextNode(String(child)));
  }
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
}

// ------------------------------------------------------------------------ toasts

const TOAST_KINDS = { info: 'info', success: 'success', warning: 'warning', error: 'error' };
const TOAST_MS = { info: 4600, success: 4600, warning: 6500, error: 9000 };
const TOAST_LIMIT = 4;

export function toast(message, kind = 'info') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const text = message === undefined || message === null ? '' : String(message).trim();
  if (!text) return;
  const tone = Object.prototype.hasOwnProperty.call(TOAST_KINDS, kind) ? kind : 'info';
  // Keep the stack short: the oldest toast leaves when the limit is reached.
  while (root.children.length >= TOAST_LIMIT) root.firstElementChild.remove();

  let timer = 0;
  let remaining = TOAST_MS[tone];
  let startedAt = 0;
  let hovered = false;
  let focused = false;
  let dismissed = false;

  const bar = h('span', {
    class: 'toast-bar',
    'aria-hidden': 'true',
    style: { animationDuration: `${remaining}ms` },
  });

  const dismiss = () => {
    if (dismissed) return;
    dismissed = true;
    if (timer) {
      window.clearTimeout(timer);
      timer = 0;
    }
    playExit(node, [
      { opacity: 1, transform: 'translateY(0) scale(1)' },
      { opacity: 0, transform: 'translateY(6px) scale(0.98)' },
    ], () => {
      if (node.parentNode) node.remove();
    }, { duration: 150 });
  };

  const node = h('div', {
    class: `toast ${tone}`,
    role: tone === 'error' ? 'alert' : 'status',
    'aria-atomic': 'true',
  },
    h('span', { class: 'toast-msg', text }),
    h('button', {
      class: 'toast-close btn small ghost',
      type: 'button',
      'aria-label': 'Dismiss notification',
      onClick: dismiss,
    }, 'Dismiss'),
    bar,
  );

  // Timers pause while the toast is hovered or focused so slow readers are not cut off.
  const pause = () => {
    if (dismissed) return;
    if (timer) {
      window.clearTimeout(timer);
      timer = 0;
      remaining = Math.max(1500, remaining - (Date.now() - startedAt));
    }
    bar.style.animationPlayState = 'paused';
  };
  const resume = () => {
    if (dismissed || timer) return;
    startedAt = Date.now();
    timer = window.setTimeout(dismiss, remaining);
    bar.style.animationPlayState = 'running';
  };
  node.addEventListener('mouseenter', () => {
    hovered = true;
    if (hovered || focused) pause();
  });
  node.addEventListener('mouseleave', () => {
    hovered = false;
    if (!hovered && !focused) resume();
  });
  node.addEventListener('focusin', () => {
    focused = true;
    if (hovered || focused) pause();
  });
  node.addEventListener('focusout', (e) => {
    if (node.contains(e.relatedTarget)) return;
    focused = false;
    if (!hovered && !focused) resume();
  });

  root.appendChild(node);
  playEnter(node, [
    { opacity: 0, transform: 'translateY(12px) scale(0.98)' },
    { opacity: 1, transform: 'translateY(0) scale(1)' },
  ], { duration: 220, easing: EASE_OUT });
  startedAt = Date.now();
  timer = window.setTimeout(dismiss, remaining);
}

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

// -------------------------------------------------------------------- formatting

export function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const opts = { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' };
  return d.toLocaleString(undefined, opts);
}

export function pct(x) {
  return `${Math.round((Number(x) || 0) * 100)}%`;
}

export function fmtMarks(x) {
  const n = Number(x) || 0;
  return Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/0+$/, '').replace(/\.$/, '');
}

const SEVERITY_LEVELS = ['critical', 'high', 'medium', 'low', 'none'];

export function severityBadge(severity) {
  const raw = severity === undefined || severity === null || severity === '' ? 'none' : String(severity);
  const first = raw.trim().split(/\s+/)[0].toLowerCase();
  const level = SEVERITY_LEVELS.includes(first) ? first : 'none';
  return h('span', { class: `badge ${level}`, text: raw });
}

export function verdictBadge(verdict) {
  const v = verdict === 'pass' || verdict === 'defect' ? verdict : 'inconclusive';
  const cls = v === 'pass' ? 'pass' : v === 'defect' ? 'high' : 'inconclusive';
  return h('span', { class: `badge ${cls}`, text: v });
}

export function familyLabel(meta, familyId) {
  const families = meta && Array.isArray(meta.families) ? meta.families : [];
  const fam = families.find((f) => f && f.id === familyId);
  if (fam && fam.name) return fam.name;
  return familyId === undefined || familyId === null ? '' : String(familyId);
}

export function questionTypeLabel(qt) {
  if (qt === 'programming') return 'Programming';
  if (!qt || qt === 'short_answer') return 'Short answer';
  return String(qt).replace(/_/g, ' ');
}

// ------------------------------------------------------------------------- modal

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'summary',
  '[contenteditable="true"]',
  '[tabindex]:not([tabindex="-1"]):not([disabled])',
].join(', ');

let modalOpener = null;
let modalSeq = 0;
let closingGeneration = 0;
let modalKeyHandler = null;

function focusableIn(root) {
  if (!root) return [];
  const nodes = root.querySelectorAll(FOCUSABLE_SELECTOR);
  return Array.from(nodes).filter((el) => (
    !el.disabled
    && !el.hidden
    && el.getAttribute('aria-hidden') !== 'true'
    && !el.closest('[hidden], [inert]')
    && el.getClientRects().length > 0
  ));
}

function modalContentOpen(backdrop) {
  const root = document.getElementById('modal-root');
  return !!root && root.firstElementChild === backdrop;
}

export function openModal(content) {
  const root = document.getElementById('modal-root');
  if (!root || !content) return;
  const replacing = !!root.firstElementChild;
  // Replacing a dialog keeps the original opener so focus still returns to the page control.
  if (!replacing) modalOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  modalSeq += 1;
  const generation = modalSeq;
  closingGeneration = 0;
  clear(root);

  const heading = content.querySelector('h1, h2, h3, h4, [data-modal-title]');
  if (heading) {
    if (!heading.id) heading.id = `modal-title-${generation}`;
    content.setAttribute('aria-labelledby', heading.id);
  } else if (!content.getAttribute('aria-label')) {
    content.setAttribute('aria-label', 'Dialog');
  }
  const desc = content.querySelector('.modal-desc, [data-modal-desc]');
  if (desc) {
    if (!desc.id) desc.id = `modal-desc-${generation}`;
    content.setAttribute('aria-describedby', desc.id);
  }
  content.setAttribute('role', 'dialog');
  content.setAttribute('aria-modal', 'true');
  if (!content.hasAttribute('tabindex')) content.setAttribute('tabindex', '-1');

  const backdrop = h('div', { class: 'modal-backdrop' }, content);
  backdrop.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target === backdrop) closeModal();
  });

  if (modalKeyHandler) document.removeEventListener('keydown', modalKeyHandler, true);
  modalKeyHandler = (e) => {
    if (generation !== modalSeq || !modalContentOpen(backdrop)) return;
    if (e.key === 'Escape') {
      if (e.defaultPrevented) return;
      e.preventDefault();
      closeModal();
      return;
    }
    if (e.key !== 'Tab') return;
    const items = focusableIn(content);
    if (!items.length) {
      e.preventDefault();
      content.focus({ preventScroll: true });
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (!content.contains(active)) {
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    } else if (e.shiftKey && active === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && active === last) {
      e.preventDefault();
      first.focus();
    }
  };
  document.addEventListener('keydown', modalKeyHandler, true);

  document.body.classList.add('modal-open');
  root.appendChild(backdrop);
  playEnter(backdrop, [{ opacity: 0 }, { opacity: 1 }], { duration: 180 });
  playEnter(content, [
    { opacity: 0, transform: 'translateY(14px) scale(0.98)' },
    { opacity: 1, transform: 'translateY(0) scale(1)' },
  ], { duration: DURATIONS.med, easing: EASE_OUT });

  const target = content.querySelector('[autofocus]') || focusableIn(content)[0] || content;
  try {
    target.focus({ preventScroll: true });
  } catch (err) {
    target.focus();
  }
}

export function closeModal() {
  const root = document.getElementById('modal-root');
  if (!root) return;
  const backdrop = root.firstElementChild;
  if (!backdrop) {
    document.body.classList.remove('modal-open');
    return;
  }
  const content = backdrop.firstElementChild;
  // A save in flight owns the dialog: ignore Esc, backdrop clicks and duplicate close calls.
  if (content && content.dataset.busy === 'true') return;
  const generation = modalSeq;
  if (closingGeneration === generation) return;
  closingGeneration = generation;

  if (modalKeyHandler) {
    document.removeEventListener('keydown', modalKeyHandler, true);
    modalKeyHandler = null;
  }
  const opener = modalOpener;
  modalOpener = null;
  let finished = false;
  const finish = () => {
    if (finished) return;
    finished = true;
    // A newer modal may have opened while this exit animation was running.
    if (generation !== modalSeq) return;
    if (root.firstElementChild === backdrop) clear(root);
    document.body.classList.remove('modal-open');
    if (opener && typeof opener.focus === 'function' && document.contains(opener)) {
      try {
        opener.focus({ preventScroll: true });
      } catch (err) {
        opener.focus();
      }
    }
  };

  playExit(backdrop, [{ opacity: 1 }, { opacity: 0 }], finish, { duration: 160 });
  if (content) {
    playExit(content, [
      { opacity: 1, transform: 'translateY(0) scale(1)' },
      { opacity: 0, transform: 'translateY(8px) scale(0.98)' },
    ], null, { duration: 140 });
  }
}
