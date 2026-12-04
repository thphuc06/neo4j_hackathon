// Small helpers shared by the page modules. Nothing here touches the application state.

import { documentName, fieldName } from './lineage.js';

export async function request(url, options) {
  const response = await fetch(url, options);
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = { detail: response.statusText };
  }
  if (!response.ok) {
    const error = new Error(body.detail || response.statusText);
    error.status = response.status;
    error.body = body;
    throw error;
  }
  return body;
}

export const postJson = (url, body) => request(url, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

export const shipmentUrl = (ref, route) => '/api/shipments/' + encodeURIComponent(ref) + '/' + route;

// textContent only: server strings never reach innerHTML through this helper.
export function element(tag, text = '', className = '') {
  const node = document.createElement(tag);
  if (text !== '') node.textContent = text;
  if (className) node.className = className;
  return node;
}

export const esc = text => String(text).replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

export const plural = (n, word, many = word + 's') => n + ' ' + (n === 1 ? word : many);
export const capitalise = text => text.charAt(0).toUpperCase() + text.slice(1);
export const listText = items => items.length < 2 ? items.join('') : items.slice(0, -1).join(', ') + ' and ' + items.at(-1);

export const formatMs = ms => (ms >= 1000 ? (ms / 1000).toFixed(1) + ' s' : Math.max(0, Math.round(ms)) + ' ms');
export const formatCount = n => Number(n).toLocaleString('en-US');

// "claude-haiku-5-5" -> "Claude Haiku 5.5"
export function modelLabel(id) {
  if (!id) return '';
  const parts = String(id).split('-').filter(Boolean);
  const words = [];
  const version = [];
  for (const part of parts) {
    if (/^\d+$/.test(part) && part.length < 3) version.push(part);
    else if (!/^\d{8}$/.test(part)) words.push(capitalise(part));
  }
  return [...words, version.join('.')].filter(Boolean).join(' ');
}

const REF_PATTERN = /^[A-Z]+-\d+$/;
export const looksLikeKey = text => typeof text === 'string' && /^[A-Z]{2,}-\d+(\/|$)|^CHG-\d+$/.test(text);

// A graph key as a short phrase: "SHP-001/draft_bl/seal_no@1" -> "Draft bill of lading · seal number · rev 1".
export function humanKey(key) {
  const text = String(key);
  const parts = text.split('/');
  if (parts.length === 1) return text;
  if (/^C\d$/.test(parts[1])) {
    const about = parts.slice(2);
    const last = (about.at(-1) ?? '').split('@')[0];
    return [parts[1] + ' finding', about[0] ? documentName(about[0]) : '', last ? fieldName(last) : ''].filter(Boolean).join(' · ');
  }
  const doc = documentName(parts[1]);
  if (parts.length === 2) return doc;
  if (parts[2] === 'line' && parts[3]) {
    const [no, rev] = parts[3].split('@');
    return [doc, 'line ' + no, rev ? 'rev ' + rev : ''].filter(Boolean).join(' · ');
  }
  const [field, rev] = parts[2].split('@');
  return [doc, fieldName(field), rev ? 'rev ' + rev : ''].filter(Boolean).join(' · ');
}

export const refOf = key => {
  const first = String(key).split('/')[0];
  return REF_PATTERN.test(first) ? first : '';
};

// Clipboard API first, a hidden textarea and execCommand as the fallback (file:// or old browsers).
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = element('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.cssText = 'position:fixed;top:-100px;left:0;opacity:0';
    document.body.append(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch {
      ok = false;
    }
    area.remove();
    return ok;
  }
}

export const ICON = {
  spark: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 1.8l1.5 3.7 3.7 1.5-3.7 1.5L8 12.2 6.5 8.5 2.8 7l3.7-1.5z"/><path d="M12.6 11.2l.5 1.2 1.2.5-1.2.5-.5 1.2-.5-1.2-1.2-.5 1.2-.5z"/></svg>',
  send: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 8h10M8.5 3.5L13 8l-4.5 4.5"/></svg>',
  copy: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5.3" y="5.3" width="8" height="8.4" rx="1.6"/><path d="M10.7 5.3V3.6A1.4 1.4 0 0 0 9.3 2.2H4.1A1.4 1.4 0 0 0 2.7 3.6v6.2a1.4 1.4 0 0 0 1.4 1.4h1.2"/></svg>',
  check: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.2 8.4l3 3 6.6-7"/></svg>',
  eye: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.5 8s2.4-4.6 6.5-4.6S14.5 8 14.5 8s-2.4 4.6-6.5 4.6S1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/></svg>',
  info: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><circle cx="8" cy="8" r="6.3"/><path d="M8 7.2v3.6M8 5.1v.1"/></svg>',
  empty: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.6"/><path d="M8.6 12h6.8"/></svg>',
  scope: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.6"/><path d="M9.4 9.6a2.7 2.7 0 1 1 3.9 2.4c-.9.5-1.3 1-1.3 1.9M12 16.6v.1"/></svg>',
  warn: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.6l9 15.6H3z"/><path d="M12 10v4M12 16.6v.1"/></svg>',
  key: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8.2" cy="12" r="3.6"/><path d="M11.8 12h9M17.4 12v3M20.8 12v2"/></svg>',
  chev: '<svg viewBox="0 0 10 10" width="10" height="10" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 3.6l3 3 3-3"/></svg>',
};
