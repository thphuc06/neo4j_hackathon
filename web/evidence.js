import { element, plural, postJson, request } from './util.js';

const get = id => document.getElementById(id);
const dialog = get('evidence-dialog');
const fileInput = get('evidence-file');
const extractButton = get('extract-evidence');
const providerStatus = get('evidence-provider-status');
const review = get('evidence-review');
const reviewForm = get('evidence-review-form');
const reviewRows = get('evidence-review-rows');
const reviewStatus = get('evidence-review-status');
const documentType = get('evidence-document-type');
const casePick = get('evidence-case-pick');
const saveButton = get('save-evidence');
const preview = get('evidence-preview');
const evidenceBasis = get('evidence-basis');
const weightControls = get('evidence-weight-controls');
const weightTarget = get('evidence-weight-target');
const weightCase = get('evidence-weight-case');
const vesselInput = get('evidence-vessel');
const bayInput = get('evidence-bay');
const referenceList = get('evidence-reference-list');
const triageBanner = get('evidence-triage');
const basisBanner = get('evidence-basis-banner');
const basisAck = get('evidence-basis-ack');
const rejectedPanel = get('evidence-rejected');
const targetRadios = [...reviewForm.querySelectorAll('[name=weight-target]')];

const CASES_URL = '/api/evidence/cases';
// Section 2 of docs/document-generalization.md. `seals` and `weights` mark where a type can be saved.
const documentTypes = [
  ['bill_of_lading', 'Bill of lading', true, true],
  ['shipping_instruction', 'Shipping instruction', true, true],
  ['packing_list', 'Packing list', true, true],
  ['vgm_declaration', 'VGM declaration', true, true],
  ['equipment_interchange_receipt', 'Equipment interchange receipt', true, true],
  ['terminal_incident_report', 'Terminal incident report', true, true],
  ['terminal_operations_email', 'Terminal operations email', true, true],
  ['customs_examination_report', 'Customs examination report', true, true],
  ['weighbridge_ticket', 'Weighbridge ticket', false, true],
  ['stowage_plan', 'Stowage plan', false, true],
  ['commercial_invoice', 'Commercial invoice', true, true],
  ['unsupported', 'Unsupported document', false, false],
];
export const documentNames = Object.fromEntries(documentTypes.map(([value, label]) => [value, label]));
export const weightNames = {
  gross_cargo_weight: 'Gross cargo weight',
  planned_vgm: 'Planned VGM',
  verified_vgm: 'Shipper-provided VGM',
  weighed_gross_mass: 'Weighed gross mass',
};
export const partyNames = {
  carrier: 'Carrier', shipper: 'Shipper', customs: 'Customs', terminal: 'Terminal', unknown: 'Unknown',
};
export const referenceNames = {
  bill_of_lading: 'Bill of lading', booking: 'Booking', shipping_bill: 'Shipping bill',
  bill_of_entry: 'Bill of entry', manifest: 'Manifest (IGM)', invoice: 'Invoice', other: 'Other',
};
export const referenceShortNames = {
  bill_of_lading: 'B/L', booking: 'Booking', shipping_bill: 'SB', bill_of_entry: 'BoE',
  manifest: 'IGM', invoice: 'Invoice', other: 'Ref',
};
// Mirrors WARNING_TEXT in shipset/evidence_normalize.py; the server computes the codes.
export const warningText = {
  check_digit: 'The ISO 6346 check digit does not match; confirm the container number.',
  ambiguous_amount: 'A single separator followed by three digits can mean thousands or decimals; '
    + 'it was read as thousands. Confirm the amount.',
  ambiguous_unit: "The unit 'tons' can mean metric, short or long tons; it was read as 1,000 kg "
    + 'per ton. Confirm the unit.',
};
const scopeNames = { container: 'Per container', single_container_total: 'Single-container total' };
const linkedByNames = {
  reviewer: 'Linked by your choice',
  container: 'Linked by shared containers',
  new: 'New case · no existing case matched this document’s references or containers',
};
const toolNames = {
  list_real_cases: 'Find cases', inspect_real_case: 'Inspect case',
  trace_container: 'Trace container', read_case_source: 'Read source',
};
const fileTypes = { pdf: 'application/pdf', jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png' };
const unavailableMessages = {
  no_key: 'Set ANTHROPIC_API_KEY and restart Shipset to enable uploads.',
  no_extra: 'Install the optional Anthropic dependency to enable uploads.',
};

let available = false;
let openSession = 0;
let pendingExtraction;
let draft;
let previewUrl;
let workspaceCase;
let workspaceCases = [];

export function setUploadContext(activeCase, cases) {
  workspaceCase = activeCase;
  workspaceCases = cases;
}

const isShipmentCase = item => item?.kind === 'upload'
  && (item.key.startsWith('upload:') || item.key.startsWith('upload-ref:'));

function notice(node, text, error = false) {
  node.textContent = text;
  node.classList.toggle('evidence-error', error);
}

export function linkNote(saved, sentReferences = []) {
  const how = saved?.linked_by;
  if (!how) return '';
  if (how === 'reference') {
    return sentReferences.some(item => item.kind === 'bill_of_lading')
      ? 'Linked by bill of lading reference' : 'Linked by shared reference';
  }
  return linkedByNames[how] || '';
}

export function sourceLink(document, label) {
  let url;
  try { url = new URL(document?.source_url); } catch { return element('span', label); }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') return element('span', label);
  const link = element('a', label);
  link.href = url.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

const formatNumber = amount => new Intl.NumberFormat('en', { maximumFractionDigits: 3 }).format(amount);
export const formatWeight = amount => `${formatNumber(amount)} kg`;

export function claimSource(claim, byKey) {
  const doc = byKey.get(claim.document_key);
  const url = doc?.source_url;
  const pageUrl = url && claim.page && !url.includes('#') ? `${url}#page=${claim.page}` : url;
  return sourceLink({ source_url: pageUrl },
    `${doc?.name || 'Source'}${claim.page ? ` · page ${claim.page}` : ''}`);
}

async function checkProvider(session) {
  try {
    const status = await request('/api/evidence/status');
    if (session !== openSession) return;
    available = status.available;
    fileInput.disabled = !available;
    extractButton.disabled = !available;
    notice(providerStatus, available ? 'The selected file is sent to Claude for extraction.'
      : status.message || unavailableMessages[status.reason] || 'Claude extraction is unavailable.');
  } catch (error) {
    if (session === openSession) notice(providerStatus, error.message, true);
  }
}

function clearReview() {
  review.hidden = true;
  reviewRows.querySelectorAll('.evidence-review-row').forEach(row => row.remove());
  referenceList.replaceChildren();
  get('evidence-rejected-list').replaceChildren();
  rejectedPanel.hidden = true;
  triageBanner.hidden = true;
  basisBanner.hidden = true;
  basisAck.checked = false;
  basisAck.required = false;
  preview.replaceChildren();
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
  draft = null;
  saveButton.disabled = false;
  notice(reviewStatus, '');
}

export function renderEvidenceAnswer(target, result, openSourceCase, graph = {}) {
  // graph.onCite(key) focuses a cited node; graph.onHover(key | null) previews it.
  const response = element('div', '', 'evidence-answer-text');
  const cited = new Map();
  const bind = (control, key) => {
    if (!graph.onCite) return control;
    control.addEventListener('pointerenter', () => graph.onHover?.(key));
    control.addEventListener('pointerleave', () => graph.onHover?.(null));
    control.addEventListener('focus', () => graph.onHover?.(key));
    control.addEventListener('blur', () => graph.onHover?.(null));
    return control;
  };
  for (const segment of result.segments) {
    const line = element('span', segment.text.replace(/\*\*([^*\n]+)\*\*/g, '$1'));
    for (const key of segment.cites) {
      const source = result.sources[key];
      if (!source) continue;
      if (!cited.has(key)) cited.set(key, cited.size + 1);
      let link;
      if (graph.onCite) {
        link = element('button', String(cited.get(key)), 'evidence-answer-cite is-graph');
        link.type = 'button';
        link.addEventListener('click', () => graph.onCite(key));
        link.setAttribute('aria-label', `Show source ${cited.get(key)} in the graph: ${source.title}`);
      } else {
        link = sourceLink({ source_url: source.url }, `[${cited.get(key)}]`);
        link.className = 'evidence-answer-cite';
      }
      link.title = source.title;
      line.append(' ', bind(link, key));
    }
    response.append(line);
  }
  target.replaceChildren(response);
  if (cited.size) {
    const list = element('ol', '', 'evidence-answer-sources');
    for (const key of cited.keys()) {
      const source = result.sources[key];
      const label = source.title + (source.page ? ` · page ${source.page}` : '');
      const row = element('li');
      if (graph.onCite) {
        const show = element('button', label, 'linkish evidence-answer-show');
        show.type = 'button';
        show.addEventListener('click', () => graph.onCite(key));
        row.append(bind(show, key));
        if (source.url) row.append(sourceLink({ source_url: source.url }, 'PDF'));
      } else if (source.url) {
        row.append(sourceLink({ source_url: source.url }, label));
      } else {
        const button = element('button', label, 'linkish');
        button.type = 'button';
        button.addEventListener('click', () => openSourceCase(source.case_key));
        row.append(button);
      }
      list.append(row);
    }
    target.append(list);
  }
  if (result.steps.length) {
    const trace = element('details', '', 'evidence-related');
    trace.append(element('summary', plural(result.steps.length, 'graph lookup')));
    const list = element('ul', '', 'evidence-answer-steps');
    for (const step of result.steps) {
      const subject = step.arguments.container_no || step.arguments.case_key;
      const label = `${toolNames[step.tool] || step.tool} · ${plural(step.row_count, 'record')}`;
      list.append(element('li', subject ? `${label} · ${subject}` : label));
    }
    trace.append(list);
    target.append(trace);
  }
}

function showPage(page) {
  const source = preview.querySelector('object');
  if (source) source.data = `${previewUrl}#page=${page}`;
}

function inputField(label, name, value, type = 'text') {
  const cell = element('label', label);
  const input = element('input');
  input.name = name;
  input.type = type;
  input.required = true;
  input.value = value;
  if (type === 'number') input.min = '1';
  cell.append(input);
  return cell;
}

function selectField(label, name, options, value) {
  const cell = element('label', label);
  const select = element('select');
  select.name = name;
  for (const [optionValue, optionLabel] of options) select.add(new Option(optionLabel, optionValue));
  select.value = options.some(([optionValue]) => optionValue === value) ? value : options[0][0];
  cell.append(select);
  return cell;
}

function readOnlyField(label, text, name) {
  const cell = element('label', label, 'evidence-printed');
  const value = element('span', text || 'Not printed', text ? 'evidence-printed-value' : 'evidence-printed-value is-empty');
  value.dataset.field = name;
  cell.append(value);
  return cell;
}

function warningBlock(codes) {
  const block = element('div', '', 'evidence-warnings');
  const list = element('ul');
  for (const code of codes) list.append(element('li', warningText[code] || code));
  const tick = element('label', '', 'evidence-tick');
  const box = element('input');
  box.type = 'checkbox';
  box.name = 'ack';
  box.required = true;
  tick.append(box, 'I checked this against the source');
  block.append(list, tick);
  return block;
}

function reviewRow(observation, isPdf, basis) {
  const row = element('div', '', 'evidence-review-row');
  const evidence = element('label', 'Source excerpt', 'evidence-excerpt-field');
  const excerpt = element('textarea');
  excerpt.name = 'evidence';
  excerpt.rows = 2;
  excerpt.required = true;
  excerpt.value = observation.evidence;
  evidence.append(excerpt);
  if (basis) {
    row.classList.add('evidence-weight-row');
    row.dataset.scope = observation.scope || 'container';
    row.append(inputField('Container as printed', 'container_id', observation.container_id),
      inputField('Weight as printed', 'raw_amount', observation.raw_amount),
      inputField('Unit', 'unit', observation.unit));
    row.append(inputField('Page', 'page', observation.page, 'number'));
    const kg = Number.isFinite(observation.kg) ? formatWeight(observation.kg) : null;
    const meta = element('p', '', 'evidence-row-meta');
    const amount = element('span', kg ? `Read as ${kg}` : 'Converted to kg on save', 'evidence-kg');
    meta.append(amount, element('span', scopeNames[row.dataset.scope] || row.dataset.scope, 'evidence-chip'));
    row.append(meta);
    if (kg) {
      for (const name of ['raw_amount', 'unit']) {
        row.querySelector(`[name=${name}]`).addEventListener('input', () => {
          amount.textContent = 'Converted to kg on save';
        });
      }
    }
  } else {
    row.dataset.label = observation.seal_label || '';
    row.append(inputField('Container', 'container_no', observation.container_no),
      inputField('Seal', 'seal_no', observation.seal_no),
      inputField('Page', 'page', observation.page, 'number'),
      selectField('Seal belongs to', 'seal_party', Object.entries(partyNames), observation.seal_party || 'unknown'),
      readOnlyField('Label as printed', observation.seal_label, 'seal_label'),
      inputField('Document in this file', 'source_document', observation.source_document || ''));
    row.querySelector('[name=source_document]').required = false;
  }
  row.append(evidence);
  if (observation.warnings?.length) {
    row.classList.add('has-warning');
    row.append(warningBlock(observation.warnings));
  }
  if (isPdf) {
    const jump = element('button', 'Show source page', 'linkish evidence-jump');
    jump.type = 'button';
    jump.addEventListener('click', () => {
      const page = row.querySelector('[name=page]');
      if (page.reportValidity()) showPage(page.value);
    });
    row.append(jump);
  }
  const exclude = element('button', 'Exclude row', 'linkish evidence-exclude');
  exclude.type = 'button';
  exclude.addEventListener('click', () => row.remove());
  row.append(exclude);
  return row;
}

export function pageRanges(pages) {
  const sorted = [...new Set(pages)].sort((a, b) => a - b);
  const parts = [];
  for (let index = 0; index < sorted.length;) {
    let end = index;
    while (sorted[end + 1] === sorted[end] + 1) end += 1;
    parts.push(end > index ? `${sorted[index]}–${sorted[end]}` : String(sorted[index]));
    index = end + 1;
  }
  return parts.join(', ');
}

function renderTriage(triage) {
  triageBanner.hidden = !triage;
  if (!triage) return;
  const kept = triage.pages_kept || [];
  const where = kept.length ? `containers on ${kept.length === 1 ? 'page' : 'pages'} ${pageRanges(kept)}` : 'no container pages found';
  triageBanner.textContent = `Read ${triage.pages_total} pages; ${where}.`;
  triageBanner.title = `${triage.pages_sent} of ${triage.pages_total} pages went to detailed extraction`;
}

function renderBasisBanner(result, basis) {
  const differs = Boolean(basis && result.detected_basis && result.detected_basis !== basis);
  basisBanner.hidden = !differs;
  basisAck.checked = false;
  basisAck.required = differs;
  if (!differs) return;
  let text = result.basis_warning
    || `The document appears to state ${weightNames[result.detected_basis]}, but ${weightNames[basis]} was selected. Confirm the weight basis before saving.`;
  if (result.basis_evidence) text += ` Document says: “${result.basis_evidence}”`;
  get('evidence-basis-text').textContent = text;
}

function renderRejected(rows, basis) {
  rejectedPanel.hidden = !rows?.length;
  if (!rows?.length) return;
  get('evidence-rejected-title').textContent = `Not imported (${rows.length})`;
  rejectedPanel.open = true;
  get('evidence-rejected-list').replaceChildren(...rows.map(row => {
    const item = element('li');
    const what = basis ? [row.container_id, [row.raw_amount, row.unit].filter(Boolean).join(' ')]
      : [row.container_no, row.seal_no ? `seal ${row.seal_no}` : ''];
    const label = [...what, row.page ? `page ${row.page}` : ''].filter(Boolean).join(' · ');
    item.append(element('strong', label || 'Unreadable row'), element('span', row.reason));
    return item;
  }));
}

function referenceRow(item = { kind: 'bill_of_lading', value: '' }) {
  const row = element('li', '', 'evidence-reference-row');
  const kind = element('select');
  kind.name = 'ref-kind';
  kind.setAttribute('aria-label', 'Reference type');
  for (const [value, label] of Object.entries(referenceNames)) kind.add(new Option(label, value));
  kind.value = referenceNames[item.kind] ? item.kind : 'other';
  const value = element('input');
  value.name = 'ref-value';
  value.type = 'text';
  value.maxLength = 80;
  value.value = item.value;
  value.setAttribute('aria-label', 'Reference value');
  const sync = () => {
    if (kind.value === 'bill_of_lading') value.setAttribute('list', 'evidence-known-bills');
    else value.removeAttribute('list');
  };
  sync();
  kind.addEventListener('change', sync);
  const remove = element('button', 'Remove', 'linkish');
  remove.type = 'button';
  remove.addEventListener('click', () => row.remove());
  row.append(kind, value, remove);
  if (item.normalized && item.normalized !== item.value) {
    const hint = element('small', `Compared as ${item.normalized}`, 'evidence-reference-hint');
    value.addEventListener('input', () => { hint.hidden = value.value !== item.value; });
    row.append(hint);
  }
  return row;
}

function collectReferences() {
  return [...referenceList.querySelectorAll('.evidence-reference-row')].map(row => ({
    kind: row.querySelector('[name=ref-kind]').value,
    value: row.querySelector('[name=ref-value]').value.trim(),
  })).filter(item => item.value);
}

function fillTypes(basis) {
  documentType.replaceChildren(...documentTypes.map(([value, label, seals, weights]) => {
    const option = new Option(label, value);
    option.disabled = !(basis ? weights : seals);
    return option;
  }));
}

function fillCases(references) {
  const shipments = workspaceCases.filter(isShipmentCase);
  casePick.replaceChildren(new Option('Link automatically', ''),
    ...shipments.map(item => new Option(item.title || item.bill_of_lading || item.key, item.key)));
  // Without a reference the case cannot be found by itself, so offer the case on screen.
  casePick.value = !references.length && isShipmentCase(workspaceCase) ? workspaceCase.key : '';
}

function applyWeightTarget() {
  const vessel = Boolean(draft?.basis) && targetRadios.find(radio => radio.checked)?.value === 'vessel';
  weightControls.hidden = !vessel;
  weightCase.disabled = vesselInput.disabled = bayInput.disabled = !vessel;
  get('evidence-seal-controls').querySelector('label:last-child').hidden = vessel;
  get('evidence-references').hidden = vessel;
  documentType.disabled = vessel;
}

function showReview(result, file, mediaType, basis) {
  const references = (result.references || []);
  draft = { source_sha256: result.source_sha256, name: file.name, basis };
  fillTypes(basis);
  documentType.value = result.document_type;
  referenceList.replaceChildren(...references.map(referenceRow));
  fillCases(references);
  weightTarget.hidden = !basis;
  weightCase.disabled = vesselInput.disabled = bayInput.disabled = true;
  if (basis) {
    const weightContext = workspaceCase?.topic === 'weights' ? workspaceCase : null;
    weightCase.value = weightContext?.key.split(':').at(-1) || '';
    vesselInput.value = weightContext?.vessel || '';
    bayInput.value = weightContext?.bay || '';
    const shipment = !weightContext && (references.length > 0 || isShipmentCase(workspaceCase));
    targetRadios.forEach(radio => { radio.checked = radio.value === (shipment ? 'shipment' : 'vessel'); });
  }
  applyWeightTarget();
  get('evidence-review-legend').textContent = weightNames[basis] || 'Container seals';
  get('evidence-review-file').textContent = file.name;
  renderTriage(result.triage);
  renderBasisBanner(result, basis);
  renderRejected(result.rejected, basis);

  const isPdf = mediaType === 'application/pdf';
  previewUrl = URL.createObjectURL(new Blob([file], { type: mediaType }));
  const original = element(isPdf ? 'object' : 'img');
  if (isPdf) {
    original.type = mediaType;
    original.setAttribute('aria-label', 'Original uploaded PDF');
    const fallback = element('a', 'Open uploaded PDF');
    fallback.href = previewUrl;
    fallback.target = '_blank';
    fallback.rel = 'noopener noreferrer';
    original.append(fallback);
  } else {
    original.src = previewUrl;
    original.alt = 'Original uploaded document';
  }
  preview.replaceChildren(original);
  const rows = result.observations || [];
  if (isPdf) showPage(rows[0]?.page || result.rejected?.find(row => row.page)?.page || 1);
  reviewRows.append(...rows.map(observation => reviewRow(observation, isPdf, basis)));
  saveButton.disabled = !rows.length;
  if (!rows.length) notice(reviewStatus, 'Nothing can be saved: every row was rejected. See Not imported.', true);
  review.hidden = false;
  get('evidence-review-title').focus();
}

function openEvidence() {
  const session = ++openSession;
  available = false;
  fileInput.disabled = true;
  evidenceBasis.disabled = false;
  extractButton.disabled = true;
  notice(providerStatus, 'Checking extraction availability…');
  dialog.showModal();
  const bills = workspaceCases.filter(item => item.kind === 'upload' && item.bill_of_lading);
  get('evidence-known-bills').replaceChildren(...bills.map(item => new Option(item.bill_of_lading)));
  void checkProvider(session);
}

get('open-evidence').addEventListener('click', openEvidence);
get('add-reference').addEventListener('click', () => {
  const row = referenceRow();
  referenceList.append(row);
  row.querySelector('[name=ref-value]').focus();
});
targetRadios.forEach(radio => radio.addEventListener('change', applyWeightTarget));

get('close-evidence').addEventListener('click', () => dialog.close());
dialog.addEventListener('close', () => {
  openSession++;
  pendingExtraction?.abort();
  fileInput.value = '';
  evidenceBasis.value = '';
  clearReview();
});

get('evidence-upload-form').addEventListener('submit', async event => {
  event.preventDefault();
  const file = fileInput.files[0];
  if (!file || !available) return;
  clearReview();
  const session = openSession;
  const basis = evidenceBasis.value;
  const type = file.type || fileTypes[file.name.split('.').at(-1).toLowerCase()];
  if (!Object.values(fileTypes).includes(type)) {
    notice(providerStatus, 'Choose a PDF, PNG or JPEG.', true);
    return;
  }
  const controller = new AbortController();
  pendingExtraction = controller;
  fileInput.disabled = true;
  evidenceBasis.disabled = true;
  extractButton.disabled = true;
  notice(providerStatus, 'Reading document…');
  try {
    const route = '/api/evidence/extract' + (basis ? `?basis=${encodeURIComponent(basis)}` : '');
    const result = await request(route, {
      method: 'POST', headers: { 'Content-Type': type }, body: file, signal: controller.signal,
    });
    if (session !== openSession) return;
    if (!result.observations?.length && !result.rejected?.length) {
      const reason = basis ? 'No reliably paired container and weight rows found.'
        : 'No container seals found. Try a clearer bill of lading or terminal report.';
      const triage = result.triage ? `Read ${result.triage.pages_total} pages. ` : '';
      notice(providerStatus, triage + (result.message || reason), true);
      return;
    }
    notice(providerStatus, result.observations?.length ? 'Compare the extracted rows with the original.'
      : result.message || 'No rows could be imported.', !result.observations?.length);
    showReview(result, file, type, basis);
  } catch (error) {
    if (session === openSession) notice(providerStatus, error.message, true);
  } finally {
    if (pendingExtraction === controller) pendingExtraction = null;
    if (session === openSession) {
      fileInput.disabled = false;
      extractButton.disabled = false;
      evidenceBasis.disabled = false;
    }
  }
});

function collectRows(basis) {
  return [...reviewRows.querySelectorAll('.evidence-review-row')].map(row => {
    const value = field => row.querySelector(`[name=${field}]`).value.trim();
    const common = { page: Number(value('page')), evidence: value('evidence') };
    if (basis) {
      return { ...common, basis, container_id: value('container_id'), raw_amount: value('raw_amount'),
        unit: value('unit'), scope: row.dataset.scope || 'container' };
    }
    return { ...common, container_no: value('container_no'), seal_no: value('seal_no'),
      seal_party: value('seal_party') || 'unknown', seal_label: row.dataset.label || null,
      source_document: value('source_document') || null };
  });
}

reviewForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (!draft) return;
  const session = openSession;
  const { basis, source_sha256, name } = draft;
  const observations = collectRows(basis);
  if (!observations.length) {
    notice(reviewStatus, 'Keep at least one reviewed row before saving.', true);
    return;
  }
  const references = collectReferences();
  const vessel = Boolean(basis) && targetRadios.find(radio => radio.checked)?.value === 'vessel';
  const caseKey = casePick.value || null;
  if (basis && !vessel && !caseKey && !references.length) {
    notice(reviewStatus, 'Add a reference or choose a case, or switch to a vessel weight case.', true);
    return;
  }
  saveButton.disabled = true;
  extractButton.disabled = true;
  notice(reviewStatus, 'Saving reviewed evidence…');
  try {
    const identity = { source_sha256, name, observations };
    let saved;
    if (vessel) {
      saved = await postJson('/api/evidence/weights', { ...identity, case_id: weightCase.value.trim(),
        vessel: vesselInput.value.trim(), bay: bayInput.value.trim() || null });
    } else if (basis) {
      saved = await postJson('/api/evidence/weights', { ...identity, document_type: documentType.value,
        references, case_key: caseKey });
    } else {
      saved = await postJson(CASES_URL, { ...identity, document_type: documentType.value,
        bill_of_lading: null, references, case_key: caseKey });
    }
    if (session !== openSession) return;
    dialog.close();
    window.dispatchEvent(new CustomEvent('shipset:evidence-saved', {
      detail: { ...saved, link_note: vessel ? '' : linkNote(saved, references) },
    }));
  } catch (error) {
    if (session === openSession) notice(reviewStatus, error.message, true);
  } finally {
    if (session === openSession) {
      saveButton.disabled = false;
      extractButton.disabled = !available;
    }
  }
});
