// Compound document layout and lineage selection for SPEC 7.9.

export const DOCUMENT_NAMES = {
  booking_confirmation: 'Booking confirmation',
  container_seal_notice: 'Container & seal notice',
  loading_tally: 'Loading tally',
  sales_contract: 'Sales contract',
  commercial_invoice: 'Commercial invoice',
  packing_list: 'Packing list',
  shipping_instruction: 'Shipping instruction',
  draft_bl: 'Draft bill of lading',
  health_certificate: 'Health certificate',
};

const POSITIONS = {
  draft_bl: [94, 106],
  shipping_instruction: [333, 106],
  health_certificate: [94, 238],
  packing_list: [333, 264],
  commercial_invoice: [94, 370],
  booking_confirmation: [570, 60],
  container_seal_notice: [570, 180],
  loading_tally: [570, 300],
  sales_contract: [570, 420],
};

export function fieldName(field) {
  return field.replace(/_kg$/, '').replace(/_no$/, ' number').replaceAll('_', ' ');
}

function nodeName(node) {
  switch (node.label) {
    case 'Document': return DOCUMENT_NAMES[node.props.type] ?? node.props.title;
    case 'Value': return fieldName(node.props.field) + (node.props.current ? '' : ' (prior)');
    case 'Line': return 'Line ' + node.props.no;
    default: return node.key || node.label;
  }
}

function documentKey(node) {
  return node.key?.split('/').slice(0, 2).join('/');
}

// Build parents from stable document keys, including evidence-only historical values and lines.
function graphElements(graph) {
  const positions = new Map();
  const documents = graph.nodes.filter(node => node.label === 'Document');
  const owners = new Map(documents.map(node => [node.key, node.id]));
  const children = new Map(documents.map(node => [node.key, []]));
  for (const node of graph.nodes) {
    if (['Value', 'Line'].includes(node.label)) children.get(documentKey(node))?.push(node);
  }

  for (const [index, doc] of documents.entries()) {
    const [x, y] = POSITIONS[doc.props.type] ?? [94 + index % 3 * 239, 510 + Math.floor(index / 3) * 120];
    positions.set(doc.id, { x, y });
    const values = (children.get(doc.key) ?? []).sort((a, b) => a.key.localeCompare(b.key, 'en', { numeric: true }));
    const rows = Math.ceil(values.length / 7);
    for (const [i, value] of values.entries()) {
      const row = Math.floor(i / 7);
      const columns = Math.min(7, values.length - row * 7);
      positions.set(value.id, {
        x: x + (i % 7 - (columns - 1) / 2) * 20,
        y: y + (row - (rows - 1) / 2) * 19,
      });
    }
  }

  const nodes = graph.nodes.map(node => ({
    group: 'nodes',
    position: positions.get(node.id) ?? { x: 333, y: 425 },
    data: {
      ...node,
      name: nodeName(node),
      parent: ['Value', 'Line'].includes(node.label) ? owners.get(documentKey(node)) : undefined,
    },
    classes: [
      node.label.toLowerCase(),
      node.props.role ?? '',
      node.props.current === false ? 'historical' : '',
    ].filter(Boolean).join(' '),
  }));
  const nodeIds = new Set(nodes.map(node => node.data.id));
  const edges = graph.edges.filter(edge => nodeIds.has(edge.source) && nodeIds.has(edge.target)).map(edge => ({
    group: 'edges',
    data: edge,
    classes: ['DERIVED_FROM', 'SUPERSEDES'].includes(edge.type) ? 'lineage' : 'membership',
  }));
  return [...nodes, ...edges];
}

const style = [
  {
    selector: 'node',
    style: {
      'font-family': 'Segoe UI, system-ui, sans-serif',
      'font-size': 11,
      'font-weight': 600,
      color: '#122639',
      width: 10,
      height: 10,
      'background-color': '#7292b1',
      'border-color': '#f6fbff',
      'border-width': 1,
      'text-valign': 'bottom',
      'text-margin-y': 4,
      'text-wrap': 'ellipsis',
      'text-max-width': 123,
      'z-index': 2,
    },
  },
  {
    selector: '.document',
    style: {
      label: 'data(name)',
      shape: 'round-rectangle',
      'min-width': 142,
      'min-height': 44,
      padding: 12,
      'text-valign': 'top',
      'text-margin-y': -8,
      'text-max-width': 162,
      'text-background-color': '#f4f8fb',
      'text-background-opacity': 1,
      'text-background-padding': 3,
      'font-size': 13,
      'font-weight': 700,
      'background-color': '#edf5ff',
      'background-opacity': .82,
      'border-color': '#87a5c3',
      'border-width': 1.4,
      'z-compound-depth': 'bottom',
    },
  },
  {
    selector: '.document.source',
    style: { 'background-color': '#e0f4ee', 'border-color': '#589e91' },
  },
  { selector: '.source > .value', style: { 'background-color': '#368d80' } },
  { selector: '.line', style: { shape: 'round-rectangle', width: 11, height: 11, 'background-color': '#987248' } },
  { selector: '.historical', style: { 'background-color': '#fff', 'border-color': '#936649', 'border-width': 2 } },
  { selector: '.shipment', style: { display: 'none', width: 14, height: 14, label: 'data(name)' } },
  {
    selector: 'edge',
    style: {
      width: 1.05,
      'line-color': '#7d96ae',
      'target-arrow-color': '#6e87a0',
      'target-arrow-shape': 'triangle',
      'arrow-scale': .7,
      'curve-style': 'bezier',
      opacity: .52,
    },
  },
  { selector: 'edge[type = "SUPERSEDES"]', style: { 'line-style': 'dashed' } },
  {
    selector: 'edge.membership',
    style: {
      display: 'none', 'line-style': 'dashed', 'target-arrow-shape': 'none',
      'curve-style': 'straight', 'source-endpoint': '0% -50%',
    },
  },
  { selector: '.dimmed', style: { opacity: .15 } },
  { selector: 'edge.dimmed', style: { opacity: .12 } },
  { selector: 'node.context', style: { opacity: 1, 'border-width': 2, 'border-color': '#bb6044' } },
  { selector: 'node.context.corrected', style: { 'border-color': '#238473' } },
  {
    selector: 'node.active-path, node.corrected-path',
    style: {
      display: 'element',
      label: 'data(name)',
      width: 14,
      height: 14,
      opacity: 1,
      'text-background-color': '#f9fcff',
      'text-background-opacity': 1,
      'text-background-padding': 2,
      'text-outline-color': '#f9fcff',
      'text-outline-width': .7,
      'border-width': 2,
      'background-color': '#b74d35',
      'border-color': '#fff4ec',
      'z-index': 12,
    },
  },
  { selector: 'node.historical.active-path', style: { 'background-color': '#fff1e5', 'border-color': '#b74d35' } },
  { selector: 'node.line.active-path, node.historical.active-path', style: { 'text-valign': 'top', 'text-margin-y': -4 } },
  { selector: 'node.corrected-path', style: { 'background-color': '#238473', 'border-color': '#edfffa' } },
  {
    selector: 'edge.active-path, edge.corrected-path',
    style: {
      display: 'element',
      width: 2.65,
      opacity: 1,
      'line-color': '#ac4a35',
      'target-arrow-color': '#ac4a35',
      'arrow-scale': 1,
      'z-index': 9,
    },
  },
  { selector: 'edge.corrected-path', style: { 'line-color': '#208272', 'target-arrow-color': '#208272' } },
  { selector: 'node:active, edge:active', style: { 'overlay-opacity': .12 } },
];

export function createGraph(container, inspect) {
  const cy = cytoscape({ container, style, minZoom: .18, maxZoom: 4 });
  cy.on('tap', 'node, edge', event => inspect(event.target));
  cy.on('tap', event => {
    if (event.target === cy) inspect(null);
  });
  return cy;
}

export function renderGraph(cy, graph) {
  cy.batch(() => {
    cy.elements().remove();
    cy.add(graphElements(graph));
  });
  cy.layout({ name: 'preset', fit: false }).run();
  fitGraph(cy);
}

export function fitGraph(cy) {
  const visible = cy.elements(':visible');
  if (visible.nonempty()) cy.fit(visible, 25);
}

export function clearPath(cy) {
  cy.elements().removeClass('dimmed context corrected active-path corrected-path');
}

function highlight(cy, path, pathClass) {
  clearPath(cy);
  cy.batch(() => {
    cy.elements().difference(path).addClass('dimmed');
    path.addClass(pathClass);
    const context = path.nodes().parents().union(path.nodes('.document'));
    context.removeClass('active-path corrected-path dimmed').addClass('context');
    if (pathClass === 'corrected-path') context.addClass('corrected');
  });
}

// Totals findings report line keys. Connect those lines to the stated total via the
// document memberships and the total's existing lineage. Source comparisons may
// instead share a shipment. The supplied paths for other findings need no inference.
function comparisonPath(cy, targets, finding) {
  const allowed = finding.check === 'C3'
    ? ['HAS_LINE', 'STATES', 'DERIVED_FROM']
    : ['HAS_DOC', 'STATES'];
  const about = targets.filter(node => node.data('key') === finding.about_key).first();
  if (about.empty()) return targets;
  const routes = new Map([[about.id(), null]]);
  const queue = [about];
  for (const node of queue) {
    for (const edge of node.connectedEdges()) {
      if (!allowed.includes(edge.data('type'))) continue;
      const neighbor = edge.connectedNodes().difference(node).first();
      if (neighbor.hasClass('value') && neighbor.data('props').field !== finding.field) continue;
      if (routes.has(neighbor.id())) continue;
      routes.set(neighbor.id(), { edge, node });
      queue.push(neighbor);
    }
  }
  let path = targets;
  for (const target of targets) {
    let step = routes.get(target.id());
    while (step) {
      path = path.union(step.node).union(step.edge);
      step = routes.get(step.node.id());
    }
  }
  return path;
}

export function showFindingPath(cy, finding) {
  const keys = new Set(finding.path_node_keys);
  const ids = new Set(finding.path_edge_ids);
  const nodes = cy.nodes().filter(node => keys.has(node.data('key')));
  const edges = cy.edges().filter(edge => ids.has(edge.id()));
  const path = !ids.size && nodes.length > 1 ? comparisonPath(cy, nodes, finding) : nodes.union(edges);
  highlight(cy, path, 'active-path');
}

export function showCorrectedPath(cy, ref, fields) {
  const keys = new Set(fields.map(field => ref + '/' + field.document_type + '/' + field.field));
  const corrected = cy.nodes('.value').filter(node =>
    node.data('props').current && keys.has(node.data('key').split('@')[0])
  );
  if (corrected.empty()) return false;

  let path = corrected;
  let frontier = corrected;
  while (frontier.nonempty()) {
    const edges = frontier.outgoers('edge[type = "DERIVED_FROM"]');
    frontier = edges.targets().difference(path);
    path = path.union(edges).union(frontier);
  }
  highlight(cy, path, 'corrected-path');
  return path.edges().nonempty();
}
