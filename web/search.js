import { documentName, fieldName } from './lineage.js';

function element(tag, text = '', className = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function searchWord(raw) {
  // SPEC 10.2 evaluation uses the first longest run of letters and numbers.
  const words = raw.match(/[\p{L}\p{N}]+/gu) ?? [];
  return words.reduce((longest, word) => [...word].length > [...longest].length ? word : longest, '');
}

async function textHits(shipment, field, term) {
  if (!term) return [];
  const params = new URLSearchParams({ q: term, shipment, field });
  try {
    const response = await fetch('/api/search?' + params);
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

function comparisonTable(matches, stale) {
  const table = element('table');
  table.setAttribute('aria-label', 'Text matches and stale documents');
  const cols = element('tr');
  for (const name of ['Document', 'Text search', 'Graph: stale']) {
    const heading = element('th', name);
    heading.scope = 'col';
    cols.append(heading);
  }
  table.createTHead().append(cols);

  const rows = table.createTBody();
  const hits = new Map((matches ?? []).map(hit => [hit.document, hit.raw]));
  const staleByDoc = new Map(stale.map(finding => [
    finding.about_key.slice(0, finding.about_key.lastIndexOf('/')), finding.expected,
  ]));
  const docs = [...new Set([...hits.keys(), ...staleByDoc.keys()])].sort();
  for (const doc of docs) {
    const row = rows.insertRow();
    row.dataset.document = doc;
    const name = element('th', documentName(doc.split('/')[1]));
    name.scope = 'row';
    row.append(name);
    const textHit = row.insertCell();
    textHit.textContent = matches ? 'Missed' : '—';
    if (hits.has(doc)) {
      textHit.textContent = 'Found';
      textHit.className = 'hit';
      textHit.title = hits.get(doc);
    }
    const graph = row.insertCell();
    graph.textContent = staleByDoc.has(doc) ? 'Stale' : 'Fine';
    if (staleByDoc.has(doc)) graph.className = 'stale';
    if (staleByDoc.get(doc) != null) graph.title = 'Expected: ' + staleByDoc.get(doc);
  }
  return table;
}

async function comparisonField(result, field, open) {
  const term = searchWord(field.old);
  const matches = await textHits(result.shipment_ref, field.field, term);
  const stale = result.findings.filter(finding => finding.check === 'C1' && finding.field === field.field);
  const section = element('details');
  section.dataset.field = field.field;
  section.name = 'comparison-field';
  section.open = open;
  const label = fieldName(field.field);
  section.append(element('summary', label[0].toUpperCase() + label.slice(1)));

  if (matches === null) section.append(element('p', 'Text search is unavailable.', 'muted'));
  if (matches?.length || stale.length) section.append(comparisonTable(matches, stale));
  else if (matches) section.append(element('p', 'No matches or stale documents.', 'muted'));

  const facts = element('dl', '', 'facts');
  if (field.old !== term) facts.append(element('dt', 'Old value'), element('dd', field.old));
  facts.append(
    element('dt', 'Search word'), element('dd', term || 'None'),
    element('dt', 'Graph authority'), element('dd', documentName(field.document_type)),
    element('dt', 'New source value'), element('dd', field.new),
  );
  section.append(facts);
  return section;
}

// Builds the "text search vs graph" panel for a change result, or null when nothing changed.
export async function buildSearchComparison(result) {
  if (result.noop || !result.fields.length) return null;

  const panel = element('details', '', 'search-card');
  panel.id = 'search-comparison';
  panel.open = true;
  const fields = [...result.fields].sort((a, b) => a.field.localeCompare(b.field));
  const sections = await Promise.all(fields.map((field, i) => comparisonField(result, field, i === 0)));
  const summary = element('summary', 'Would text search have caught it?');
  panel.append(summary, element('p', 'Plain full-text search finds the old value where it appears. The graph also knows which documents copied it.', 'search-intro'), ...sections);
  return panel;
}
