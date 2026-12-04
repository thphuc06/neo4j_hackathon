// Shipset's local review and change flow, using the response shapes in SPEC 7.8 to 7.12.

import { answerKeys, createAsk } from './ask.js';
import { createChangeDialog } from './dialog.js';
import { documentName, fieldName, LINE_FIELDS } from './lineage.js';
import { previewDetail, PREVIEW_LEAD, previewSentence, ripplePaths, staticPreviewView } from './preview.js';
import { createReissue } from './reissue.js';
import { animateRipple } from './ripple.js';
import { buildSearchComparison } from './search.js';
import { capitalise, element, humanKey, ICON, listText, plural, postJson, request, shipmentUrl } from './util.js';
import { createWorkspace } from './workspace.js';

const $ = id => document.getElementById(id);
const dialog = $('change-dialog');
const detail = $('detail');
const DEMO_SEAL_REF = 'SHP-001';

const S = {
  shipments: [], ref: null, graph: { nodes: [], edges: [] }, findings: [],
  busy: false, tracing: false, error: '', note: '',
  sel: null, hover: null, hold: null, corrected: null, lastChange: null, searchEl: null,
  readiness: new Map(), reissue: null, tab: 'ask', askStatus: null,
  filter: '', askKeys: [], askHover: null, preview: null, traceCount: 0,
  partialGraph: false, missingSource: false,
};
const onReach = n => { S.traceCount = n; renderGuide(); };
let token = 0;
let previewCount = 0;
let lin = null;

const workspace = createWorkspace({
  root: $('graph-canvas'), info: $('graph-node-info'), zoomIn: $('graph-zoom-in'),
  zoomOut: $('graph-zoom-out'), fitButton: $('graph-fit'),
  relationSelect: $('relation-filter'), onNavigate: navigateNode,
});

// ------------------------------------------------------------------ helpers
const row = key => workspace.boardOf(key)?.lineage.model?.rows.get(key);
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
ICONS.warn = ICONS.bad;
const READY_TONE = { ready: 'ok', review: 'warn', blocked: 'bad' };
const READY_LABEL = { ready: 'Ready', review: 'Review', blocked: 'Not ready' };

function staleSummary() {
  const result = S.lastChange;
  const stale = S.findings.filter(finding => finding.check === 'C1');
  const docs = new Set(stale.map(finding => finding.document_type));
  const names = listText([...new Set(result.fields.map(field => fieldName(field.field)))]);
  const what = stale.length === docs.size ? plural(docs.size, 'document') : `${plural(stale.length, 'value')} in ${plural(docs.size, 'document')}`;
  return `${what} still show${stale.length === 1 && docs.size === 1 ? 's' : ''} the old ${names}. Review them or click Apply corrections.`;
}

function tracingGuide() {
  const result = S.preview ? S.preview.result : S.lastChange;
  const names = listText([...new Set(result.fields.map(field => fieldName(field.field)))]);
  const n = S.traceCount;
  const count = n ? ` ${plural(n, 'copy', 'copies')} still show${n === 1 ? 's' : ''} the old value.` : '';
  return { tone: S.preview ? 'warn' : 'bad', text: `Tracing the old ${names} through the documents…${count}` };
}

// Blast radius of a pinned value: how far a change to it would reach, or where it came from.
function pinnedGuide(key) {
  const pinned = row(key);
  const chain = lin.chainOf(key);
  const name = capitalise(pinned.label) + ' in the ' + documentName(pinned.doc);
  if (chain.down.length) {
    const docs = new Set(chain.down.map(step => row(step.key).doc));
    const depth = Math.max(...chain.down.map(step => step.hop));
    return `${name} feeds ${plural(chain.down.length, 'value')} in ${plural(docs.size, 'document')}, ${plural(depth, 'copy step')} deep. `
      + 'Change it and every numbered value goes stale. Press Esc to clear.';
  }
  const origins = chain.up.map(row).filter(item => item && item.kind === 'value' && item.doc !== pinned.doc);
  if (origins.length) {
    return `${name} was copied from the ${documentName(origins.at(-1).doc)}`
      + `${origins.length > 1 ? `, through ${plural(origins.length - 1, 'other document')}` : ''}. Nothing copies it further. Press Esc to clear.`;
  }
  return 'Pinned. No other document copies this value. Press Esc to clear.';
}

// The readiness sentence of the open shipment (SPEC 7.11): the guidance bar starts with it.
const readinessOf = ref => S.readiness.get(ref);

function guideState() {
  const open = S.findings.length;
  if (S.error) return { tone: 'bad', text: S.error };
  if (S.preview) {
    const text = S.tracing ? tracingGuide().text : previewSentence(S.preview.result);
    return { tone: 'warn', lead: PREVIEW_LEAD, text };
  }
  if (S.tracing) return tracingGuide();
  if (S.note) return { tone: 'ok', text: S.note };
  if (S.busy) return { tone: 'info', text: 'Working…' };
  if (!S.ref) return { tone: 'info', text: 'No shipments are loaded yet.' };
  if (S.missingSource) {
    return { tone: 'info', text: 'Restart Shipset to load this source in the full graph.' };
  }
  const ready = readinessOf(S.ref);
  const lead = ready?.sentence ?? '';
  const tone = ready ? READY_TONE[ready.status] ?? 'info' : null;
  if (S.askKeys.length) return { tone: 'info', text: 'Showing the nodes the answer points to. Select a source to jump to it. Press Esc to clear.' };
  if (S.corrected) {
    const { result } = S.corrected;
    return result.noop
      ? { tone: 'info', text: result.message }
      : { tone: tone ?? 'ok', lead, text: `${lead ? '' : 'Done. '}${result.message} The corrected values and where they came from are shown in green.` };
  }
  if (S.lastChange) {
    if (S.lastChange.noop) return { tone: 'info', text: S.lastChange.message };
    if (S.findings.some(finding => finding.check === 'C1')) {
      return lead
        ? { tone: tone ?? 'bad', lead, text: 'Select a finding to see its path, or click Apply corrections.' }
        : { tone: 'bad', text: staleSummary() };
    }
  }
  if (S.sel && S.sel.type === 'value' && lin.has(S.sel.key)) return { tone: 'info', text: pinnedGuide(S.sel.key) };
  if (open) {
    return { tone: tone ?? 'bad', lead, text: lead ? 'Select a finding on the right to see where the documents disagree.' : `${S.ref} has ${plural(open, 'open finding')}. Select one on the right to see where the documents disagree.` };
  }
  return { tone: tone ?? 'ok', lead, text: 'Select a node to zoom into its connections.' };
}

function renderGuide() {
  const guide = guideState();
  $('guide').dataset.tone = guide.tone;
  $('guide-icon').innerHTML = ICONS[guide.tone];
  const text = $('guide-text');
  text.replaceChildren();
  if (guide.lead) text.append(element('b', guide.lead, 'lead'), ' ');
  text.append(guide.text);
  const context = readinessOf(S.ref)?.context;
  $('why-link').hidden = !context || Boolean(S.preview);
  if (!context || S.preview) closeWhy();
  $('guide-actions').hidden = !S.preview;
  $('preview-apply').hidden = Boolean(S.preview?.result.noop);
  $('legend').hidden = Boolean(S.preview);
}

function closeWhy() {
  $('why').hidden = true;
  $('why-link').setAttribute('aria-expanded', 'false');
}

function toggleWhy() {
  const opening = $('why').hidden;
  if (opening) $('why-text').textContent = readinessOf(S.ref)?.context ?? '';
  $('why').hidden = !opening;
  $('why-link').setAttribute('aria-expanded', String(opening));
}

// ------------------------------------------------------------------ view
function currentView() {
  if (!lin?.model) return null;
  if (S.preview) return S.preview.view ?? lin.emptyView();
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

function render() {
  workspace.render({
    filter: S.filter, relation: $('relation-filter').value, view: currentView(),
    keys: S.preview ? [] : S.askKeys, lift: S.askHover,
  });
  renderOverview();
  renderGuide();
  renderFindings();
  renderDetail();
  updateControls();
}

function setNodeRoute(key) {
  const params = new URLSearchParams(window.location.hash.slice(1));
  if (key) params.set('node', key);
  else if (params.has('node')) params.delete('node');
  else return;
  const { pathname, search } = window.location;
  window.history.replaceState(window.history.state, '', pathname + search + (params.size ? '#' + params : ''));
}

function clearGraphFocus() {
  workspace.clearTarget();
  S.askHover = null;
  setNodeRoute(null);
}

function pinRow(key) {
  if (S.busy) return;
  activateShipment(workspace.boardOf(key)?.ref);
  askCtl.clearTraceHighlight();
  const same = S.sel?.type === 'value' && S.sel.key === key;
  S.hold = null; S.corrected = null; S.note = ''; S.askKeys = []; S.askHover = null;
  clearGraphFocus();
  S.sel = same ? null : { type: 'value', key };
  S.hover = same ? key : null;
  render();
}

function selectFinding(key) {
  if (S.busy) return;
  askCtl.clearTraceHighlight();
  const same = S.sel?.type === 'finding' && S.sel.key === key;
  S.hold = null; S.corrected = null; S.hover = null; S.note = ''; S.askKeys = []; S.askHover = null;
  clearGraphFocus();
  S.sel = same ? null : { type: 'finding', key };
  render();
}

function clearView() {
  if (S.busy) return;
  askCtl.clearTraceHighlight();
  S.sel = null; S.hover = null; S.hold = null; S.corrected = null; S.note = ''; S.askKeys = []; S.askHover = null;
  S.missingSource = false;
  clearGraphFocus();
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
  const doc = workspace.boardOf(key).lineage.model.docs.get(info.doc);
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
  button.addEventListener('click', () => {
    pinRow(key);
    workspace.visit(key);
  });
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
  const explain = element('button', '', 'btn explain');
  explain.type = 'button';
  explain.innerHTML = ICON.spark;
  explain.append(element('span', 'Explain this finding'));
  explain.title = 'Why is this wrong, and where did it come from?';
  explain.addEventListener('click', () => {
    setTab('ask');
    askCtl.explain(finding);
  });
  const parts = [
    element('span', finding.check + ' · ' + finding.check_name, 'tag ' + finding.severity),
    element('h2', documentName(finding.document_type) + ' · ' + fieldName(finding.field)),
    element('p', finding.message, 'message'),
    explain,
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
  const lineage = workspace.boardOf(key).lineage;
  const doc = lineage.model.docs.get(info.doc);
  const chain = lineage.chainOf(key);
  const label = info.kind === 'prev' ? 'previous ' + info.label : info.label;
  const parts = [
    element('span', S.sel ? 'Pinned value' : 'Value', 'eyebrow'),
    element('h2', capitalise(label)),
  ];
  const sub = element('p', doc.name, 'subtitle');
  sub.append(element('span', doc.role === 'source' ? 'Source' : 'Issued', 'role ' + doc.role));
  parts.push(sub, element('div', info.raw, 'value-box'));
  const finding = workspace.boardOf(key).findings.find(item => item.about_key === key);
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
    'Shipment, document and related nodes share the same canvas.',
    'Select a node to zoom into its connections and reveal related values.',
    'Use the shipment and relationship filters to isolate connections.',
    'Drag to pan. Use Fit to return to the overview.',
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
  const hovering = !S.sel && !S.hold && !S.corrected && !S.askKeys.length && !S.preview && row(S.hover);
  if (S.preview) parts = previewDetail(S.preview.result);
  else if (S.sel?.type === 'finding' && findingByKey(S.sel.key)) parts = findingDetail(findingByKey(S.sel.key));
  else if (S.sel?.type === 'value' && lin.has(S.sel.key)) parts = valueDetail(S.sel.key);
  else if (hovering) parts = valueDetail(S.hover);
  else if (S.corrected) parts = correctionsDetail();
  else if (S.lastChange) parts = changeDetail();
  else parts = helpDetail();
  const signature = JSON.stringify([S.sel, hovering ? S.hover : '', !!S.corrected, S.lastChange?.change_key ?? '', S.busy, !!S.searchEl, S.findings.length, S.ref, S.preview?.id ?? 0]);
  if (detail.dataset.signature === signature) return;
  detail.dataset.signature = signature;
  detail.replaceChildren(...parts);
  detail.scrollTop = 0;
}

// ------------------------------------------------------------------ controls
function updateControls() {
  const changeLocked = S.busy || Boolean(S.preview);
  $('reset-demo').disabled = S.busy;
  $('preview-demo-seal').disabled = changeLocked || !workspace.board(DEMO_SEAL_REF);
  $('receive-change').disabled = changeLocked || !S.graph.nodes.some(node => node.props.role === 'source');
  $('apply-corrections').disabled = changeLocked || !S.findings.some(finding => ['C1', 'C3'].includes(finding.check));
  $('preview-apply').disabled = S.busy;
  $('preview-discard').disabled = S.busy;
  $('shipment-filter').disabled = $('relation-filter').disabled = changeLocked;
  if (dialog.open) changeDialog.updateButtons();
  for (const button of $('shipments').querySelectorAll('button')) button.disabled = S.busy;
  for (const button of document.querySelectorAll('.finding, .chain-item, .callout')) button.disabled = S.busy;
}

function renderTabs() {
  const nav = $('shipments');
  nav.replaceChildren();
  const filter = $('shipment-filter');
  filter.replaceChildren(new Option('All shipments', ''), ...S.shipments.map(item => new Option(item.ref, item.ref)));
  filter.value = S.filter;
  for (const shipment of S.shipments) {
    const ready = readinessOf(shipment.ref);
    const status = ready?.status ?? (shipment.open_findings ? 'blocked' : 'ready');
    const count = ready ? (status === 'review' ? ready.open_warnings : ready.open_errors) : shipment.open_findings;
    const button = element('button', '', 'tab');
    button.type = 'button';
    button.dataset.ref = shipment.ref;
    button.dataset.status = status;
    button.setAttribute('aria-current', String(shipment.ref === S.ref));
    const detailText = status === 'blocked' ? plural(ready?.open_errors ?? count, 'open error') : status === 'review' ? plural(ready?.open_warnings ?? count, 'open warning') : 'no open findings';
    button.title = `${READY_LABEL[status]}: ${detailText}. ${plural(shipment.documents, 'document')}.`;
    button.setAttribute('aria-label', `${shipment.ref}, ${READY_LABEL[status]}, ${detailText}`);
    button.append(element('i', '', 'rdot ' + status), element('span', shipment.ref));
    if (count) {
      const badge = element('span', String(count), 'badge ' + (status === 'review' ? 'warn' : 'bad'));
      badge.setAttribute('aria-hidden', 'true');
      button.append(badge);
    }
    button.addEventListener('click', () => navigateNode(shipment.ref, null));
    nav.append(button);
  }
}

function renderOverview() {
  const refs = workspace.refsFor(S.askKeys);
  for (const button of $('shipments').querySelectorAll('button')) {
    const { ref } = button.dataset;
    button.setAttribute('aria-current', String(ref === S.ref));
    button.dataset.highlight = String(refs.has(ref));
    button.dataset.filtered = String(Boolean(S.filter && ref !== S.filter));
    button.classList.toggle('graph-muted', refs.size > 0 && !refs.has(ref));
  }
  const active = $('active-shipment');
  active.hidden = !S.ref;
  active.textContent = S.ref ? `Editing ${S.ref}` : '';
  const evidence = $('graph-evidence');
  const keys = S.askKeys.filter(key => workspace.node(key));
  evidence.hidden = !keys.length;
  const signature = JSON.stringify(keys);
  if (evidence.dataset.signature === signature) return;
  evidence.dataset.signature = signature;
  const buttons = keys.map(key => {
    const ref = workspace.boardOf(key)?.ref;
    const text = ref && ref !== key ? `${ref} · ${humanKey(key)}` : humanKey(key);
    const button = element('button', text);
    button.type = 'button';
    button.title = key;
    button.addEventListener('click', () => navigateNode(key, { node_keys: S.askKeys }));
    return button;
  });
  evidence.replaceChildren(element('b', plural(keys.length, 'highlighted node')), ...buttons);
}

function setTab(tab) {
  S.tab = tab;
  for (const button of document.querySelectorAll('.ptab')) {
    const on = button.dataset.tab === tab;
    button.setAttribute('aria-selected', String(on));
    button.tabIndex = on ? 0 : -1;
  }
  for (const name of ['findings', 'ask', 'reissue']) $('pane-' + name).hidden = name !== tab;
  if (tab === 'ask' && askCtl) $('ask-input').focus({ preventScroll: true });
}

function showEmpty(title, message) {
  $('empty-title').textContent = title;
  $('empty-text').textContent = message;
  $('empty').hidden = !title;
}

// ------------------------------------------------------------------ data flow
const reissueView = createReissue({ root: $('reissue') });
const askCtl = createAsk({
  form: $('ask-form'), input: $('ask-input'), submitButton: $('ask-submit'), chipsEl: $('ask-chips'),
  noteEl: $('ask-note'), outEl: $('ask-out'), historyEl: $('ask-history'), scroller: $('ask-scroll'),
  host: { onResult: setAskResult, onLift: liftAskRow, onNavigate: navigateNode },
});
const changeDialog = createChangeDialog({
  dialog,
  host: { isBusy: () => S.busy, submit: submitFromDialog },
});

// An answer highlights every key it points at, with the lineage between them (SPEC 7.9).
function setAskResult(result) {
  S.askKeys = result ? answerKeys(result) : [];
  S.askHover = null;
  S.missingSource = false;
  clearGraphFocus();
  if (S.askKeys.length) { S.sel = null; S.hover = null; }
  render();
}

function liftAskRow(key) {
  if (!S.askKeys.length || S.preview) return;
  const next = S.askKeys.includes(key) ? key : null;
  if (next === S.askHover) return;
  S.askHover = next;
  render();
}

function navigateNode(key, result = null) {
  if (S.busy || S.preview) return;
  if (!workspace.node(key)) {
    if (S.partialGraph) {
      S.missingSource = true;
      renderGuide();
    }
    return;
  }
  S.missingSource = false;
  const refs = workspace.refsFor([key]);
  const ref = workspace.boardOf(key)?.ref ?? (refs.size === 1 ? refs.values().next().value : null);
  if (S.filter && !refs.has(S.filter)) {
    S.filter = '';
    $('shipment-filter').value = '';
  }
  activateShipment(ref);
  if (result) S.askKeys = [...new Set([...answerKeys(result), key])];
  S.askHover = key;
  S.sel = !result && !S.askKeys.length && row(key) ? { type: 'value', key } : null;
  S.hover = null;
  render();
  workspace.visit(key);
  setNodeRoute(key);
}

function renderPanelCounts() {
  const count = S.reissue?.documents?.length ?? 0;
  $('reissue-count').textContent = String(count);
  $('reissue-count').hidden = !count;
}

function activateShipment(ref, force = false) {
  const board = workspace.board(ref);
  if (!board || (!force && S.ref === ref)) return;
  lin = board.lineage;
  Object.assign(S, {
    ref, graph: board.graph, findings: board.findings, reissue: null,
    error: '', note: '', sel: null, hover: null, hold: null, corrected: null, lastChange: null, searchEl: null,
  });
  reissueView.render(null, ref);
  renderPanelCounts();
  document.documentElement.dataset.shipment = ref;
  const version = token;
  request(shipmentUrl(ref, 'reissue')).then(reissue => {
    if (S.ref !== ref || version !== token) return;
    S.reissue = reissue;
    reissueView.render(reissue, ref);
    renderPanelCounts();
  }).catch(() => {});
}

async function loadGraph(shipments) {
  try {
    return { graph: await request('/api/graph'), partial: false };
  } catch (error) {
    if (error.status !== 404) throw error;
  }
  // An existing server can serve updated static assets before it has the new workspace route.
  const graphs = await Promise.all((await shipments).map(({ ref }) =>
    request(shipmentUrl(ref, 'graph?history=1&lines=1'))));
  const union = name => [...new Map(graphs.flatMap(graph =>
    graph[name].map(item => [item.id, item]))).values()];
  return { graph: { nodes: union('nodes'), edges: union('edges') }, partial: true };
}

async function refresh(ref) {
  const shipmentsRequest = request('/api/shipments');
  const [shipments, readiness, { graph, partial }] = await Promise.all([
    shipmentsRequest,
    request('/api/readiness').catch(() => []),
    loadGraph(shipmentsRequest),
  ]);
  const next = shipments.some(shipment => shipment.ref === ref) ? ref : shipments[0]?.ref ?? null;
  const findings = new Map(await Promise.all(shipments.map(async ({ ref: key }) =>
    [key, await request(shipmentUrl(key, 'findings'))])));
  token++;
  Object.assign(S, {
    shipments, ref: null, graph: { nodes: [], edges: [] }, findings: [], error: '', note: '', tracing: false,
    sel: null, hover: null, hold: null, corrected: null, lastChange: null, searchEl: null,
    readiness: new Map(readiness.map(entry => [entry.ref, entry])), reissue: null,
    askKeys: [], askHover: null, preview: null, partialGraph: partial, missingSource: false,
  });
  if (!shipments.some(shipment => shipment.ref === S.filter)) S.filter = '';
  lin = null;
  workspace.load(graph, shipments, findings);
  if (next) activateShipment(next, true);
  renderTabs();
  askCtl.loadSuggestions();
  showEmpty(next ? '' : 'No shipments yet', 'Run python -m shipset build to load the demo fixtures.');
  render();
}

// Resolves to true when the action ran without an error.
async function runAction(action, reportError) {
  if (S.busy) return false;
  S.busy = true;
  updateControls();
  renderGuide();
  let ok = true;
  try {
    await action();
  } catch (error) {
    ok = false;
    if (reportError) reportError(error);
    else S.error = error.message;
  } finally {
    S.busy = false;
    S.tracing = false;
    render();
  }
  return ok;
}

function receiveChange() {
  runAction(async () => {
    let scenario;
    try {
      scenario = await request(shipmentUrl(S.ref, 'scenario'));
    } catch (error) {
      if (error.status !== 404) throw error;
    }
    changeDialog.open({ ref: S.ref, graph: S.graph, askStatus: S.askStatus }, scenario);
  });
}

function previewDemoSeal() {
  runAction(async () => {
    const { type, text } = await request(shipmentUrl(DEMO_SEAL_REF, 'scenario'));
    S.filter = $('shipment-filter').value = DEMO_SEAL_REF;
    $('relation-filter').value = '';
    activateShipment(DEMO_SEAL_REF);
    clearGraphFocus();
    await previewChange(type, text);
  });
}

// Both buttons of the dialog end here with the same {type, text}; an error goes back to the dialog.
async function submitFromDialog(kind, { type, text }) {
  let failure = null;
  await runAction(
    () => (kind === 'preview' ? previewChange(type, text) : applyChange(type, text)),
    error => { failure = error; },
  );
  if (failure) throw failure;
}

// What would this change do? The server runs it in a transaction it rolls back (SPEC 7.11).
async function previewChange(type, text) {
  const result = await postJson(shipmentUrl(S.ref, 'changes/preview'), { type, text });
  changeDialog.close();
  setTab('findings');
  closeWhy();
  S.askKeys = []; S.askHover = null;
  clearGraphFocus();
  S.preview = { id: ++previewCount, result, type, text, view: null };
  const mine = token;
  const paths = ripplePaths(result, result.findings);
  if (paths.length) {
    S.tracing = true;
    S.traceCount = 0;
    render();
    const preview = S.preview;
    const view = await animateRipple(lin, paths, () => mine !== token || S.preview !== preview, { tone: 'preview', onReach });
    if (S.preview === preview) preview.view = view;
    S.tracing = false;
  } else {
    S.preview.view = staticPreviewView(lin, result);
  }
  render();
}

function discardPreview() {
  if (!S.preview) return;
  S.preview = null;
  S.tracing = false;
  render();
}

async function applyChange(type, text) {
  const result = await postJson(shipmentUrl(S.ref, 'changes'), { type, text });
  changeDialog.close();
  await refresh(S.ref);
  setTab('findings');
  S.lastChange = result;
  const newKeys = new Set(result.new_findings.map(finding => finding.key));
  const newFindings = S.findings.filter(finding => newKeys.has(finding.key));
  // A stale copy keeps its finding key when the source is revised again.
  const stalePaths = ripplePaths(result, S.findings);
  const mine = token;
  if (stalePaths.length) {
    S.tracing = true;
    S.traceCount = 0;
    render();
    S.hold = await animateRipple(lin, stalePaths, () => mine !== token, { onReach });
    S.tracing = false;
  } else if (newFindings.length) {
    S.sel = { type: 'finding', key: newFindings[0].key };
  }
  render();
  S.searchEl = await buildSearchComparison(result);
  render();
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

async function loadAskStatus() {
  try {
    S.askStatus = await request('/api/ask/status');
  } catch {
    S.askStatus = { available: false, reason: 'no_extra', model: null, provider: null };
  }
  askCtl.setStatus(S.askStatus);
}

// ------------------------------------------------------------------ wiring
$('preview-demo-seal').addEventListener('click', previewDemoSeal);
$('receive-change').addEventListener('click', receiveChange);
$('apply-corrections').addEventListener('click', applyCorrections);
$('shipment-filter').addEventListener('change', event => {
  S.filter = event.target.value;
  activateShipment(S.filter);
  S.sel = null;
  S.hover = null;
  clearGraphFocus();
  render();
});
$('relation-filter').addEventListener('change', () => {
  S.sel = null;
  S.hover = null;
  clearGraphFocus();
  render();
});
$('preview-apply').addEventListener('click', () => {
  const preview = S.preview;
  if (preview) runAction(() => applyChange(preview.type, preview.text));
});
$('preview-discard').addEventListener('click', discardPreview);
$('why-link').addEventListener('click', toggleWhy);
$('why-close').addEventListener('click', closeWhy);
for (const button of document.querySelectorAll('.ptab')) {
  button.addEventListener('click', () => setTab(button.dataset.tab));
  button.addEventListener('keydown', event => {
    const tabs = [...document.querySelectorAll('.ptab')];
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const target = tabs[(tabs.indexOf(button) + step + tabs.length) % tabs.length];
    target.focus();
    setTab(target.dataset.tab);
  });
}
$('reset-demo').addEventListener('click', () => runAction(async () => {
  await request('/api/reset', { method: 'POST' });
  clearGraphFocus();
  await refresh(S.ref);
  S.note = 'Demo restored: every shipment is back to its original documents.';
  await loadHealth();
}));
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || dialog.open) return;
  if (!$('why').hidden) closeWhy();
  else if (S.preview) { if (!S.busy) discardPreview(); }
  else clearView();
});
document.addEventListener('click', event => {
  if (!$('why').hidden && !event.target.closest('#why, #why-link')) closeWhy();
  // A handler may have re-rendered (and detached) the clicked button already.
  if (!event.target.isConnected || event.target.closest('.center, .panel, .topbar, dialog')) return;
  clearView();
});

loadHealth();
loadAskStatus();
runAction(() => refresh(null), error => {
  S.error = error.message;
  showEmpty('Could not load shipments', error.message);
}).then(ok => {
  const key = new URLSearchParams(window.location.hash.slice(1)).get('node');
  if (ok && key) navigateNode(key);
});
