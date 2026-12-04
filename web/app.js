// Shipset's local review and change flow, using the response shapes in SPEC 7.8.

import { createLineage, documentName, fieldName, LINE_FIELDS } from './lineage.js';
import { animateRipple } from './ripple.js';
import { buildSearchComparison } from './search.js';

const $ = id => document.getElementById(id);
const dialog = $('change-dialog');
const detail = $('detail');

const S = {
  shipments: [], ref: null, graph: { nodes: [], edges: [] }, findings: [],
  busy: false, tracing: false, error: '', note: '',
  sel: null, hover: null, hold: null, corrected: null, lastChange: null, searchEl: null,
};
let token = 0;
let hoverTimer = 0;

const lin = createLineage({
  stage: $('stage'), cards: $('cards'), headsEl: $('colheads'),
  onRow: key => pinRow(key),
  onHover: key => setHover(key),
  onClear: () => clearView(),
});

// ------------------------------------------------------------------ helpers
async function request(url, options) {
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
    throw error;
  }
  return body;
}

const shipmentUrl = (ref, route) => '/api/shipments/' + encodeURIComponent(ref) + '/' + route;

function element(tag, text = '', className = '') {
  const node = document.createElement(tag);
  if (text !== '') node.textContent = text;
  if (className) node.className = className;
  return node;
}

const plural = (n, word, many = word + 's') => n + ' ' + (n === 1 ? word : many);
const capitalise = text => text.charAt(0).toUpperCase() + text.slice(1);
const listText = items => items.length < 2 ? items.join('') : items.slice(0, -1).join(', ') + ' and ' + items.at(-1);
const row = key => lin.model?.rows.get(key);
const findingByKey = key => S.findings.find(finding => finding.key === key);

function definitionList(rows) {
  const list = element('dl', '', 'facts');
  for (const [name, value] of rows) list.append(element('dt', name), element('dd', String(value)));
  return list;
}

// ------------------------------------------------------------------ guidance
const ICONS = {
  info: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><circle cx="8" cy="8" r="6.3"/><path d="M8 7.2v3.6M8 5.1v.1"/></svg>',
  bad: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2l6.3 11.2H1.7z"/><path d="M8 6.6v3M8 11.6v.1"/></svg>',
  ok: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="6.3"/><path d="M5.2 8.2l2 2 3.7-4"/></svg>',
};

function staleSummary() {
  const result = S.lastChange;
  const stale = S.findings.filter(finding => finding.check === 'C1');
  const docs = new Set(stale.map(finding => finding.document_type));
  const names = listText([...new Set(result.fields.map(field => fieldName(field.field)))]);
  const what = stale.length === docs.size ? plural(docs.size, 'document') : `${plural(stale.length, 'value')} in ${plural(docs.size, 'document')}`;
  return `${what} still show${stale.length === 1 && docs.size === 1 ? 's' : ''} the old ${names}. Review them or click Apply corrections.`;
}

function tracingGuide() {
  const names = listText([...new Set(S.lastChange.fields.map(field => fieldName(field.field)))]);
  return { tone: 'bad', text: `Tracing the old ${names} through the documents…` };
}

function guideState() {
  const open = S.findings.length;
  if (S.error) return { tone: 'bad', text: S.error };
  if (S.tracing) return tracingGuide();
  if (S.note) return { tone: 'ok', text: S.note };
  if (S.busy) return { tone: 'info', text: 'Working…' };
  if (!S.ref) return { tone: 'info', text: 'No shipments are loaded yet.' };
  if (S.corrected) {
    const { result } = S.corrected;
    return result.noop
      ? { tone: 'info', text: result.message }
      : { tone: 'ok', text: `Done. ${result.message} The corrected values and where they came from are shown in green.` };
  }
  if (S.lastChange) {
    if (S.lastChange.noop) return { tone: 'info', text: S.lastChange.message };
    if (S.findings.some(finding => finding.check === 'C1')) return { tone: 'bad', text: staleSummary() };
  }
  if (S.sel && S.sel.type === 'value') return { tone: 'info', text: 'Pinned. The lines show where this value came from and where it was copied. Press Esc to clear.' };
  if (open) {
    return { tone: 'bad', text: `${S.ref} has ${plural(open, 'open finding')}. Select one on the right to see where the documents disagree.` };
  }
  return { tone: 'ok', text: `${S.ref} is clean. Hover a value to trace it, or click Receive change to try an edit.` };
}

function renderGuide() {
  const guide = guideState();
  $('guide').dataset.tone = guide.tone;
  $('guide-icon').innerHTML = ICONS[guide.tone];
  $('guide-text').textContent = guide.text;
}

// ------------------------------------------------------------------ view
function currentView() {
  if (!lin.model) return lin.emptyView();
  if (S.sel?.type === 'finding') {
    const finding = findingByKey(S.sel.key);
    if (finding) return lin.findingView(finding);
  }
  if (S.sel?.type === 'value' && lin.has(S.sel.key)) return lin.valueView(S.sel.key, { pin: true });
  if (S.hold) return S.hold;
  if (S.corrected && !S.corrected.result.noop) return lin.correctedView(S.corrected.result.fields, S.ref);
  if (S.hover && lin.has(S.hover)) return lin.valueView(S.hover);
  return lin.emptyView();
}

function render({ layout = true } = {}) {
  lin.show(currentView(), { layout });
  renderGuide();
  renderFindings();
  renderDetail();
  updateControls();
}

function setHover(key) {
  clearTimeout(hoverTimer);
  if (S.busy || S.sel || S.hold || S.corrected) return;
  if (key === null) {
    hoverTimer = setTimeout(() => { if (S.hover !== null) { S.hover = null; render({ layout: false }); } }, 70);
    return;
  }
  if (S.hover === key) return;
  S.hover = key;
  render({ layout: false });
}

function pinRow(key) {
  if (S.busy) return;
  const same = S.sel?.type === 'value' && S.sel.key === key;
  S.hold = null; S.corrected = null; S.note = '';
  S.sel = same ? null : { type: 'value', key };
  S.hover = same ? key : null;
  render();
}

function selectFinding(key) {
  if (S.busy) return;
  const same = S.sel?.type === 'finding' && S.sel.key === key;
  S.hold = null; S.corrected = null; S.hover = null; S.note = '';
  S.sel = same ? null : { type: 'finding', key };
  render();
}

function clearView() {
  if (S.busy) return;
  S.sel = null; S.hover = null; S.hold = null; S.corrected = null; S.note = '';
  render();
}

// ------------------------------------------------------------------ side panel
function renderFindings() {
  const list = $('findings');
  const signature = JSON.stringify([S.ref, S.findings.map(finding => finding.key), S.sel?.type === 'finding' ? S.sel.key : '', S.busy]);
  $('finding-count').textContent = S.findings.length;
  $('finding-count').hidden = !S.ref;
  $('finding-count').classList.toggle('clean', S.ref && !S.findings.length);
  $('findings-note').textContent = !S.ref || S.findings.length ? '' : 'No open findings.';
  $('findings-note').hidden = !$('findings-note').textContent;
  if (list.dataset.signature === signature) return;
  list.dataset.signature = signature;
  list.replaceChildren();
  for (const finding of S.findings) {
    const item = element('li');
    const button = element('button', '', 'finding ' + finding.severity);
    button.type = 'button';
    button.disabled = S.busy;
    button.dataset.key = finding.key;
    button.setAttribute('aria-pressed', String(S.sel?.type === 'finding' && S.sel.key === finding.key));
    button.append(
      element('span', documentName(finding.document_type) + ' · ' + fieldName(finding.field), 'finding-name'),
      element('span', finding.check + ' · ' + finding.check_name, 'finding-meta'),
    );
    button.addEventListener('click', () => selectFinding(finding.key));
    item.append(button);
    list.append(item);
  }
}

function chainButton(key, hop, { red = false, withField = false } = {}) {
  const info = row(key);
  const doc = lin.model.docs.get(info.doc);
  const button = element('button', '', 'chain-item');
  button.type = 'button';
  button.disabled = S.busy;
  button.title = info.raw;
  const dot = element('i', '', 'dot ' + (red ? 'bad' : doc.role === 'source' ? 'src' : 'iss'));
  const name = element('span', doc.name, 'cn');
  if (info.kind === 'prev') name.append(element('em', ' previous value'));
  else if (withField) name.append(element('em', ' ' + info.label));
  const parts = [dot, name, element('span', info.raw, 'cv')];
  if (hop) parts.unshift(element('span', 'hop ' + hop, 'hop'));
  button.append(...parts);
  button.addEventListener('click', () => pinRow(key));
  return button;
}

function chainList(items, options) {
  const list = element('ul', '', 'chain');
  for (const item of items) {
    const entry = element('li');
    entry.append(chainButton(item.key ?? item, item.hop, options));
    list.append(entry);
  }
  return list;
}

function section(title, count) {
  const heading = element('h3', title);
  if (count !== undefined) heading.append(element('span', String(count), 'count'));
  return heading;
}

function cypherBlock(finding) {
  const query = element('details', '', 'cypher');
  query.open = true;
  const code = element('pre');
  code.append(element('code', finding.cypher.trim()));
  query.append(element('summary', 'How Shipset found this (Cypher)'), code);
  return query;
}

function findingDetail(finding) {
  const parts = [
    element('span', finding.check + ' · ' + finding.check_name, 'tag ' + finding.severity),
    element('h2', documentName(finding.document_type) + ' · ' + fieldName(finding.field)),
    element('p', finding.message, 'message'),
  ];
  const compare = element('div', '', 'compare');
  const says = element('div', '', 'says');
  says.append(element('span', 'Says'), element('code', finding.says));
  compare.append(says);
  if (finding.expected !== null) {
    const expected = element('div', '', 'expected');
    expected.append(element('span', 'Expected'), element('code', finding.expected));
    compare.append(expected);
  } else says.classList.add('wide');
  parts.push(compare);
  if (finding.check === 'C3') {
    const keys = new Set(finding.path_node_keys);
    const lines = [];
    for (const node of S.graph.nodes) {
      if (node.label !== 'Line' || !keys.has(node.key)) continue;
      lines.push([documentName(node.key.split('/')[1]) + ' · line ' + node.props.no, node.props[LINE_FIELDS[finding.field]]]);
    }
    if (lines.length) {
      const list = element('ul', '', 'pairs');
      for (const [name, value] of lines) {
        const item = element('li');
        item.append(element('span', name), element('code', String(value)));
        list.append(item);
      }
      parts.push(section('Lines compared'), list);
    }
  }
  parts.push(cypherBlock(finding));
  return parts;
}

function valueDetail(key) {
  const info = row(key);
  const doc = lin.model.docs.get(info.doc);
  const chain = lin.chainOf(key);
  const label = info.kind === 'prev' ? 'previous ' + info.label : info.label;
  const parts = [
    element('span', S.sel ? 'Pinned value' : 'Value', 'eyebrow'),
    element('h2', capitalise(label)),
  ];
  const sub = element('p', doc.name, 'subtitle');
  sub.append(element('span', doc.role === 'source' ? 'Source' : 'Issued', 'role ' + doc.role));
  parts.push(sub, element('div', info.raw, 'value-box'));
  const finding = S.findings.find(item => item.about_key === key);
  if (finding) {
    const button = element('button', '', 'callout');
    button.type = 'button';
    button.disabled = S.busy;
    button.append(element('b', finding.check + ' · ' + finding.check_name), element('span', finding.message));
    button.addEventListener('click', () => selectFinding(finding.key));
    parts.push(button);
  }
  parts.push(section('Copied from', chain.up.length));
  parts.push(chain.up.length ? chainList(chain.up) : element('p', 'Original value. Nothing upstream.', 'note'));
  parts.push(section('Copied into', chain.down.length));
  parts.push(chain.down.length ? chainList(chain.down) : element('p', 'Not copied anywhere else.', 'note'));
  return parts;
}

function fieldChanges(fields) {
  const list = element('ul', '', 'changes');
  for (const field of fields) {
    const item = element('li');
    const head = element('span', documentName(field.document_type) + ' · ' + fieldName(field.field), 'where');
    const change = element('span', '', 'what');
    change.append(element('s', field.old), element('b', field.new));
    item.append(head, change);
    list.append(item);
  }
  return list;
}

function changeDetail() {
  const result = S.lastChange;
  const parts = [element('span', 'Change received', 'eyebrow'), element('h2', result.noop ? 'Nothing changed' : documentName(result.document_type) + ' updated')];
  if (result.noop) parts.push(element('p', result.message, 'message'));
  if (result.fields.length) parts.push(fieldChanges(result.fields));
  if (!result.noop) {
    parts.push(element('p', S.findings.some(finding => finding.check === 'C1')
      ? 'Red rows still carry the old value. Select a finding to see its path.'
      : 'No other document copied the changed values.', 'next'));
  }
  if (S.searchEl) parts.push(S.searchEl);
  return parts;
}

function correctionsDetail() {
  const { result } = S.corrected;
  const parts = [element('span', result.noop ? 'No corrections needed' : 'Corrections applied', 'eyebrow ok'), element('h2', result.noop ? 'Nothing to fix' : 'All copies now agree')];
  parts.push(element('p', result.message, 'message'));
  if (result.fields.length) parts.push(section('Values corrected', result.fields.length), fieldChanges(result.fields));
  if (result.lines.length) {
    parts.push(section('Lines corrected', result.lines.length));
    const list = element('ul', '', 'plain');
    for (const line of result.lines) list.append(element('li', documentName(line.document_type) + ' · line ' + line.no));
    parts.push(list);
  }
  for (const skipped of result.skipped ?? []) {
    parts.push(element('p', documentName(skipped.document_type) + ' · ' + fieldName(skipped.field) + ': ' + skipped.message, 'note'));
  }
  return parts;
}

function helpDetail() {
  const help = element('ol', '', 'help');
  const steps = [
    'Each card is a document. Each row is a value it states.',
    'Values flow left to right: copied from a source into the documents issued from it.',
    'A band joins two documents. The wider the band, the more values were copied.',
    'Hover a value to trace where it came from. Click to pin it.',
  ];
  steps.forEach((text, i) => {
    const item = element('li');
    item.append(element('span', String(i + 1), 'num'), element('span', text));
    help.append(item);
  });
  return [element('h3', 'How to read this'), help];
}

function renderDetail() {
  let parts;
  const hovering = !S.sel && !S.hold && !S.corrected && S.hover && lin.has(S.hover);
  if (S.sel?.type === 'finding' && findingByKey(S.sel.key)) parts = findingDetail(findingByKey(S.sel.key));
  else if (S.sel?.type === 'value' && lin.has(S.sel.key)) parts = valueDetail(S.sel.key);
  else if (hovering) parts = valueDetail(S.hover);
  else if (S.corrected) parts = correctionsDetail();
  else if (S.lastChange) parts = changeDetail();
  else parts = helpDetail();
  const signature = JSON.stringify([S.sel, hovering ? S.hover : '', !!S.corrected, S.lastChange?.change_key ?? '', S.busy, !!S.searchEl, S.findings.length, S.ref]);
  if (detail.dataset.signature === signature) return;
  detail.dataset.signature = signature;
  detail.replaceChildren(...parts);
  detail.scrollTop = 0;
}

// ------------------------------------------------------------------ controls
function updateControls() {
  $('reset-demo').disabled = S.busy;
  $('receive-change').disabled = S.busy || !S.graph.nodes.some(node => node.props.role === 'source');
  $('apply-corrections').disabled = S.busy || !S.findings.some(finding => ['C1', 'C3'].includes(finding.check));
  $('submit-change').disabled = S.busy;
  $('cancel-change').disabled = S.busy;
  for (const button of $('shipments').querySelectorAll('button')) button.disabled = S.busy;
  for (const button of document.querySelectorAll('.finding, .chain-item, .callout')) button.disabled = S.busy;
}

function renderTabs() {
  const nav = $('shipments');
  nav.replaceChildren();
  for (const shipment of S.shipments) {
    const button = element('button', '', 'tab');
    button.type = 'button';
    button.dataset.ref = shipment.ref;
    button.setAttribute('aria-current', String(shipment.ref === S.ref));
    button.title = `${plural(shipment.documents, 'document')}, ${plural(shipment.open_findings, 'open finding')}`;
    button.append(element('span', shipment.ref));
    const badge = element('span', shipment.open_findings ? String(shipment.open_findings) : '✓', 'badge ' + (shipment.open_findings ? 'bad' : 'clean'));
    badge.setAttribute('aria-label', plural(shipment.open_findings, 'open finding'));
    button.append(badge);
    button.addEventListener('click', () => {
      if (shipment.ref !== S.ref) runAction(async () => { await refresh(shipment.ref); });
    });
    nav.append(button);
  }
}

function showEmpty(title, message) {
  $('empty-title').textContent = title;
  $('empty-text').textContent = message;
  $('empty').hidden = !title;
}

// ------------------------------------------------------------------ data flow
async function refresh(ref, reloadShipments = true) {
  const shipments = reloadShipments ? await request('/api/shipments') : S.shipments;
  const next = shipments.some(shipment => shipment.ref === ref) ? ref : shipments[0]?.ref ?? null;
  const [graph, findings] = next ? await Promise.all([
    request(shipmentUrl(next, 'graph')),
    request(shipmentUrl(next, 'findings')),
  ]) : [{ nodes: [], edges: [] }, []];

  token++;
  Object.assign(S, {
    shipments, ref: next, graph, findings, error: '', note: '', tracing: false,
    sel: null, hover: null, hold: null, corrected: null, lastChange: null, searchEl: null,
  });
  lin.load(graph, findings);
  renderTabs();
  showEmpty(next ? '' : 'No shipments yet', 'Run python -m shipset build to load the demo fixtures.');
  document.documentElement.dataset.shipment = next ?? '';
  render({ layout: false });
}

async function runAction(action, reportError) {
  if (S.busy) return;
  S.busy = true;
  updateControls();
  renderGuide();
  try {
    await action();
  } catch (error) {
    if (reportError) reportError(error);
    else S.error = error.message;
  } finally {
    S.busy = false;
    S.tracing = false;
    render({ layout: false });
  }
}

function receiveChange() {
  runAction(async () => {
    $('change-error').hidden = true;
    let scenario;
    try {
      scenario = await request(shipmentUrl(S.ref, 'scenario'));
    } catch (error) {
      if (error.status !== 404) throw error;
    }
    const sources = S.graph.nodes.filter(node => node.label === 'Document' && node.props.role === 'source');
    $('change-type').replaceChildren(...sources.map(node => new Option(documentName(node.props.type), node.props.type)));
    if (scenario) $('change-type').value = scenario.type;
    $('change-text').value = scenario?.text ?? '';
    $('change-shipment').textContent = S.ref;
    dialog.showModal();
  });
}

function submitChange(event) {
  event.preventDefault();
  runAction(async () => {
    $('change-error').hidden = true;
    const result = await request(shipmentUrl(S.ref, 'changes'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: $('change-type').value, text: $('change-text').value }),
    });
    dialog.close();
    await refresh(S.ref);
    S.lastChange = result;
    const newKeys = new Set(result.new_findings.map(finding => finding.key));
    const newFindings = S.findings.filter(finding => newKeys.has(finding.key));
    // A stale copy keeps its finding key when the source is revised again.
    const changedSources = new Set(result.fields.map(field => [result.shipment_ref, field.document_type, field.field].join('/')));
    const stalePaths = S.findings.filter(finding => !result.noop && finding.check === 'C1'
      && changedSources.has(finding.path_node_keys[0].split('@')[0]));
    const mine = token;
    if (stalePaths.length) {
      S.tracing = true;
      render({ layout: false });
      S.hold = await animateRipple(lin, stalePaths, () => mine !== token);
      S.tracing = false;
    } else if (newFindings.length) {
      S.sel = { type: 'finding', key: newFindings[0].key };
    }
    render({ layout: false });
    S.searchEl = await buildSearchComparison(result);
    render({ layout: false });
  }, error => {
    if (dialog.open) {
      $('change-error').textContent = error.message;
      $('change-error').hidden = false;
    } else S.error = error.message;
  });
}

function applyCorrections() {
  runAction(async () => {
    const result = await request(shipmentUrl(S.ref, 'corrections'), { method: 'POST' });
    await refresh(S.ref);
    S.corrected = { result };
    render();
  });
}

async function loadHealth() {
  try {
    const health = await request('/api/health');
    $('engine').textContent = 'Relate ' + health.engine_version;
  } catch {
    $('engine').textContent = '';
  }
}

// ------------------------------------------------------------------ wiring
$('receive-change').addEventListener('click', receiveChange);
$('apply-corrections').addEventListener('click', applyCorrections);
$('change-form').addEventListener('submit', submitChange);
$('cancel-change').addEventListener('click', () => dialog.close());
dialog.addEventListener('cancel', event => { if (S.busy) event.preventDefault(); });
$('reset-demo').addEventListener('click', () => runAction(async () => {
  await request('/api/reset', { method: 'POST' });
  await refresh(S.ref);
  S.note = 'Demo restored: every shipment is back to its original documents.';
  await loadHealth();
}));
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !dialog.open) clearView();
});
document.addEventListener('click', event => {
  // A handler may have re-rendered (and detached) the clicked button already.
  if (!event.target.isConnected || event.target.closest('.stage, .panel, .topbar, dialog, .guide')) return;
  clearView();
});

loadHealth();
runAction(() => refresh(null), error => {
  S.error = error.message;
  showEmpty('Could not load shipments', error.message);
});
