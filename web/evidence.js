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
const billInput = get('evidence-bill');
const saveButton = get('save-evidence');
const preview = get('evidence-preview');
const evidenceBasis = get('evidence-basis');
const sealControls = get('evidence-seal-controls');
const weightControls = get('evidence-weight-controls');
const weightCase = get('evidence-weight-case');
const vesselInput = get('evidence-vessel');
const bayInput = get('evidence-bay');

const CASES_URL = '/api/evidence/cases';
const documentNames = {
  bill_of_lading: 'Bill of lading',
  terminal_incident_report: 'Terminal incident report',
  terminal_operations_email: 'Terminal operations email',
};
export const weightNames = {
  gross_cargo_weight: 'Gross cargo weight',
  planned_vgm: 'Planned VGM',
  verified_vgm: 'Shipper-provided VGM',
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

for (const [value, label] of Object.entries(documentNames)) {
  documentType.add(new Option(label, value));
}

function notice(node, text, error = false) {
  node.textContent = text;
  node.classList.toggle('evidence-error', error);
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
    row.append(inputField('Container as printed', 'container_id', observation.container_id),
      inputField('Weight as printed', 'raw_amount', observation.raw_amount),
      inputField('Unit', 'unit', observation.unit));
  } else {
    row.append(inputField('Container', 'container_no', observation.container_no),
      inputField('Seal', 'seal_no', observation.seal_no));
  }
  row.append(inputField('Page', 'page', observation.page, 'number'), evidence);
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

function showReview(result, file, mediaType, basis) {
  draft = { source_sha256: result.source_sha256, name: file.name, basis };
  sealControls.hidden = Boolean(basis);
  weightControls.hidden = !basis;
  documentType.disabled = billInput.disabled = Boolean(basis);
  weightCase.disabled = vesselInput.disabled = bayInput.disabled = !basis;
  if (basis) {
    const weightContext = workspaceCase?.topic === 'weights' ? workspaceCase : null;
    weightCase.value = weightContext?.key.split(':').at(-1) || '';
    vesselInput.value = weightContext?.vessel || '';
    bayInput.value = weightContext?.bay || '';
  } else {
    documentType.value = result.document_type;
    billInput.value = result.bill_of_lading || '';
    billInput.placeholder = result.bill_of_lading ? '' : 'Enter or choose the matching B/L';
  }
  get('evidence-review-legend').textContent = weightNames[basis] || 'Container seals';
  get('evidence-review-file').textContent = file.name;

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
  if (isPdf) showPage(result.observations[0].page);
  reviewRows.append(...result.observations.map(observation => reviewRow(observation, isPdf, basis)));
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
    if ((!basis && !Object.hasOwn(documentNames, result.document_type)) || !result.observations?.length) {
      const message = basis ? 'No reliably paired container and weight rows found.'
        : 'No container seals found. Try a clearer bill of lading or terminal report.';
      notice(providerStatus, message, true);
      return;
    }
    notice(providerStatus, 'Compare the extracted rows with the original.');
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

reviewForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (!draft) return;
  const session = openSession;
  const { basis, source_sha256, name } = draft;
  const observations = [...reviewRows.querySelectorAll('.evidence-review-row')].map(row => {
    const value = field => row.querySelector(`[name=${field}]`).value.trim();
    const common = { page: Number(value('page')), evidence: value('evidence') };
    if (basis) {
      return { ...common, basis, container_id: value('container_id'),
        raw_amount: value('raw_amount'), unit: value('unit') };
    }
    return { ...common, container_no: value('container_no'), seal_no: value('seal_no') };
  });
  if (!observations.length) {
    notice(reviewStatus, 'Keep at least one reviewed row before saving.', true);
    return;
  }
  saveButton.disabled = true;
  extractButton.disabled = true;
  notice(reviewStatus, 'Saving reviewed evidence…');
  try {
    const identity = { source_sha256, name, observations };
    const saved = basis
      ? await postJson('/api/evidence/weights', { ...identity, case_id: weightCase.value.trim(),
        vessel: vesselInput.value.trim(), bay: bayInput.value.trim() || null })
      : await postJson(CASES_URL, { ...identity, document_type: documentType.value,
        bill_of_lading: billInput.value.trim() });
    if (session !== openSession) return;
    dialog.close();
    window.dispatchEvent(new CustomEvent('shipset:evidence-saved', { detail: saved }));
  } catch (error) {
    if (session === openSession) notice(reviewStatus, error.message, true);
  } finally {
    if (session === openSession) {
      saveButton.disabled = false;
      extractButton.disabled = !available;
    }
  }
});
