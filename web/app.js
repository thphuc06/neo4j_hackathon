// Shipset web page: renders whatever /api/shipments/{ref}/graph returns (SPEC 7.8, 7.9).
// Plain JavaScript, no build step, no network requests beyond this server.

const $ = (id) => document.getElementById(id);

const LABEL_STYLE = {
  Shipment: { color: '#37474f', size: 46 },
  Document: { color: '#1f6feb', size: 40 },
  Value: { color: '#7cb4ff', size: 16 },
  Line: { color: '#f0a30a', size: 18 },
  Product: { color: '#8e24aa', size: 20 },
  Party: { color: '#00897b', size: 22 },
  Container: { color: '#6d4c41', size: 22 },
  Finding: { color: '#c62828', size: 24 },
  Change: { color: '#2e7d32', size: 24 },
};
const FALLBACK_STYLE = { color: '#90a4ae', size: 18 };

let cy = null;

async function getJson(url) {
  const response = await fetch(url);
  if (!response.ok) {
    const error = new Error(`${response.status} ${response.statusText}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function showEmpty(title, htmlText) {
  $('empty-title').textContent = title;
  $('empty-text').innerHTML = htmlText;
  $('empty').hidden = false;
}

function hideEmpty() {
  $('empty').hidden = true;
}

function initCytoscape() {
  cy = cytoscape({
    container: $('cy'),
    elements: [],
    wheelSensitivity: 0.3,
    style: [
      {
        selector: 'node',
        style: {
          label: 'data(name)',
          'font-size': 10,
          'text-valign': 'bottom',
          'text-margin-y': 4,
          'text-wrap': 'ellipsis',
          'text-max-width': 120,
          'background-color': 'data(color)',
          width: 'data(size)',
          height: 'data(size)',
          color: '#1c2430',
        },
      },
      {
        selector: 'edge',
        style: {
          width: 1.5,
          'line-color': '#b0b8c4',
          'target-arrow-color': '#b0b8c4',
          'target-arrow-shape': 'triangle',
          'curve-style': 'bezier',
          label: 'data(type)',
          'font-size': 8,
          color: '#6b7686',
          'text-rotation': 'autorotate',
        },
      },
      { selector: 'edge[type = "DERIVED_FROM"]', style: { 'line-color': '#f0a30a', 'target-arrow-color': '#f0a30a', width: 2 } },
      { selector: ':selected', style: { 'border-width': 3, 'border-color': '#1c2430' } },
    ],
  });
  cy.on('tap', 'node, edge', (event) => showDetail(event.target));
  cy.on('tap', (event) => {
    if (event.target === cy) clearDetail();
  });
}

function shortName(node) {
  const key = node.key || node.id;
  if (node.label === 'Value') {
    const field = node.props && node.props.field;
    const raw = node.props && node.props.raw;
    return field ? `${field}: ${raw ?? ''}` : key;
  }
  return key;
}

function renderGraph(graph) {
  const nodeIds = new Set(graph.nodes.map((n) => n.id));
  const elements = [
    ...graph.nodes.map((n) => {
      const style = LABEL_STYLE[n.label] || FALLBACK_STYLE;
      return {
        group: 'nodes',
        data: { id: n.id, key: n.key, label: n.label, props: n.props, name: shortName(n), color: style.color, size: style.size },
      };
    }),
    ...graph.edges
      .filter((e) => nodeIds.has(e.source) && nodeIds.has(e.target))
      .map((e) => ({ group: 'edges', data: { id: e.id, source: e.source, target: e.target, type: e.type, props: e.props } })),
  ];
  cy.elements().remove();
  cy.add(elements);
  cy.layout({ name: 'cose', animate: false, padding: 30, nodeRepulsion: 9000 }).run();
  cy.fit(undefined, 30);
  clearDetail();
}

function clearDetail() {
  $('detail').innerHTML = '<p class="muted">Click a node or edge in the graph to see its properties.</p>';
}

function showDetail(element) {
  const data = element.data();
  const detail = $('detail');
  detail.replaceChildren();
  const title = document.createElement('h3');
  title.textContent = element.isNode() ? `${data.label}: ${data.key ?? data.id}` : `${data.type} relationship`;
  detail.appendChild(title);
  const list = document.createElement('dl');
  const add = (name, value) => {
    const dt = document.createElement('dt');
    dt.textContent = name;
    const dd = document.createElement('dd');
    dd.textContent = typeof value === 'object' ? JSON.stringify(value) : String(value);
    list.append(dt, dd);
  };
  add('id', data.id);
  Object.entries(data.props || {}).forEach(([k, v]) => add(k, v));
  detail.appendChild(list);
}

async function loadFindings(ref) {
  const list = $('findings');
  const note = $('findings-note');
  list.replaceChildren();
  note.textContent = '';
  try {
    const findings = await getJson(`/api/shipments/${encodeURIComponent(ref)}/findings`);
    if (findings.length === 0) note.textContent = 'No findings.';
    findings.forEach((f) => {
      const li = document.createElement('li');
      li.textContent = f.message;
      list.appendChild(li);
    });
  } catch (error) {
    note.textContent = error.status === 501 ? 'Findings are not available yet.' : `Could not load findings: ${error.message}`;
  }
}

async function loadShipment(ref) {
  try {
    const graph = await getJson(`/api/shipments/${encodeURIComponent(ref)}/graph`);
    if (graph.nodes.length === 0) {
      cy.elements().remove();
      showEmpty('Nothing to show', `Shipment ${ref} has no documents yet.`);
    } else {
      hideEmpty();
      renderGraph(graph);
    }
  } catch (error) {
    cy.elements().remove();
    showEmpty('Could not load the graph', error.message);
  }
  loadFindings(ref);
}

async function main() {
  initCytoscape();
  const select = $('shipment-select');

  try {
    const health = await getJson('/api/health');
    $('engine').textContent = `Relate ${health.engine_version ?? '?'} - ${health.nodes} nodes, ${health.relationships} relationships`;
  } catch (error) {
    $('engine').textContent = 'API not reachable';
  }

  let shipments = [];
  try {
    shipments = await getJson('/api/shipments');
  } catch (error) {
    select.replaceChildren(new Option('Unavailable', ''));
    showEmpty('Could not reach the API', error.message);
    return;
  }

  if (shipments.length === 0) {
    select.replaceChildren(new Option('No shipments', ''));
    showEmpty(
      'No shipments yet',
      'The store is empty. Fixture ingest arrives in Phase 1; <code>python -m shipset build</code> currently creates the schema only.'
    );
    return;
  }

  select.replaceChildren(
    ...shipments.map((s) => new Option(`${s.ref} (${s.documents} docs, ${s.open_findings} open)`, s.ref))
  );
  select.disabled = false;
  select.addEventListener('change', () => loadShipment(select.value));
  loadShipment(select.value);
}

main();
