// Shipment lineage queries used by findings, corrections and the network canvas.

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

export const LINE_FIELDS = {
  total_cartons: 'cartons',
  net_weight_kg: 'net_kg_raw',
  gross_weight_kg: 'gross_kg_raw',
};
const LINE_LABELS = { cartons: 'cartons', net_kg_raw: 'net', gross_kg_raw: 'gross' };

export const FIELD_ORDER = ['booking_no', 'shipper', 'consignee', 'notify_party', 'vessel', 'voyage',
  'port_of_loading', 'port_of_discharge', 'etd', 'container_no', 'seal_no', 'goods_description',
  'total_cartons', 'net_weight_kg', 'gross_weight_kg', 'incoterm', 'currency', 'invoice_amount'];

export const fieldName = field => field.replace(/_kg$/, '').replace(/_no$/, ' number').replaceAll('_', ' ');
export function documentName(type) {
  if (DOCUMENT_NAMES[type]) return DOCUMENT_NAMES[type];
  const text = String(type).replaceAll('_', ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function buildModel(graph, findings) {
  const nodes = new Map(graph.nodes.map(node => [node.id, node]));
  const docs = new Map();
  const rows = new Map();
  const lines = new Map();
  for (const finding of findings) {
    const field = LINE_FIELDS[finding.field];
    if (finding.check === 'C3' && field) {
      for (const key of finding.path_node_keys) lines.set(key, field);
    }
  }
  for (const node of graph.nodes) {
    if (node.label === 'Document') {
      const type = node.props.type;
      docs.set(type, { type, role: node.props.role, name: documentName(type) });
    }
  }
  const current = new Map();
  for (const node of graph.nodes) {
    const doc = node.key.split('/')[1];
    if (!docs.has(doc)) continue;
    const props = node.props;
    if (node.label === 'Value') {
      const kind = props.current === false ? 'prev' : 'value';
      const label = fieldName(props.field);
      rows.set(node.key, { key: node.key, doc, kind, label, raw: String(props.raw) });
      if (kind === 'value') current.set(node.key.split('@')[0], node.key);
    } else if (node.label === 'Line') {
      const field = lines.get(node.key) ?? 'gross_kg_raw';
      const label = `line ${props.no} ${LINE_LABELS[field]}`;
      rows.set(node.key, { key: node.key, doc, kind: 'line', label, raw: String(props[field] ?? '') });
    }
  }
  for (const row of rows.values()) {
    if (row.kind === 'prev') row.parent = current.get(row.key.split('@')[0]);
  }
  const byCopy = new Map();
  const byOrigin = new Map();
  const edgeById = new Map();
  for (const edge of graph.edges) {
    const copy = nodes.get(edge.source)?.key;
    const origin = nodes.get(edge.target)?.key;
    if (!rows.has(copy) || !rows.has(origin)) continue;
    if (edge.type !== 'DERIVED_FROM' && edge.type !== 'SUPERSEDES') continue;
    const link = { id: edge.id, type: edge.type, copy, origin };
    edgeById.set(edge.id, link);
    if (edge.type === 'DERIVED_FROM') {
      byCopy.set(copy, link);
      if (!byOrigin.has(origin)) byOrigin.set(origin, []);
      byOrigin.get(origin).push(link);
    }
  }
  return { docs, rows, byCopy, byOrigin, edgeById };
}

export function createLineage(graph, findings, effects) {
  const L = { model: buildModel(graph, findings) };
  function emptyView() {
    return { rows: new Set(), bad: new Set(), ok: new Set(), warn: new Set(),
      edges: [], reveal: new Set(), sel: null, hops: new Map(), swap: new Map() };
  }

  function swapOf(finding) {
    if (finding.check !== 'C1' || !finding.about_key) return null;
    if (finding.expected === null || finding.expected === undefined) return null;
    return { says: String(finding.says), expected: String(finding.expected) };
  }

  function chainOf(key) {
    const m = L.model, rows = new Set([key]), edges = [], up = [], down = [];
    const row = m.rows.get(key);
    let k = key;
    for (;;) {
      const e = m.byCopy.get(k);
      if (e) { edges.push(e); rows.add(e.origin); up.push(e.origin); k = e.origin; continue; }
      const prev = m.rows.get(k);
      if (prev?.kind === 'prev' && prev.parent && !rows.has(prev.parent)) { rows.add(prev.parent); up.push(prev.parent); k = prev.parent; continue; }
      break;
    }
    // A current value stands for its superseded revisions too: stale copies point at those.
    const starts = [key];
    if (row && row.kind === 'value') {
      for (const other of m.rows.values()) {
        if (other.kind === 'prev' && other.parent === key) { starts.push(other.key); rows.add(other.key); }
      }
    }
    for (const edge of m.edgeById.values()) {
      if (edge.type === 'SUPERSEDES' && rows.has(edge.copy) && rows.has(edge.origin)) edges.push(edge);
    }
    let level = starts, hop = 0;
    const seenKeys = new Set(starts);
    while (level.length) {
      hop++;
      const next = [];
      for (const current of level) {
        for (const e of m.byOrigin.get(current) ?? []) {
          if (seenKeys.has(e.copy)) continue;
          seenKeys.add(e.copy);
          edges.push(e); rows.add(e.copy); next.push(e.copy); down.push({ key: e.copy, hop });
        }
      }
      level = next;
    }
    return { rows, edges, up, down };
  }

  function edgeView(edge, tone) {
    if (edge.type === 'SUPERSEDES') return { id: edge.id, a: edge.copy, b: edge.origin, arrow: false, sup: true, tone };
    return { id: edge.id, a: edge.origin, b: edge.copy, arrow: true, tone };
  }

  function valueView(key, { pin = false } = {}) {
    const view = emptyView();
    if (!L.model.rows.has(key)) return view;
    const chain = chainOf(key);
    view.rows = chain.rows;
    view.edges = chain.edges.map(edge => edgeView(edge, 'trace'));
    view.sel = key;
    if (pin) {
      chain.rows.forEach(k => view.reveal.add(k));
      // Blast radius: number every row this value feeds by its copy hop, and draw hop by hop.
      for (const { key: copy, hop } of chain.down) view.hops.set(copy, hop);
    }
    return view;
  }

  function findingView(finding) {
    const m = L.model, view = emptyView();
    const keys = finding.path_node_keys.filter(k => m.rows.has(k));
    // For a stale value the first two nodes are the corrected source value and its previous revision.
    const stale = finding.check === 'C1' ? keys.slice(2) : keys;
    keys.forEach(k => { view.rows.add(k); view.reveal.add(k); });
    stale.forEach(k => view.bad.add(k));
    const swap = swapOf(finding);
    if (swap && m.rows.has(finding.about_key)) view.swap.set(finding.about_key, swap);
    const known = finding.path_edge_ids.filter(id => m.edgeById.has(id));
    if (known.length) view.edges = known.map(id => edgeView(m.edgeById.get(id), 'bad'));
    else {
      for (let i = 0; i + 1 < keys.length; i++) {
        view.edges.push({ id: `cmp:${keys[i]}>${keys[i + 1]}`, a: keys[i], b: keys[i + 1], arrow: false, cmp: true, tone: 'bad' });
      }
    }
    return view;
  }

  function correctedView(fields, ref) {
    const m = L.model, view = emptyView();
    const wanted = new Set(fields.map(field => [ref, field.document_type, field.field].join('/')));
    const start = [...m.rows.values()].filter(row => row.kind === 'value' && wanted.has(row.key.split('@')[0]));
    for (const row of start) {
      let k = row.key;
      view.rows.add(k);
      while (m.byCopy.has(k)) {
        const edge = m.byCopy.get(k);
        view.edges.push(edgeView(edge, 'ok'));
        view.rows.add(edge.origin);
        k = edge.origin;
      }
    }
    view.ok = new Set(view.rows);
    view.reveal = new Set(view.rows);
    return view;
  }

  // The DERIVED_FROM link joining two rows, in either direction, or null.
  function linkBetween(a, b) {
    const m = L.model;
    const up = m.byCopy.get(a);
    if (up && up.origin === b) return up;
    const down = m.byCopy.get(b);
    return down && down.origin === a ? down : null;
  }

  return { model: L.model, emptyView, valueView, findingView, correctedView, chainOf, linkBetween,
    edgeView, swapOf, has: key => L.model.rows.has(key), edge: id => L.model.edgeById.get(id),
    show: effects.show, pulse: effects.pulse, comet: effects.comet, callout: effects.callout };
}
