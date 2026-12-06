import { createGraphCanvas } from './graph-canvas.js?v=motion-2';
import { claimSource, formatWeight, renderEvidenceAnswer, setUploadContext, sourceLink, weightNames } from './evidence.js';
import { element, plural, postJson, request } from './util.js';
import { cellFor, linkFocus, methodName, renderLinkPanel, renderSlotFindings, resolutionItems, resolutionNote } from './resolution.js?v=links-1';

const $ = id => document.getElementById(id);
const caseSelect = $('shipment-filter');
const relationSelect = $('relation-filter');
const details = new Map();
const tabs = ['ask', 'findings', 'reissue'];
const caseLabel = item => item.vessel || (item.bill_of_lading === 'OOLU2761862930' ? 'Nhava Sheva' : item.bill_of_lading) || item.title;
const relationNames = {
  HAS_EVIDENCE: 'Case documents', STATES_SEAL: 'Seal records', STATES_WEIGHT: 'Weight records',
  STATES_AGGREGATE: 'Published figures', FOR_CONTAINER: 'Container identity',
  ON_VESSEL: 'Vessel', HAS_BAY: 'Vessel bay', PLANNED_IN: 'Planned stowage',
  STATES_SLOT: 'Figure 6 slot weights', SAME_SLOT: 'Same deck slot', FROM: 'Link decisions',
  TO: 'Linked container',
};
const examples = [
  'Why is TCNU7936445 a weight discrepancy candidate?',
  'Compare the NTSB weight case with the Nhava Sheva seal conflict.',
  'Compare the scope of the NTSB and MAIB weight investigations.',
];
let cases = [];
let caseKey = '';
let highlight = [];
let comparisons = [];
let trace = null;
let activeTab = 'ask';
let asking = false;
let inspected = null;
let data;
let adjudicatorReady = false;

function caseLayout({ groups }, dimensions) {
  const positions = new Map();
  const columns = [{ x: 0, y: 0 }, { x: 1060, y: 0 }];
  const layers = [
    { labels: ['EvidenceCase', 'EvidenceVessel', 'EvidenceBay'], spacing: 202 },
    { labels: ['EvidenceDocument'], spacing: 168 },
    { labels: ['WeightObservation', 'SealObservation', 'AggregateObservation', 'SlotObservation'], spacing: 158 },
    { labels: ['Decision'], spacing: 158 },
    { labels: ['EvidenceContainer'], spacing: 141 },
  ];
  for (const group of [...groups].sort((a, b) => b.length - a.length)) {
    const column = columns[0].y <= columns[1].y ? columns[0] : columns[1];
    let y = column.y;
    for (const { labels, spacing } of layers) {
      const layer = group.filter(node => labels.includes(node.label));
      const perRow = group.length > 40 ? Math.floor(1010 / spacing) : 5;
      for (let start = 0; start < layer.length; start += perRow) {
        const row = layer.slice(start, start + perRow);
        row.forEach((node, index) => positions.set(node.key, {
          x: column.x + (index - (row.length - 1) / 2) * spacing, y, ...dimensions(node),
        }));
        y += 46;
      }
      if (layer.length) y += 18;
    }
    column.y = y + 108;
  }
  return positions;
}

const canvas = createGraphCanvas({
  root: $('graph-canvas'), info: $('graph-node-info'), zoomIn: $('graph-zoom-in'),
  zoomOut: $('graph-zoom-out'), fitButton: $('graph-fit'), onNavigate: inspectNode, layout: caseLayout,
  onClear: clearGraphSelection, onDragStart: () => { inspected = null; highlight = []; }, draggable: true,
});

function buildGraph() {
  const nodes = new Map(), edges = new Map(), incident = new Map(), owners = new Map(), groups = [];
  for (const detail of details.values()) {
    const byId = new Map(), group = [];
    for (const node of detail.graph.nodes) {
      if (!node.key) continue;
      byId.set(node.id, node);
      if (!nodes.has(node.key)) {
        nodes.set(node.key, node);
        owners.set(node.key, new Set());
        incident.set(node.key, new Set());
        group.push(node);
      }
      owners.get(node.key).add(detail.case.key);
    }
    for (const edge of detail.graph.edges) {
      const from = byId.get(edge.source), to = byId.get(edge.target);
      if (!from || !to) continue;
      edges.set(edge.id, { ...edge, from, to });
      incident.get(from.key).add(to.key);
      incident.get(to.key).add(from.key);
    }
    groups.push(group);
  }
  data = { nodes, edges: [...edges.values()], incident, owners, groups };
  const prior = relationSelect.value;
  const types = [...new Set(data.edges.map(edge => edge.type))].sort();
  relationSelect.replaceChildren(new Option('All relationships', ''),
    ...types.map(type => new Option(relationNames[type] || type, type)));
  if (types.includes(prior)) relationSelect.value = prior;
  canvas.load(data);
}

function draw() {
  canvas.draw({ filter: caseKey, relation: relationSelect.value, keys: highlight, comparisons, trace });
}

function scope() {
  return caseKey ? [details.get(caseKey)] : [...details.values()];
}

function findings(detail) {
  const items = resolutionItems(detail);
  for (const container of detail.containers) {
    if (!['mismatch', 'conflicting_observations', 'conflicting_declarations'].includes(container.status)) continue;
    items.push({ title: container.container_no, summary: container.status === 'mismatch' ? 'Seal mismatch' : 'Source records disagree',
      records: container.claims, candidate: false });
  }
  const reported = detail.aggregates.find(item => item.measure === 'containers_with_incorrect_vgm');
  if (reported) {
    const comparison = detail.aggregates.filter(item => /^(planned|shipper)_vgm_/.test(item.measure));
    items.push({ title: `${reported.value} incorrect planned VGM entries`, summary: 'Confirmed by the investigation',
      records: [reported, ...comparison], candidate: false });
  }
  for (const item of [...detail.weight_findings, ...detail.weight_candidates]) {
    const candidate = item.status.startsWith('candidate');
    const gap = formatWeight(Math.abs(item.delta_kg));
    const linked = item.planned_vgm.match === 'decision';
    items.push({ title: item.container_no, candidate, records: [item.gross_cargo_weight, item.planned_vgm],
      linkCell: cellFor(detail, item.planned_vgm.key),
      summary: linked ? `Linked · ${methodName(item.planned_vgm.decision_method)} · ${gap} difference`
        : `${candidate ? 'Review candidate' : 'Planned VGM'} · ${gap} difference`,
      comparison: {
        a: item.gross_cargo_weight.key, b: item.planned_vgm.key, tone: candidate ? 'preview' : 'bad',
        caption: {
          mark: candidate ? `${gap} · Review only` : `${gap} difference`,
          text: candidate ? 'Possible match between the bill of lading and the partial plan identifier' : 'Cargo weight compared with planned VGM',
        },
      } });
  }
  return items;
}

function setTab(tab) {
  activeTab = tab;
  for (const id of tabs) {
    $('tab-' + id).setAttribute('aria-selected', String(id === tab));
    $('tab-' + id).tabIndex = id === tab ? 0 : -1;
    $('pane-' + id).hidden = id !== tab;
  }
}

function recordLabel(record) {
  if (record.measure) return `${record.label} · ${record.value} ${record.unit || ''}`.trim();
  if (record.basis) return `${weightNames[record.basis] || 'Weight'} · ${formatWeight(record.kg)}`;
  return `${record.role === 'declared' ? 'Declared' : 'Observed'} seal · ${record.seal_no}`;
}

function showRecords(target, heading, records, detail, hint) {
  const docs = new Map(detail.documents.map(doc => [doc.key, doc]));
  const list = element('ul', '', 'workspace-records');
  for (const record of records) {
    const item = element('li');
    item.append(element('strong', recordLabel(record)), claimSource(record, docs));
    if (record.evidence) item.append(element('p', record.evidence, 'evidence-status'));
    list.append(item);
  }
  target.replaceChildren(element('h3', heading));
  if (hint) target.append(element('p', hint, 'evidence-status'));
  target.append(list);
}

function focusRecords(recordKeys, comparison) {
  inspected = null;
  if (!comparison) clearTrace();
  highlight = recordKeys.filter(key => data.nodes.has(key));
  comparisons = comparison ? [comparison] : [];
  canvas.clearFocus();
  relationSelect.value = '';
  draw();
  canvas.fitKeys(highlight);
}

function clearGraphSelection() {
  inspected = null;
  highlight = [];
  if (!trace) comparisons = [];
  canvas.clearFocus({ preserveCamera: true });
  const selected = $('workspace-selected');
  if (selected) selected.hidden = true;
  draw();
}

function clearTrace() {
  if (!trace) return;
  trace = null;
  $('trace-vgm').textContent = 'Trace VGM example';
  $('trace-vgm').setAttribute('aria-pressed', 'false');
  renderGuide();
}

function openLink(cell, detail) {
  clearTrace();
  const { keys, comparison } = linkFocus(cell);
  focusRecords(keys, comparison);
  const target = $('detail');
  target.replaceChildren();
  renderLinkPanel(target, cell, detail, {
    canAdjudicate: () => adjudicatorReady,
    onSaved: updated => {
      details.set(updated.case.key, updated);
      buildGraph();
      renderFindings();
      renderGuide();
      const next = cellFor(updated, cell.key);
      if (next) openLink(next, updated);
    },
  });
}

function openFinding(item, detail, isolate = false) {
  if (item.slotFindings) {
    clearTrace();
    focusRecords(item.slotFindings.flatMap(slot => [slot.plan_key, slot.slot_key]));
    $('detail').replaceChildren();
    renderSlotFindings($('detail'), item.slotFindings);
    return;
  }
  if (item.linkCell && !item.records.length) {
    openLink(item.linkCell, detail);
    return;
  }
  clearTrace();
  if (isolate) {
    const [cargo, plan] = item.records;
    trace = new Map([
      [cargo.document_key, { x: -162, y: -90 }], [plan.document_key, { x: 162, y: -90 }],
      [cargo.key, { x: -162, y: 65 }], [plan.key, { x: 162, y: 65 }],
    ]);
    canvas.resetTrace();
    $('trace-vgm').textContent = 'Show case graph';
    $('trace-vgm').setAttribute('aria-pressed', 'true');
    renderGuide();
  }
  focusRecords(item.records.flatMap(record => [record.key, record.document_key]), item.comparison);
  showRecords($('detail'), item.title, item.records, detail,
    item.candidate ? 'The plan identifier is partial. Confirm the container before using the comparison.' : item.summary);
  if (item.linkCell) {
    renderLinkPanel($('detail'), item.linkCell, detail, {
      canAdjudicate: () => adjudicatorReady,
      onSaved: updated => {
        details.set(updated.case.key, updated);
        buildGraph();
        renderFindings();
        renderGuide();
        const next = cellFor(updated, item.linkCell.key);
        if (next) openLink(next, updated);
      },
    });
  }
}

function renderFindings() {
  const items = scope().flatMap(detail => findings(detail).map(item => ({ ...item, detail })));
  $('finding-count').textContent = items.length;
  $('finding-count').hidden = items.length === 0;
  const candidates = items.filter(item => item.candidate).length;
  const links = scope().map(resolutionNote).filter(Boolean);
  $('findings-note').textContent = (items.length
    ? `${plural(items.length - candidates, 'finding')} · ${plural(candidates, 'review candidate')}`
    : 'No findings in this view.') + (links.length ? ` · ${links.join(' · ')}` : '');
  $('findings').replaceChildren(...items.map(item => {
    const row = element('li');
    const button = element('button', '', 'workspace-finding');
    button.type = 'button';
    button.dataset.candidate = item.candidate;
    button.dataset.finding = item.title;
    button.append(element('strong', item.title), element('span', item.summary));
    button.addEventListener('click', () => openFinding(item, item.detail));
    row.append(button);
    return row;
  }));
  $('detail').replaceChildren();
}

function renderSources() {
  const panel = $('reissue');
  const selected = element('section', '', 'workspace-selected');
  selected.id = 'workspace-selected';
  selected.hidden = true;
  panel.replaceChildren(selected);
  for (const detail of scope()) {
    const section = element('section', '', 'workspace-sources');
    section.append(element('h3', caseLabel(detail.case)));
    const list = element('ul');
    for (const doc of detail.documents) {
      const item = element('li');
      const button = element('button', doc.name, 'linkish');
      button.type = 'button';
      button.addEventListener('click', () => inspectNode(doc.key));
      item.append(button);
      if (doc.source_url) item.append(sourceLink(doc, 'PDF'));
      list.append(item);
    }
    section.append(list);
    panel.append(section);
  }
}

function inspectNode(key) {
  const node = data?.nodes.get(key);
  if (!node) return;
  if (node.label === 'EvidenceCase') {
    selectCase(key);
    return;
  }
  if (inspected === key) {
    clearGraphSelection();
    return;
  }
  const detail = details.get(caseKey) || details.get([...data.owners.get(key)][0]);
  if (node.label === 'Decision' || node.label === 'SlotObservation') {
    const cell = cellFor(detail, key);
    if (cell) {
      setTab('findings');
      openLink(cell, detail);
      return;
    }
  }
  inspected = key;
  highlight = [];
  draw();
  canvas.visit(key, { zoom: false });
  setTab('reissue');
  const pane = $('workspace-selected');
  pane.hidden = false;
  const records = [...detail.weights, ...detail.aggregates, ...detail.containers.flatMap(item => item.claims)];
  const props = node.props;
  const matches = records.filter(record => record.key === key || record.document_key === key
    || (node.label === 'EvidenceContainer' && (record.container_no || record.container_id) === props.number));
  const label = props.name || props.label || props.number || props.container_id || props.seal_no || node.label;
  if (matches.length) showRecords(pane, label, matches, detail);
  else pane.replaceChildren(element('h3', label));
  if (props.source_url) pane.append(sourceLink(props, 'Open source PDF'));
  if (props.source_note) pane.append(element('p', props.source_note, 'evidence-status'));
  $('pane-reissue').scrollTop = 0;
}

function renderNavigation() {
  $('shipments').replaceChildren(...cases.map(item => {
    const button = element('button', '', 'tab');
    button.type = 'button';
    button.dataset.highlight = String(caseKey === item.key);
    button.setAttribute('aria-pressed', String(caseKey === item.key));
    button.append(element('span', caseLabel(item)),
      element('span', plural(details.get(item.key).documents.length, 'source'), 'workspace-case-count'));
    button.addEventListener('click', () => selectCase(item.key === caseKey ? '' : item.key));
    return button;
  }));
}

function renderGuide() {
  if (trace) {
    $('guide-text').textContent = '2 sources · 2 weight records · Review candidate';
    return;
  }
  const selected = scope();
  const count = selected.reduce((sum, item) => [sum[0] + item.graph.nodes.length,
    sum[1] + item.graph.edges.length, sum[2] + item.documents.length], [0, 0, 0]);
  $('guide-text').textContent = `${plural(selected.length, 'case')} · ${plural(count[2], 'source')} · ${plural(count[0], 'node')} · ${plural(count[1], 'relationship')}`;
}

function selectCase(key) {
  caseKey = details.has(key) ? key : '';
  caseSelect.value = caseKey;
  highlight = [];
  inspected = null;
  comparisons = [];
  clearTrace();
  canvas.clearFocus();
  canvas.resetCamera();
  draw();
  const url = new URL(location.href);
  url.searchParams.delete('evidence');
  if (url.hash.startsWith('#node=')) url.hash = '';
  if (caseKey) url.searchParams.set('case', caseKey);
  else url.searchParams.delete('case');
  history.replaceState(history.state, '', url);
  renderNavigation();
  renderFindings();
  renderSources();
  renderGuide();
  setUploadContext(caseKey ? details.get(caseKey).case : null, cases);
}

async function initialize() {
  const existing = new URLSearchParams(location.search).get('case');
  try {
    cases = await request('/api/evidence/cases');
    const graphs = await Promise.all(cases.map(item => request(`/api/evidence/cases/${encodeURIComponent(item.key)}`)));
    for (const detail of graphs) details.set(detail.case.key, detail);
    caseSelect.replaceChildren(new Option('All cases', ''), ...cases.map(item => new Option(caseLabel(item), item.key)));
    buildGraph();
    selectCase(existing);
    $('trace-vgm').hidden = !details.has('public:DCA24FM023');
    if (!cases.length) $('guide-text').textContent = 'Upload a document to create a case.';
  } catch (error) {
    $('guide-text').textContent = `Unable to load cases. ${error.message}`;
  }
}

$('workspace-title').textContent = 'Evidence graph';
$('guide-text').textContent = 'Loading cases…';
$('graph-canvas').setAttribute('aria-label', 'Real evidence network');
$('ask-input').placeholder = 'Ask about the real cases…';
$('shipments').setAttribute('aria-label', 'Jump to an evidence case');
$('legend').replaceChildren(...[['case', 'Case'], ['iss', 'Document'], ['src', 'Vessel or bay'],
  ['aggregate', 'Published figure'], ['cargo', 'Cargo'], ['vgm', 'Planned VGM'], ['slot', 'Figure 6 slot'],
  ['decision', 'Link decision']].map(([tone, label]) => {
  const item = element('span');
  item.append(element('i', '', `dot ${tone}`), label);
  return item;
}));
caseSelect.addEventListener('change', () => selectCase(caseSelect.value));
relationSelect.addEventListener('change', () => {
  highlight = [];
  inspected = null;
  comparisons = [];
  clearTrace();
  canvas.clearFocus();
  canvas.resetCamera();
  draw();
});
$('graph-fit').addEventListener('click', () => {
  highlight = [];
  inspected = null;
  comparisons = [];
  clearTrace();
  canvas.resetCamera();
  draw();
});
$('graph-reset-layout').addEventListener('click', () => { clearGraphSelection(); canvas.resetLayout(); });
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('evidence-dialog').open) clearGraphSelection();
});
$('trace-vgm').addEventListener('click', () => {
  if (trace) { selectCase(caseKey); return; }
  const detail = details.get('public:DCA24FM023');
  if (!detail) return;
  const example = findings(detail).find(item => item.title === 'TCNU7936445' && item.comparison);
  if (!example) return;
  selectCase(detail.case.key);
  setTab('findings');
  openFinding(example, detail, true);
  $('findings').querySelector('[data-finding="TCNU7936445"]')?.scrollIntoView({ block: 'nearest' });
});
for (const tab of tabs) {
  const trigger = $('tab-' + tab);
  trigger.addEventListener('click', () => setTab(tab));
  trigger.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const next = tabs[(tabs.indexOf(activeTab) + step + tabs.length) % tabs.length];
    setTab(next);
    $('tab-' + next).focus();
  });
}

window.addEventListener('shipset:evidence-saved', ({ detail }) => {
  details.set(detail.case.key, detail);
  if (!cases.some(item => item.key === detail.case.key)) {
    cases.push(detail.case);
    caseSelect.add(new Option(caseLabel(detail.case), detail.case.key));
  }
  buildGraph();
  selectCase(detail.case.key);
  setTab('reissue');
});

async function enableAsk() {
  const note = $('ask-note');
  try {
    const status = await request('/api/evidence/status');
    if (!status.available) throw new Error('Configure the Anthropic API key to ask about the graph.');
    adjudicatorReady = true;
    $('ask-input').disabled = $('ask-submit').disabled = false;
    const box = $('ask-chips');
    box.hidden = false;
    for (const question of examples) {
      const button = element('button', question, 'linkish');
      button.type = 'button';
      button.addEventListener('click', () => { $('ask-input').value = question; $('ask-input').focus(); });
      box.append(button);
    }
  } catch (error) {
    note.textContent = error.message;
    note.hidden = false;
  }
}

$('ask-form').addEventListener('submit', async event => {
  event.preventDefault();
  const question = $('ask-input').value.trim();
  if (!question || asking) return;
  asking = true;
  $('ask-submit').disabled = true;
  const target = $('ask-out');
  target.textContent = 'Looking up evidence…';
  try {
    const result = await postJson('/api/evidence/ask', { question, case_key: caseKey || null });
    renderEvidenceAnswer(target, result, selectCase);
    const citedKeys = Object.keys(result.sources).filter(key => data?.nodes.has(key));
    if (citedKeys.length) {
      if (caseKey && citedKeys.some(key => !data.owners.get(key).has(caseKey))) selectCase('');
      focusRecords(citedKeys);
    }
  } catch (error) {
    target.textContent = error.message;
  } finally {
    asking = false;
    $('ask-submit').disabled = false;
  }
});

void initialize();
void enableAsk();
