// Small DOM helpers and API client. All dynamic text goes through textContent.
import { playEnter, playExit } from './js/motion.js';

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key === 'text') el.textContent = String(value);
      else if (key === 'on' && value && typeof value === 'object') {
        for (const [evt, fn] of Object.entries(value)) el.addEventListener(evt, fn);
      } else if (key.length > 2 && key.startsWith('on') && typeof value === 'function') {
        el.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (key === 'value' || key === 'checked' || key === 'disabled' || key === 'selected') {
        el[key] = value;
      } else if (key === 'style') {
        Object.assign(el.style, value);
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

export function toast(message, kind = 'info') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const node = h('div', { class: `toast ${kind === 'error' ? 'error' : ''}`, role: 'status', text: message });
  root.appendChild(node);
  playEnter(node, [
    { opacity: 0, transform: 'translateY(8px)' },
    { opacity: 1, transform: 'translateY(0)' },
  ], { duration: 180 });
  setTimeout(() => {
    playExit(node, [{ opacity: 1 }, { opacity: 0 }], () => node.remove(), { duration: 120 });
  }, 4200);
}

function formatDetail(detail) {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        const loc = Array.isArray(d.loc) ? d.loc.filter((x) => x !== 'body').join('.') : '';
        return `${loc ? loc + ': ' : ''}${d.msg || JSON.stringify(d)}`;
      })
      .join('\n');
  }
  return JSON.stringify(detail);
}

const API_KEY_STORAGE = 'amte.apiKey';

export function getApiKey() {
  try {
    return window.sessionStorage.getItem(API_KEY_STORAGE) || '';
  } catch (err) {
    return '';
  }
}

export function setApiKey(value) {
  try {
    if (value) window.sessionStorage.setItem(API_KEY_STORAGE, value);
    else window.sessionStorage.removeItem(API_KEY_STORAGE);
  } catch (err) {
    // Storage can be disabled by the browser; the key simply is not persisted.
  }
}

export async function api(path, options = {}) {
  const init = { method: options.method || 'GET', headers: {} };
  const key = getApiKey();
  if (key) init.headers['X-API-Key'] = key;
  if (options.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    throw new Error('Cannot reach the AMTE server. Check that it is running, then try again.');
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (err) {
    data = null;
  }
  if (!res.ok) {
    const msg = data && data.detail ? formatDetail(data.detail) : `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

export function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function pct(x) {
  return `${Math.round((Number(x) || 0) * 100)}%`;
}

export function fmtMarks(x) {
  const n = Number(x) || 0;
  return Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/0+$/, '').replace(/\.$/, '');
}

export function severityBadge(severity) {
  return h('span', { class: `badge ${severity || 'none'}`, text: severity || 'none' });
}

export function verdictBadge(verdict) {
  const cls = verdict === 'pass' ? 'pass' : verdict === 'defect' ? 'high' : 'inconclusive';
  return h('span', { class: `badge ${cls}`, text: verdict });
}

export function familyLabel(meta, familyId) {
  const fam = (meta.families || []).find((f) => f.id === familyId);
  return fam ? fam.name : familyId;
}

export function questionTypeLabel(qt) {
  return qt === 'programming' ? 'Programming' : 'Short answer';
}

let modalOpener = null;
let modalSeq = 0;

function focusableIn(root) {
  const nodes = root.querySelectorAll('button, input, select, textarea, a[href], summary, [tabindex]:not([tabindex="-1"])');
  return Array.from(nodes).filter((el) => !el.disabled && !el.hidden && el.getClientRects().length > 0);
}

export function openModal(content) {
  const root = document.getElementById('modal-root');
  clear(root);
  modalOpener = document.activeElement;
  modalSeq += 1;
  const heading = content.querySelector('h3');
  if (heading) {
    if (!heading.id) heading.id = `modal-title-${modalSeq}`;
    content.setAttribute('aria-labelledby', heading.id);
  }
  content.setAttribute('role', 'dialog');
  content.setAttribute('aria-modal', 'true');
  const backdrop = h('div', { class: 'modal-backdrop' }, content);
  backdrop.addEventListener('mousedown', (e) => {
    if (e.target === backdrop) closeModal();
  });
  backdrop.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab') return;
    const items = focusableIn(content);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && (document.activeElement === first || !content.contains(document.activeElement))) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  });
  document.body.classList.add('modal-open');
  root.appendChild(backdrop);
  playEnter(backdrop, [{ opacity: 0 }, { opacity: 1 }], { duration: 160 });
  playEnter(content, [
    { opacity: 0, transform: 'translateY(10px)' },
    { opacity: 1, transform: 'translateY(0)' },
  ], { duration: 200 });
  const firstInput = content.querySelector('input, textarea, select') || focusableIn(content)[0];
  if (firstInput) firstInput.focus();
}

export function closeModal() {
  const root = document.getElementById('modal-root');
  const backdrop = root ? root.firstElementChild : null;
  const opener = modalOpener;
  const generation = modalSeq;
  modalOpener = null;
  const finish = () => {
    // A newer modal may have opened while this exit animation was running.
    if (generation !== modalSeq) return;
    if (root) clear(root);
    document.body.classList.remove('modal-open');
    if (opener && typeof opener.focus === 'function' && document.contains(opener)) opener.focus();
  };
  if (backdrop) playExit(backdrop, [{ opacity: 1 }, { opacity: 0 }], finish, { duration: 120 });
  else finish();
}
