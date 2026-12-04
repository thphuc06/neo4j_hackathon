// Shipset's local review and change flow, using the response shapes in SPEC 7.8.

import {
  clearPath,
  createGraph,
  DOCUMENT_NAMES,
  fieldName,
  fitGraph,
  renderGraph,
  showCorrectedPath,
  showFindingPath,
} from './graph.js';
import { animateRipple } from './ripple.js';
import { clearSearchComparison, showSearchComparison } from './search.js';

const $ = id => document.getElementById(id);
const picker = $('shipment-select');
const options = $('shipment-options');
const dialog = $('change-dialog');
const detail = $('detail');
const graphNote = $('graph-note');
const cy = createGraph($('cy'), inspectGraphElement);
const LINE_FIELDS = {
  total_cartons: 'cartons',
  net_weight_kg: 'net_kg_raw',
  gross_weight_kg: 'gross_kg_raw',
};

let selectedRef = null;
let shipments = [];
let graph = { nodes: [], edges: [] };
let findings = [];
let busy = false;

async function request(url, options) {
  const response = await fetch(url, options);
  const body = await response.json();
  if (!response.ok) {
    const error = new Error(body.detail || response.statusText);
    error.status = response.status;
    throw error;
  }
  return body;
}

function shipmentUrl(ref, route) {
  return '/api/shipments/' + encodeURIComponent(ref) + '/' + route;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function valuesList(rows, card = false) {
  const list = element('dl', '', card ? 'values value-card' : 'values');
  for (const [name, value] of rows) {
    list.append(element('dt', name), element('dd', typeof value === 'object' ? JSON.stringify(value) : String(value)));
  }
  return list;
}

function documentName(type) {
  return DOCUMENT_NAMES[type] ?? type;
}

function showEmpty(title, message) {
  $('empty-title').textContent = title;
  $('empty-text').textContent = message;
  $('empty').hidden = !title;
}

function showStatus(message, error = false, id = 'action-status') {
  const status = $(id);
  status.textContent = message;
  status.hidden = !message;
  status.classList.toggle('error', error);
}

function showDefaultDetail() {
  detail.replaceChildren(
    element('h3', 'Inspect a document or value'),
    element('p', 'Select a finding to see its values, lineage path, and Cypher query.', 'muted'),
  );
  graphNote.textContent = 'Select a value or a connection to inspect it.';
}

function selectFinding(finding) {
  $('search-comparison')?.removeAttribute('open');
  showFindingPath(cy, finding);
  for (const button of $('findings').querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.key === finding.key));
  }
  const values = [['Stated value', finding.says]];
  if (finding.expected !== null) values.push(['Expected value', finding.expected]);
  if (finding.check === 'C3') {
    const keys = new Set(finding.path_node_keys);
    for (const node of graph.nodes) {
      if (node.label !== 'Line' || !keys.has(node.key)) continue;
      const value = node.props[LINE_FIELDS[finding.field]];
      const [, type] = node.key.split('/');
      values.push([documentName(type) + ' · line ' + node.props.no, value]);
    }
  }
  const query = element('details', '');
  query.open = true;
  const code = element('pre', '');
  code.append(element('code', finding.cypher.trim()));
  query.append(element('summary', 'Cypher query'), code);
  detail.replaceChildren(
    element('span', finding.check + ' · ' + finding.check_name, 'finding-tag ' + finding.severity),
    element('h3', documentName(finding.document_type)),
    element('p', finding.message),
    valuesList(values, true),
    query,
  );
  graphNote.textContent = finding.check === 'C3'
    ? 'Dashed links connect the total and lines to their documents.'
    : 'Highlighted evidence for ' + fieldName(finding.field) + '.';
}

function inspectGraphElement(target) {
  if (busy) return;
  clearPath(cy);
  for (const button of $('findings').querySelectorAll('button')) button.setAttribute('aria-pressed', 'false');
  if (!target) {
    showDefaultDetail();
    return;
  }
  const data = target.data();
  const properties = Object.entries(data.props ?? {}).filter(([key]) => key !== 'key')
    .map(([key, value]) => [fieldName(key), value]);
  if (target.isEdge()) properties.unshift(['From', target.source().data('name')], ['To', target.target().data('name')]);
  detail.replaceChildren(
    element('h3', target.isNode() ? data.name : data.type),
    valuesList(properties, true),
  );
  graphNote.textContent = 'Select a value or a connection to inspect it.';
}

function renderFindings() {
  const list = $('findings');
  list.replaceChildren();
  for (const finding of findings) {
    const item = element('li', '');
    const button = element('button', '', 'finding ' + finding.severity);
    button.type = 'button';
    button.disabled = busy;
    button.dataset.key = finding.key;
    button.setAttribute('aria-pressed', 'false');
    button.append(
      element('span', documentName(finding.document_type), 'finding-name'),
      element('span', finding.check_name + ' · ' + fieldName(finding.field), 'finding-meta'),
    );
    button.addEventListener('click', () => selectFinding(finding));
    item.append(button);
    list.append(item);
  }
  $('finding-count').textContent = findings.length;
  $('finding-count').hidden = !selectedRef;
  $('findings-note').textContent = selectedRef && !findings.length ? 'No open findings.' : '';
}

function setPickerOpen(open) {
  options.hidden = !open;
  picker.setAttribute('aria-expanded', String(open));
}

function renderPicker() {
  const selected = shipments.find(shipment => shipment.ref === selectedRef);
  $('shipment-name').textContent = selected?.ref ?? (shipments.length ? 'Select shipment' : 'No shipments');
  $('shipment-info').textContent = selected ? selected.documents + ' documents' : '';
  options.replaceChildren();
  for (const shipment of shipments) {
    const item = element('li', '');
    const button = element('button', shipment.ref);
    button.type = 'button';
    button.setAttribute('aria-current', String(shipment.ref === selectedRef));
    button.append(element('span', shipment.documents + ' docs · ' + shipment.open_findings + ' open', 'option-meta'));
    button.addEventListener('click', () => {
      setPickerOpen(false);
      if (shipment.ref !== selectedRef) runAction(async () => {
        showStatus('');
        await refresh(shipment.ref);
      });
    });
    item.append(button);
    options.append(item);
  }
}

function updateControls() {
  picker.disabled = busy || !shipments.length;
  $('reset-demo').disabled = busy;
  $('receive-change').disabled = busy || !graph.nodes.some(node => node.props.role === 'source');
  $('apply-corrections').disabled = busy || !findings.some(finding => ['C1', 'C3'].includes(finding.check));
  $('fit-graph').disabled = !graph.nodes.length;
  $('submit-change').disabled = busy;
  $('cancel-change').disabled = busy;
  for (const button of $('findings').querySelectorAll('button')) button.disabled = busy;
}

async function refresh(ref, reloadShipments = false) {
  const nextShipments = reloadShipments ? await request('/api/shipments') : shipments;
  const nextRef = nextShipments.some(shipment => shipment.ref === ref) ? ref : nextShipments[0]?.ref;
  const [nextGraph, nextFindings] = nextRef ? await Promise.all([
    request(shipmentUrl(nextRef, 'graph')),
    request(shipmentUrl(nextRef, 'findings')),
  ]) : [{ nodes: [], edges: [] }, []];

  selectedRef = nextRef;
  shipments = nextShipments;
  graph = nextGraph;
  findings = nextFindings;
  renderPicker();
  renderGraph(cy, graph);
  renderFindings();
  clearSearchComparison();
  showDefaultDetail();
  showEmpty(!selectedRef ? 'No shipments yet' : '', 'Run python -m shipset build to load the demo fixtures.');
}

async function runAction(action, reportError) {
  if (busy) return;
  busy = true;
  updateControls();
  try {
    await action();
  } catch (error) {
    if (reportError) reportError(error);
    else showStatus(error.message, true);
  } finally {
    busy = false;
    updateControls();
  }
}

function receiveChange() {
  runAction(async () => {
    showStatus('');
    showStatus('', false, 'change-error');
    let scenario;
    try {
      scenario = await request(shipmentUrl(selectedRef, 'scenario'));
    } catch (error) {
      if (error.status !== 404) throw error;
    }
    const sources = graph.nodes.filter(node => node.label === 'Document' && node.props.role === 'source');
    $('change-type').replaceChildren(...sources.map(node => new Option(documentName(node.props.type), node.props.type)));
    if (scenario) $('change-type').value = scenario.type;
    $('change-text').value = scenario?.text ?? '';
    $('change-shipment').textContent = selectedRef;
    dialog.showModal();
  });
}

function submitChange(event) {
  event.preventDefault();
  runAction(async () => {
    showStatus('', false, 'change-error');
    const result = await request(shipmentUrl(selectedRef, 'changes'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: $('change-type').value, text: $('change-text').value }),
    });
    dialog.close();
    showStatus(result.message);
    await refresh(selectedRef, true);
    const newKeys = new Set(result.new_findings.map(finding => finding.key));
    const newFindings = findings.filter(finding => newKeys.has(finding.key));
    // A stale copy keeps its finding key when the source is revised again.
    const changedSources = new Set(result.fields.map(field =>
      [result.shipment_ref, field.document_type, field.field].join('/')
    ));
    const stalePaths = findings.filter(finding => !result.noop && finding.check === 'C1'
      && changedSources.has(finding.path_node_keys[0].split('@')[0]));
    if (stalePaths.length) {
      graphNote.textContent = 'Tracing changed source values to stale copies…';
      await animateRipple(cy, stalePaths);
      graphNote.textContent = 'Highlighted paths link changed source values to stale copies.';
    } else if (newFindings.length) {
      selectFinding(newFindings[0]);
    }
    await showSearchComparison(detail, result);
  }, error => showStatus(error.message, true, dialog.open ? 'change-error' : 'action-status'));
}

function applyCorrections() {
  runAction(async () => {
    const result = await request(shipmentUrl(selectedRef, 'corrections'), { method: 'POST' });
    showStatus(result.message);
    await refresh(selectedRef, true);
    if (!result.noop) {
      const highlighted = showCorrectedPath(cy, selectedRef, result.fields);
      const corrected = result.fields.map(field => [
        documentName(field.document_type) + ' · ' + fieldName(field.field),
        field.old + ' → ' + field.new,
      ]);
      detail.replaceChildren(
        element('h3', 'Corrections applied', 'corrected'),
        element('p', result.message),
      );
      if (corrected.length) detail.append(valuesList(corrected, true));
      if (result.lines.length) {
        const list = element('ul', '', 'corrected-lines');
        for (const line of result.lines) {
          list.append(element('li', documentName(line.document_type) + ' · line ' + line.no));
        }
        detail.append(list);
      }
      if (highlighted) graphNote.textContent = 'Corrected lineage is highlighted in green.';
      else if (result.lines.length) graphNote.textContent = 'Corrected lines are listed in Evidence.';
    }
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

picker.addEventListener('click', () => setPickerOpen(options.hidden));
document.addEventListener('click', event => {
  if (!event.target.closest('.shipment-picker')) setPickerOpen(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !options.hidden) {
    setPickerOpen(false);
    picker.focus();
  }
});
$('fit-graph').addEventListener('click', () => fitGraph(cy));
$('receive-change').addEventListener('click', receiveChange);
$('apply-corrections').addEventListener('click', applyCorrections);
$('change-form').addEventListener('submit', submitChange);
$('cancel-change').addEventListener('click', () => dialog.close());
dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
$('reset-demo').addEventListener('click', () => runAction(async () => {
  await request('/api/reset', { method: 'POST' });
  await refresh(selectedRef, true);
  showStatus('Demo restored.');
  await loadHealth();
}));

loadHealth();
runAction(() => refresh(null, true), error => {
  $('shipment-name').textContent = 'Unavailable';
  showEmpty('Could not load shipments', error.message);
});
