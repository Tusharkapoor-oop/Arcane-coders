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
