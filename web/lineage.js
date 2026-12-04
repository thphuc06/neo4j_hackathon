// Document cards with one row per stated value, and row-to-row lineage drawn over them (SPEC 7.9).
// Plain DOM and SVG. Everything shown comes from the graph JSON of SPEC 7.8; nothing is assumed.

const SVGNS = 'http://www.w3.org/2000/svg';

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

// Display hints only: unknown documents and fields still work and sort after these.
const DOC_ORDER = Object.keys(DOCUMENT_NAMES);
export const FIELD_ORDER = ['booking_no', 'shipper', 'consignee', 'notify_party', 'vessel', 'voyage',
  'port_of_loading', 'port_of_discharge', 'etd', 'container_no', 'seal_no', 'goods_description',
  'total_cartons', 'net_weight_kg', 'gross_weight_kg', 'incoterm', 'currency', 'invoice_amount'];
// Rows a collapsed card shows first.
const PRIORITY = ['seal_no', 'container_no', 'net_weight_kg', 'gross_weight_kg', 'vessel', 'consignee',
  'booking_no', 'total_cartons', 'shipper', 'voyage', 'goods_description', 'incoterm', 'invoice_amount',
  'currency', 'etd', 'port_of_loading', 'port_of_discharge', 'notify_party'];

const COLOR = { source: '#0f8a85', issued: '#2268b0', bad: '#d3423a', ok: '#2b9a52', warn: '#c9861a' };
const HEAD = 36, FOOT = 26, SECT = 20, PADB = 5, MINGAP = 22, PADY = 14, PADX = 10;
const COLLAPSE_AT = 5, SHOW = 4;
// Blast radius: each copy hop draws this much later than the one before.
const HOP_MS = 260;
const CHIP_MAX = 10;
const RH_STEPS = [26, 25, 24, 23, 22, 21, 20, 19, 18];

export const fieldName = field => field.replace(/_kg$/, '').replace(/_no$/, ' number').replaceAll('_', ' ');
export function documentName(type) {
  if (DOCUMENT_NAMES[type]) return DOCUMENT_NAMES[type];
  const text = String(type).replaceAll('_', ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}
const capitalise = text => text.charAt(0).toUpperCase() + text.slice(1);
const rank = (list, value) => { const i = list.indexOf(value); return i < 0 ? list.length : i; };
const docOf = key => key.split('/')[1];
const CHEV = '<svg viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M2 3.6l3 3 3-3"/></svg>';
const DOC_ICO = '<svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" aria-hidden="true"><path d="M4 1.8h5.2L12.4 5v9.2H4z"/><path d="M9 1.9V5.2h3.3M6 8.3h4.4M6 10.9h4.4" stroke-linecap="round"/></svg>';

function html(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content != null) node.innerHTML = content;
  return node;
}
const esc = text => String(text).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

// ------------------------------------------------------------------ model
function buildModel(graph, findings) {
  const nodeById = new Map(graph.nodes.map(node => [node.id, node]));
  const docs = new Map();
  const rows = new Map();
  for (const node of graph.nodes) {
    if (node.label !== 'Document') continue;
    const type = node.props.type ?? docOf(node.key);
    docs.set(type, {
      type, role: node.props.role === 'source' ? 'source' : 'issued', name: documentName(type),
      rows: [], upstream: new Set(), depth: 0,
    });
  }
  const lineField = new Map();
  for (const finding of findings) {
    if (finding.check !== 'C3' || !LINE_FIELDS[finding.field]) continue;
    for (const key of finding.path_node_keys) lineField.set(key, LINE_FIELDS[finding.field]);
  }

  const values = new Map();
  for (const node of graph.nodes) {
    const doc = docs.get(docOf(node.key));
    if (!doc) continue;
    if (node.label === 'Value') {
      const row = {
        key: node.key, doc: doc.type, kind: node.props.current === false ? 'prev' : 'value',
        field: node.props.field, label: fieldName(node.props.field), raw: String(node.props.raw),
        norm: String(node.props.norm ?? node.props.raw), rev: node.props.rev ?? 1, line: 0,
      };
      rows.set(row.key, row);
      const group = values.get(doc.type + '/' + row.field) ?? [];
      group.push(row);
      values.set(doc.type + '/' + row.field, group);
    } else if (node.label === 'Line') {
      const field = lineField.get(node.key) ?? 'gross_kg_raw';
      const row = {
        key: node.key, doc: doc.type, kind: 'line', field: 'line_' + node.props.no, line: node.props.no,
        label: 'line ' + node.props.no + ' ' + LINE_LABELS[field], raw: String(node.props[field] ?? ''), rev: node.props.rev ?? 1,
      };
      row.title = [`Line ${node.props.no}`, node.props.description, node.props.cartons + ' cartons',
        'net ' + (node.props.net_kg_raw ?? node.props.net_kg), 'gross ' + (node.props.gross_kg_raw ?? node.props.gross_kg)]
        .filter(Boolean).join(' · ');
      rows.set(row.key, row);
    }
  }
  // Value rows ordered by field; each current value is followed by its superseded revisions.
  for (const [id, group] of values) {
    const doc = docs.get(id.split('/')[0]);
    group.sort((a, b) => (a.kind === 'prev') - (b.kind === 'prev') || b.rev - a.rev);
    const current = group.find(row => row.kind === 'value');
    group.forEach(row => { if (row.kind === 'prev') row.parent = current?.key ?? null; });
    doc.rows.push(...group);
  }
  const lineRows = [];
  for (const doc of docs.values()) {
    const byField = new Map();
    for (const row of doc.rows) byField.set(row.field, [...(byField.get(row.field) ?? []), row]);
    const fields = [...byField.keys()].sort((a, b) => rank(FIELD_ORDER, a) - rank(FIELD_ORDER, b) || a.localeCompare(b));
    doc.rows = fields.flatMap(field => byField.get(field));
    lineRows.push(...[...rows.values()].filter(row => row.kind === 'line' && row.doc === doc.type).sort((a, b) => a.line - b.line));
  }
  for (const row of lineRows) docs.get(row.doc).rows.push(row);

  const byCopy = new Map();
  const byOrigin = new Map();
  const edgeById = new Map();
  const pairs = new Map();
  for (const edge of graph.edges) {
    const from = nodeById.get(edge.source)?.key;
    const to = nodeById.get(edge.target)?.key;
    if (!rows.has(from) || !rows.has(to)) continue;
    if (edge.type === 'DERIVED_FROM') {
      const link = { id: edge.id, type: edge.type, copy: from, origin: to };
      byCopy.set(from, link);
      byOrigin.set(to, [...(byOrigin.get(to) ?? []), link]);
      edgeById.set(edge.id, link);
      const copyDoc = rows.get(from).doc, originDoc = rows.get(to).doc;
      if (copyDoc !== originDoc) {
        docs.get(copyDoc).upstream.add(originDoc);
        const id = originDoc + '>' + copyDoc;
        const pair = pairs.get(id) ?? { id, from: originDoc, to: copyDoc, n: 0 };
        pair.n++;
        pairs.set(id, pair);
      }
    } else if (edge.type === 'SUPERSEDES') {
      edgeById.set(edge.id, { id: edge.id, type: edge.type, copy: from, origin: to });
    }
  }
  // Column = lineage depth: sources first, then one step further for every copy hop.
  const depthOf = (doc, trail = new Set()) => {
    if (doc.depthDone) return doc.depth;
    trail.add(doc.type);
    const ups = [...doc.upstream].filter(type => !trail.has(type)).map(type => depthOf(docs.get(type), trail));
    trail.delete(doc.type);
    doc.depth = ups.length ? 1 + Math.max(...ups) : (doc.role === 'source' ? 0 : 1);
    doc.depthDone = true;
    return doc.depth;
  };
  for (const doc of docs.values()) depthOf(doc);

  const list = [...docs.values()].sort((a, b) => rank(DOC_ORDER, a.type) - rank(DOC_ORDER, b.type) || a.type.localeCompare(b.type));
  for (const doc of list) {
    const fields = doc.rows.filter(row => row.kind === 'value');
    doc.fieldCount = fields.length;
    doc.collapsible = fields.length > COLLAPSE_AT;
    const priority = row => rank(PRIORITY, row.field);
    doc.base = new Set((doc.collapsible ? [...fields].sort((a, b) => priority(a) - priority(b)).slice(0, SHOW) : fields).map(row => row.key));
  }
  const flagged = new Set(findings.map(finding => finding.about_key));
  return { docs, list, rows, byCopy, byOrigin, edgeById, pairs: [...pairs.values()], flagged,
    maxDepth: list.length ? Math.max(...list.map(doc => doc.depth)) : 0 };
}

// ------------------------------------------------------------------ controller
// The effect styles (chips, blast radius, comets, callouts) live in their own sheet next to this module.
function loadEffectStyles() {
  if (document.querySelector('link[data-lineage-fx]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = 'graph-fx.css';
  link.dataset.lineageFx = '';
  document.head.append(link);
}

export function createLineage({ stage, cards, headsEl, onRow, onHover, onClear }) {
  loadEffectStyles();
  const svg = id => document.getElementById(id);
  const gDefs = svg('defs'), gAgg = svg('agg'), gFoc = svg('foc'), gPorts = svg('ports'), gPills = svg('pills');
  // Chips on traced links, comets and callouts: above the cards, and never hidden by .focusing.
  const gChips = document.createElementNS(SVGNS, 'g');
  gChips.id = 'chips';
  svg('over').append(gChips);
  const L = { model: null, view: emptyView(), vs: new Map(), info: null, expanded: new Set(), order: null, blast: null };
  const registry = new Map();
  let seen = new Set();

  function emptyView() {
    // warn = amber (what-if preview), docs = whole cards to highlight, lift = one row raised above the rest.
    // hops = copy hop of each downstream row of a pinned value (blast radius), blast = that value's key,
    // swap = stale rows with what they say and what the source says now, chips = label traced links.
    return {
      rows: new Set(), bad: new Set(), ok: new Set(), warn: new Set(), docs: new Set(), edges: [], reveal: new Set(), sel: null, lift: null,
      hops: new Map(), blast: null, swap: new Map(), chips: false,
    };
  }

  // -------------------------------------------------------------- queries
  // A stale copy (C1) still says one thing while its source now says another.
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
    view.chips = true;
    if (pin) {
      chain.rows.forEach(k => view.reveal.add(k));
      // Blast radius: number every row this value feeds by its copy hop, and draw hop by hop.
      for (const { key: copy, hop } of chain.down) view.hops.set(copy, hop);
      if (view.hops.size) view.blast = key;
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
    view.chips = true;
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

  // Highlight an arbitrary set of graph keys (an Ask answer): the rows that exist on the cards, whole
  // cards for document keys, and the lineage that exists between the highlighted rows.
  function keysView(keys, { ref = null, tone = 'trace' } = {}) {
    const m = L.model, view = emptyView();
    if (!m) return view;
    for (const key of keys) {
      if (ref && !String(key).startsWith(ref + '/')) continue;
      if (m.rows.has(key)) view.rows.add(key);
      else {
        const parts = String(key).split('/');
        if (parts.length === 2 && m.docs.has(parts[1])) view.docs.add(parts[1]);
      }
    }
    if (!view.rows.size && !view.docs.size) return view;
    view.rows.forEach(key => view.reveal.add(key));
    const seenEdges = new Set();
    for (const link of m.edgeById.values()) {
      if (seenEdges.has(link.id) || !view.rows.has(link.copy) || !view.rows.has(link.origin)) continue;
      seenEdges.add(link.id);
      view.edges.push(edgeView(link, tone));
    }
    return view;
  }

  // -------------------------------------------------------------- DOM
  function build() {
    cards.innerHTML = '';
    headsEl.innerHTML = '';
    const m = L.model;
    m.list.forEach((doc, index) => {
      const card = html('div', 'card ' + doc.role);
      card.dataset.doc = doc.type;
      const body = html('div', 'cbody');
      const head = html('div', 'chead', `${DOC_ICO}<span class="name">${esc(doc.name)}</span>${doc.collapsible ? CHEV : ''}`);
      head.setAttribute('role', 'button');
      head.tabIndex = 0;
      head.title = doc.collapsible ? 'Show or hide all ' + doc.fieldCount + ' fields' : doc.name;
      const rows = html('div', 'rows');
      let sectionDone = false;
      for (const row of doc.rows) {
        if (row.kind === 'line' && !sectionDone) {
          rows.append(html('div', 'sect hid', 'Lines'));
          sectionDone = true;
        }
        const el = html('div', 'row hid ' + row.kind);
        el.dataset.key = row.key;
        el.tabIndex = 0;
        el.setAttribute('role', 'button');
        el.title = row.title ?? (row.kind === 'prev' ? `Previous value of ${row.label}: ${row.raw}` : `${capitalise(row.label)}: ${row.raw}`);
        row.baseTitle = el.title;
        el.setAttribute('aria-label', `${doc.name}, ${row.label}: ${row.raw}`);
        el.innerHTML = `<span class="lab">${esc(row.kind === 'prev' ? 'previous' : row.label)}</span><span class="val">${esc(row.raw)}</span>`;
        el.addEventListener('pointerenter', () => onHover(row.key));
        el.addEventListener('pointerleave', () => onHover(null));
        el.addEventListener('focus', () => onHover(row.key));
        el.addEventListener('blur', () => onHover(null));
        el.addEventListener('click', event => { event.stopPropagation(); onRow(row.key); });
        el.addEventListener('keydown', event => {
          if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onRow(row.key); }
        });
        rows.append(el);
        row.el = el;
        if (row.kind === 'line') doc.sectEl = rows.querySelector('.sect');
      }
      const foot = html('button', 'foot hid');
      foot.type = 'button';
      foot.addEventListener('click', event => { event.stopPropagation(); toggleExpand(doc.type); });
      const toggle = event => { event.stopPropagation(); if (doc.collapsible) toggleExpand(doc.type); };
      head.addEventListener('click', toggle);
      head.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggle(event); } });
      const badge = html('span', 'badge', doc.role === 'source' ? 'Source' : 'Issued');
      body.append(head, rows, foot, badge);
      card.append(body);
      cards.append(card);
      doc.el = card; doc.footEl = foot; doc.bodyEl = body; doc.headEl = head;
      card.style.setProperty('--i', index);
    });
    const names = depth => depth === 0 ? 'Source documents' : 'Issued · step ' + depth;
    for (let depth = 0; depth <= m.maxDepth; depth++) {
      const head = html('div', 'colhead', esc(names(depth)));
      head.dataset.col = depth;
      headsEl.append(head);
    }
  }

  function toggleExpand(type) {
    if (L.expanded.has(type)) L.expanded.delete(type);
    else {
      // One expanded card per column keeps every column inside the viewport.
      const depth = L.model.docs.get(type).depth;
      for (const doc of L.model.list) if (doc.depth === depth) L.expanded.delete(doc.type);
      L.expanded.add(type);
    }
    layout(false);
    applyClasses();
    redrawFor(380);
  }

  // -------------------------------------------------------------- layout
  function visibleSets() {
    const m = L.model, reveal = L.view.reveal;
    const out = new Map();
    for (const doc of m.list) {
      const expanded = L.expanded.has(doc.type);
      const vis = new Set();
      for (const row of doc.rows) {
        if (row.kind === 'line') vis.add(row.key);
        else if (row.kind === 'value' && (expanded || doc.base.has(row.key) || reveal.has(row.key) || m.flagged.has(row.key))) vis.add(row.key);
      }
      for (const row of doc.rows) {
        if (row.kind !== 'prev') continue;
        if (reveal.has(row.key) && row.parent) vis.add(row.parent);
        if (!row.parent || vis.has(row.parent)) vis.add(row.key);
      }
      const shown = doc.rows.filter(row => row.kind === 'value' && vis.has(row.key)).length;
      const hidden = doc.fieldCount - shown;
      out.set(doc.type, {
        vis, hidden, expanded, footer: doc.collapsible && (expanded || hidden > 0),
        lines: doc.rows.some(row => row.kind === 'line'),
      });
    }
    return out;
  }

  const heightAt = (doc, vs, rh) => {
    const v = vs.get(doc.type);
    return HEAD + v.vis.size * rh + (v.lines ? SECT : 0) + (v.footer ? FOOT : 0) + PADB + 2;
  };

  function placeColumns(columns, hs, H, geo) {
    columns.forEach((col, c) => {
      const heights = col.map(doc => hs.get(doc.type));
      let tops;
      if (c === 0) {
        const sum = heights.reduce((a, b) => a + b, 0);
        const gap = Math.min(col.length > 1 ? (H - 2 * PADY - sum) / (col.length - 1) : 0, 40);
        let y = Math.max(PADY, (H - (sum + gap * (col.length - 1))) / 2);
        tops = heights.map(h => { const top = y; y += h + gap; return top; });
      } else {
        const want = col.map((doc, i) => {
          let sum = 0, weight = 0;
          for (const pair of L.model.pairs) {
            if (pair.to !== doc.type || !geo.has(pair.from)) continue;
            const g = geo.get(pair.from);
            sum += pair.n * (g.top + g.h / 2); weight += pair.n;
          }
          return { i, c: weight ? sum / weight : H / 2 };
        });
        tops = new Array(col.length);
        let prev = PADY - MINGAP;
        want.forEach(w => { tops[w.i] = Math.max(w.c - heights[w.i] / 2, prev + MINGAP); prev = tops[w.i] + heights[w.i]; });
        let next = H - PADY + MINGAP;
        for (let k = want.length - 1; k >= 0; k--) { tops[k] = Math.min(tops[k], next - MINGAP - heights[k]); next = tops[k]; }
        tops = tops.map(t => Math.max(PADY, t));
      }
      col.forEach((doc, i) => geo.set(doc.type, { top: tops[i], h: heights[i] }));
    });
  }

  // Order documents inside each column to cut crossings: sweeps by weighted neighbour position.
  function computeOrder(H, vs) {
    const m = L.model;
    const ncol = m.maxDepth + 1;
    const columns = Array.from({ length: ncol }, () => []);
    m.list.forEach(doc => columns[doc.depth].push(doc));
    const hs = new Map(m.list.map(doc => [doc.type, heightAt(doc, vs, 22)]));
    const score = (doc, geo, side, fallback) => {
      let sum = 0, weight = 0;
      for (const pair of m.pairs) {
        const other = side === 'down' ? pair.to : pair.from;
        if ((side === 'down' ? pair.from : pair.to) !== doc.type || !geo.has(other)) continue;
        const g = geo.get(other);
        sum += pair.n * (g.top + g.h / 2); weight += pair.n;
      }
      return weight ? sum / weight : fallback;
    };
    for (let pass = 0; pass < 3; pass++) {
      const geo = new Map();
      placeColumns(columns, hs, H, geo);
      const down = new Map(columns[0].map(doc => [doc.type, score(doc, geo, 'down', 1e9)]));
      columns[0].sort((a, b) => down.get(a.type) - down.get(b.type));
      const fresh = new Map();
      placeColumns(columns, hs, H, fresh);
      for (let c = 1; c < ncol; c++) {
        const up = new Map(columns[c].map(doc => [doc.type, score(doc, fresh, 'up', H / 2)]));
        columns[c].sort((a, b) => up.get(a.type) - up.get(b.type));
      }
    }
    return columns;
  }

  function layout(first) {
    const m = L.model, W = stage.clientWidth, H = stage.clientHeight;
    if (!m || !W || !H) return;
    const vs = visibleSets();
    L.vs = vs;
    const ncol = m.maxDepth + 1;
    if (!L.order) L.order = computeOrder(H, vs);
    const columns = L.order;
    const gapMin = 38;
    const cardW = Math.min(218, Math.floor((W - 2 * PADX - (ncol - 1) * gapMin) / ncol));
    const gap = ncol > 1 ? (W - 2 * PADX - ncol * cardW) / (ncol - 1) : 0;
    let rh = RH_STEPS[RH_STEPS.length - 1];
    for (const candidate of RH_STEPS) {
      rh = candidate;
      const fits = columns.every(col => col.reduce((s, d) => s + heightAt(d, vs, candidate), 0) + (col.length - 1) * MINGAP + 2 * PADY <= H);
      if (fits) break;
    }
    const hs = new Map(m.list.map(doc => [doc.type, heightAt(doc, vs, rh)]));
    const geo = new Map();
    placeColumns(columns, hs, H, geo);
    for (const doc of m.list) {
      const g = geo.get(doc.type), v = vs.get(doc.type);
      g.x = PADX + doc.depth * (cardW + gap); g.w = cardW;
      const style = doc.el.style;
      style.left = g.x + 'px'; style.top = g.top + 'px'; style.width = g.w + 'px'; style.height = g.h + 'px';
      doc.bodyEl.style.setProperty('--rh', rh + 'px');
      doc.rows.forEach(row => row.el.classList.toggle('hid', !v.vis.has(row.key)));
      if (doc.sectEl) doc.sectEl.classList.toggle('hid', !v.lines);
      doc.footEl.classList.toggle('hid', !v.footer);
      doc.el.classList.toggle('expanded', v.expanded);
      doc.headEl.setAttribute('aria-expanded', doc.collapsible ? String(v.expanded) : 'true');
    }
    L.info = { geo, cardW, gap, rh };
    headsEl.querySelectorAll('.colhead').forEach(el => {
      const depth = +el.dataset.col;
      el.style.left = PADX + depth * (cardW + gap) + 'px';
      el.style.width = cardW + 'px';
    });
    if (first) {
      requestAnimationFrame(() => {
        m.list.forEach(doc => doc.el.classList.add('in-view'));
        setTimeout(() => document.body.classList.add('ready'), 700);
        redrawFor(900);
      });
    }
  }

  // -------------------------------------------------------------- classes
  function footText(doc) {
    const v = L.vs.get(doc.type);
    if (!v || !v.footer) return '';
    const hidden = doc.rows.filter(row => row.kind === 'value' && !v.vis.has(row.key) && L.view.rows.has(row.key)).length;
    const base = v.expanded ? 'Show fewer fields' : `+${v.hidden} more field${v.hidden === 1 ? '' : 's'}`;
    return base + (hidden && !v.expanded ? ` · ${hidden} in this trace` : '') + CHEV;
  }

  function applyClasses() {
    const m = L.model, view = L.view, focusing = view.rows.size > 0 || view.docs.size > 0;
    stage.classList.toggle('focusing', focusing);
    const inDocs = new Set(view.docs), badDocs = new Set(), okDocs = new Set(), warnDocs = new Set();
    view.rows.forEach(key => inDocs.add(m.rows.get(key).doc));
    view.bad.forEach(key => badDocs.add(m.rows.get(key).doc));
    view.ok.forEach(key => okDocs.add(m.rows.get(key).doc));
    view.warn.forEach(key => warnDocs.add(m.rows.get(key).doc));
    // A newly pinned value replays its blast-radius flash, even on rows the last one also reached.
    const replay = view.blast !== L.blast;
    L.blast = view.blast;
    if (replay) {
      for (const row of m.rows.values()) row.el.classList.remove('blast');
      void cards.offsetWidth;
    }
    for (const doc of m.list) {
      doc.el.classList.toggle('dim', focusing && !inDocs.has(doc.type));
      doc.el.classList.toggle('in', focusing && inDocs.has(doc.type));
      doc.el.classList.toggle('bad', badDocs.has(doc.type));
      doc.el.classList.toggle('warn', warnDocs.has(doc.type) && !badDocs.has(doc.type));
      doc.el.classList.toggle('ok', okDocs.has(doc.type) && !badDocs.has(doc.type));
      let hot = false;
      for (const row of doc.rows) {
        const inView = view.rows.has(row.key);
        const bad = view.bad.has(row.key), ok = view.ok.has(row.key), warn = view.warn.has(row.key);
        row.el.classList.toggle('on', inView && !bad && !ok && !warn);
        row.el.classList.toggle('bad', bad);
        row.el.classList.toggle('warn', warn && !bad);
        row.el.classList.toggle('ok', ok && !bad);
        row.el.classList.toggle('lift', view.lift === row.key);
        row.el.classList.toggle('sel', view.sel === row.key);
        row.el.classList.toggle('flag', m.flagged.has(row.key) && !bad);
        const hop = view.hops.get(row.key);
        row.el.classList.toggle('blast', hop !== undefined);
        if (hop !== undefined) {
          row.el.dataset.hop = hop;
          row.el.style.setProperty('--hop', hop);
        } else if (row.el.dataset.hop) {
          delete row.el.dataset.hop;
          row.el.style.removeProperty('--hop');
        }
        row.el.classList.toggle('blast-src', view.blast === row.key);
        const swap = view.swap.get(row.key);
        row.el.classList.toggle('struck', Boolean(swap));
        row.el.title = swap ? `Still says ${swap.says}. The source now says ${swap.expected}.` : row.baseTitle;
        if (inView && row.el.classList.contains('hid')) hot = true;
      }
      doc.footEl.classList.toggle('hot', hot);
      doc.footEl.innerHTML = footText(doc);
    }
  }

  // -------------------------------------------------------------- drawing
  function up(layer, id, tag, attrs) {
    let el = registry.get(id);
    if (!el) {
      el = document.createElementNS(SVGNS, tag);
      layer.append(el);
      registry.set(id, el);
      el._fresh = true;
    } else el._fresh = false;
    for (const k in attrs) el.setAttribute(k, attrs[k]);
    seen.add(id);
    return el;
  }
  function sweep() {
    for (const [id, el] of registry) if (!seen.has(id)) { el.remove(); registry.delete(id); }
  }
  const safe = text => text.replace(/[^a-zA-Z0-9]/g, '_');

  function gradient(id, x1, x2, c1, c2) {
    const g = up(gDefs, 'grad:' + id, 'linearGradient', { id: 'gr' + safe(id), gradientUnits: 'userSpaceOnUse', x1, x2, y1: 0, y2: 0 });
    if (g._fresh) {
      g._s1 = document.createElementNS(SVGNS, 'stop'); g._s1.setAttribute('offset', '0');
      g._s2 = document.createElementNS(SVGNS, 'stop'); g._s2.setAttribute('offset', '1');
      g.append(g._s1, g._s2);
    }
    g._s1.setAttribute('stop-color', c1); g._s2.setAttribute('stop-color', c2);
    return `url(#gr${safe(id)})`;
  }

  const spread = (x1, x2) => Math.max(26, Math.min(150, (x2 - x1) * 0.5));
  const bez = (x1, y1, x2, y2) => {
    const dx = spread(x1, x2);
    return `M${x1.toFixed(1)},${y1.toFixed(1)} C${(x1 + dx).toFixed(1)},${y1.toFixed(1)} ${(x2 - dx).toFixed(1)},${y2.toFixed(1)} ${x2.toFixed(1)},${y2.toFixed(1)}`;
  };
  function bezAt(x1, y1, x2, y2, t) {
    const dx = spread(x1, x2), u = 1 - t;
    return {
      x: u * u * u * x1 + 3 * u * u * t * (x1 + dx) + 3 * u * t * t * (x2 - dx) + t * t * t * x2,
      y: u * u * u * y1 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y2,
    };
  }
  function pointAtX(x1, y1, x2, y2, tx) {
    let best = { d: 1e9, x: 0, y: 0 };
    for (let i = 0; i <= 60; i++) {
      const p = bezAt(x1, y1, x2, y2, i / 60);
      if (Math.abs(p.x - tx) < best.d) best = { d: Math.abs(p.x - tx), x: p.x, y: p.y };
    }
    return best;
  }
  const arrowPoints = (x, y, s) => `${x - s * 1.25},${y - s * 0.8} ${x},${y} ${x - s * 1.25},${y + s * 0.8}`;

  // Links that would run behind a card in a column they skip go through a free corridor instead.
  function route(x1, y1, x2, y2, fromDoc, toDoc, geo, lanes, laneStep) {
    const m = L.model, d0 = m.docs.get(fromDoc).depth, d1 = m.docs.get(toDoc).depth;
    const natural = { d: bez(x1, y1, x2, y2), seg: [x1, y1, x2, y2] };
    if (d1 - d0 < 2) return natural;
    const obstacles = m.list.filter(doc => doc.depth > d0 && doc.depth < d1).map(doc => ({ depth: doc.depth, ...geo.get(doc.type) }));
    let hit = null;
    for (let i = 0; i <= 48 && !hit; i++) {
      const p = bezAt(x1, y1, x2, y2, i / 48);
      hit = obstacles.find(o => p.x > o.l + 10 && p.x < o.r - 10 && p.y > o.t - 2 && p.y < o.b + 2);
    }
    if (!hit) return natural;
    const col = obstacles.filter(o => o.depth === hit.depth).sort((a, b) => a.t - b.t);
    const left = Math.min(...col.map(o => o.l)), right = Math.max(...col.map(o => o.r));
    const yc = bezAt(x1, y1, x2, y2, Math.min(1, Math.max(0, (left + right - 2 * x1) / (2 * (x2 - x1))))).y;
    const candidates = [{ y: col[0].t - 16, kind: 'top' }];
    for (let i = 0; i + 1 < col.length; i++) {
      if (col[i + 1].t - col[i].b >= 30) candidates.push({ y: (col[i].b + col[i + 1].t) / 2, kind: 'gap' });
    }
    candidates.push({ y: col[col.length - 1].b + 16, kind: 'bot' });
    candidates.sort((a, b) => Math.abs(a.y - yc) - Math.abs(b.y - yc));
    const c = candidates[0], laneKey = `${hit.depth}:${c.kind}:${Math.round(c.y)}`;
    const lane = lanes.get(laneKey) ?? 0;
    lanes.set(laneKey, lane + 1);
    let ym = c.y;
    if (c.kind === 'top') ym -= laneStep * lane;
    else if (c.kind === 'bot') ym += laneStep * lane;
    else ym += (lane % 2 ? 1 : -1) * Math.ceil(lane / 2) * laneStep;
    const xa = left - 12, xb = right + 12;
    const dxa = Math.max(14, (xa - x1) * 0.5), dxb = Math.max(14, (x2 - xb) * 0.5);
    const f = n => n.toFixed(1);
    const d = `M${f(x1)},${f(y1)} C${f(x1 + dxa)},${f(y1)} ${f(xa - dxa)},${f(ym)} ${f(xa)},${f(ym)} L${f(xb)},${f(ym)} `
      + `C${f(xb + dxb)},${f(ym)} ${f(x2 - dxb)},${f(y2)} ${f(x2)},${f(y2)}`;
    return { d, seg: [xb, ym, x2, y2] };
  }

  function redraw() {
    const m = L.model, view = L.view;
    if (!m || !L.info) return;
    seen = new Set();
    const sr = stage.getBoundingClientRect();
    const geo = new Map();
    for (const doc of m.list) {
      const r = doc.el.getBoundingClientRect();
      geo.set(doc.type, { l: r.left - sr.left, r: r.right - sr.left, t: r.top - sr.top, b: r.bottom - sr.top, cy: (r.top + r.bottom) / 2 - sr.top });
    }
    const gap = L.info.gap;
    const outs = new Map(), ins = new Map();
    for (const pair of m.pairs) {
      outs.set(pair.from, [...(outs.get(pair.from) ?? []), pair]);
      ins.set(pair.to, [...(ins.get(pair.to) ?? []), pair]);
    }
    const slotY = (list, doc, pair, other) => {
      const g = geo.get(doc);
      const sorted = [...list].sort((a, b) => geo.get(a[other]).cy - geo.get(b[other]).cy);
      const i = sorted.indexOf(pair), n = sorted.length;
      const top = g.t + HEAD + 4, bottom = g.b - 8;
      return n === 1 ? (g.t + g.b) / 2 + 8 : top + ((bottom - top) * (i + 0.5)) / n;
    };
    const placed = [], aggLanes = new Map(), focLanes = new Map();
    const maxN = Math.max(1, ...m.pairs.map(pair => pair.n));
    for (const pair of [...m.pairs].sort((a, b) => b.n - a.n)) {
      const a = geo.get(pair.from), b = geo.get(pair.to);
      const y1 = slotY(outs.get(pair.from), pair.from, pair, 'to'), y2 = slotY(ins.get(pair.to), pair.to, pair, 'from');
      const w = 2 + (pair.n / maxN) * 8, s = 4.2 + w * 0.55;
      const x1 = a.r, x2 = b.l, xe = x2 - s * 1.25 + 1;
      const c1 = m.docs.get(pair.from).role === 'source' ? COLOR.source : COLOR.issued;
      const rt = route(x1, y1, xe, y2, pair.from, pair.to, geo, aggLanes, 12);
      const title = `${pair.n} value${pair.n === 1 ? '' : 's'} copied from ${m.docs.get(pair.from).name} into ${m.docs.get(pair.to).name}`;
      up(gAgg, 'agg:' + pair.id, 'path', { class: 'agg', d: rt.d, 'stroke-width': w.toFixed(1), stroke: gradient('a' + pair.id, x1, xe, c1, COLOR.issued) });
      up(gAgg, 'aga:' + pair.id, 'polygon', { class: 'agg-arrow', points: arrowPoints(x2, y2, s) });
      // Count pill: on the last bezier segment, away from arrowheads and from other pills.
      const seg = rt.seg, span = m.docs.get(pair.to).depth - m.docs.get(pair.from).depth;
      const centre = span > 1 ? (seg[0] + seg[2]) / 2 : (x1 + xe) / 2;
      let spot = null;
      const reach = Math.max(0, Math.min(centre - seg[0], xe - 20 - centre));
      for (const off of [0, 8, -8, 16, -16, 24, -24, 32, -32, 40, -40]) {
        if (Math.abs(off) > reach + 4 && off !== 0) continue;
        const p = pointAtX(seg[0], seg[1], seg[2], seg[3], centre + off);
        if (!placed.some(q => Math.abs(q.x - p.x) < 26 && Math.abs(q.y - p.y) < 19)) { spot = p; break; }
      }
      spot = spot ?? pointAtX(seg[0], seg[1], seg[2], seg[3], centre);
      placed.push(spot);
      const pill = up(gPills, 'pill:' + pair.id, 'g', { class: 'pill', transform: `translate(${spot.x.toFixed(1)},${spot.y.toFixed(1)})` });
      if (pill._fresh) {
        const rect = document.createElementNS(SVGNS, 'rect');
        for (const [k, v] of Object.entries({ x: -10, y: -8, width: 20, height: 16, rx: 8 })) rect.setAttribute(k, v);
        const text = document.createElementNS(SVGNS, 'text');
        const tip = document.createElementNS(SVGNS, 'title');
        pill.append(rect, text, tip);
      }
      pill.querySelector('text').textContent = pair.n;
      pill.querySelector('title').textContent = title;
    }

    // row-level lines of the current view
    const anchor = (key, side) => {
      const row = m.rows.get(key), doc = m.docs.get(row.doc), g = geo.get(row.doc);
      let y, hidden = false;
      if (!row.el.classList.contains('hid')) {
        const r = row.el.getBoundingClientRect();
        y = r.top + r.height / 2 - sr.top;
      } else {
        hidden = true;
        if (!doc.footEl.classList.contains('hid')) {
          const r = doc.footEl.getBoundingClientRect();
          y = r.top + r.height / 2 - sr.top;
        } else y = g.t + HEAD / 2;
      }
      return { x: side === 'R' ? g.r : g.l, y, hidden };
    };
    const dot = (id, a, color) => up(gPorts, 'p:' + id, 'circle', {
      class: 'port fade' + (a.hidden ? ' hollow' : ''), cx: a.x, cy: a.y, r: 3.8, fill: a.hidden ? '#fff' : color, stroke: a.hidden ? color : '#fff', 'stroke-width': a.hidden ? 2 : 1.6,
    });
    // A pinned blast radius gets fresh elements (so the lines redraw hop by hop) and staggered delays.
    const prefix = view.blast ? 'b:' : '';
    const delayOf = (e, extra = 0) => {
      const hop = view.hops.get(e.b);
      return hop ? `animation-delay:${(hop - 1) * HOP_MS + extra}ms` : '';
    };
    const chips = [];
    for (const e of view.edges) {
      const ra = m.rows.get(e.a), rb = m.rows.get(e.b);
      if (!ra || !rb) continue;
      const id = prefix + e.id;
      const tone = e.tone, colour = tone === 'bad' ? COLOR.bad : tone === 'ok' ? COLOR.ok : tone === 'preview' ? COLOR.warn : null;
      const dashed = tone === 'preview';
      const originColour = m.docs.get(ra.doc).role === 'source' ? COLOR.source : COLOR.issued;
      if (ra.doc === rb.doc) {
        const A = anchor(e.a, 'R'), B = anchor(e.b, 'R'), bulge = e.sup ? 16 : 24;
        up(gFoc, 'f:' + id, 'path', {
          class: 'flow ' + tone + (e.sup ? ' sup' : ' draw'), d: `M${A.x},${A.y} C${A.x + bulge},${A.y} ${B.x + bulge},${B.y} ${B.x},${B.y}`, pathLength: 1,
        });
        dot(id + 'a', A, colour ?? originColour); dot(id + 'b', B, colour ?? originColour);
        continue;
      }
      const A = anchor(e.a, 'R'), B = anchor(e.b, 'L');
      const s = 5.5;
      const x2 = e.arrow ? B.x - s * 1.25 + 1 : B.x;
      const rt = route(A.x, A.y, x2, B.y, ra.doc, rb.doc, geo, focLanes, 7);
      // A preview link is dashed and static: pathLength would turn its dashes into fractions.
      const attrs = { class: 'flow ' + (dashed ? '' : 'draw ') + tone + (e.cmp ? ' cmp' : ''), d: rt.d, style: delayOf(e) };
      if (!dashed) attrs.pathLength = 1;
      if (!colour) attrs.stroke = gradient('f' + e.id, A.x, x2, originColour, COLOR.issued);
      const path = up(gFoc, 'f:' + id, 'path', attrs);
      if (e.arrow) up(gFoc, 'fa:' + id, 'polygon', { class: 'flow-arrow fade ' + tone, points: arrowPoints(B.x, B.y, s), style: delayOf(e, 220), ...(colour ? {} : { fill: COLOR.issued }) });
      dot(id + 'a', A, colour ?? originColour).setAttribute('style', delayOf(e));
      if (!e.arrow) dot(id + 'b', B, colour ?? COLOR.issued);
      if (view.chips && e.arrow) {
        const chip = chipOf(ra, rb);
        if (chip) chips.push({ id, path, chip, style: delayOf(e, 300) });
      }
    }
    drawChips(chips, geo);
    sweep();
  }

  // What a traced link means: copied exactly (=), the same value written another way (≡ norm),
  // or a copy that disagrees with its origin (≠). Lines and values without a norm get no chip.
  function chipOf(origin, copy) {
    if (copy.kind !== 'value' || origin.kind === 'line' || origin.norm === undefined || copy.norm === undefined) return null;
    const from = m => documentName(m.doc);
    if (origin.norm !== copy.norm) {
      return { kind: 'diff', text: '≠', title: `${from(origin)} says ${origin.raw}; ${from(copy)} says ${copy.raw}. They do not match.` };
    }
    if (origin.raw === copy.raw) return { kind: 'same', text: '=', title: `Copied exactly: ${copy.raw}` };
    // Short values (weights, counts, codes) show their normalised form; long text keeps the chip small.
    return {
      kind: 'fmt', text: copy.norm.length > CHIP_MAX ? '≡' : '≡ ' + copy.norm,
      title: `${from(origin)} writes ${origin.raw} and ${from(copy)} writes ${copy.raw}: the same value, ${copy.norm}.`,
    };
  }

  // Each chip sits on its link in the open space between cards, clear of the other chips. A chip
  // whose text does not fit anywhere shrinks to its symbol (the tooltip keeps the whole story).
  const CHIP_TS = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.18, 0.82];
  function drawChips(chips, geo) {
    const placed = [];
    const clear = (x, y, w) => {
      const l = x - w / 2 - 3, r = x + w / 2 + 3, t = y - 11, b = y + 11;
      for (const g of geo.values()) if (l < g.r && r > g.l && t < g.b && b > g.t) return false;
      return !placed.some(q => l < q.r && r > q.l && t < q.b && b > q.t);
    };
    for (const { id, path, chip, style } of chips) {
      let len = 0;
      try { len = path.getTotalLength(); } catch { continue; }
      if (!len) continue;
      const g = up(gChips, 'c:' + id, 'g', { class: 'echip ' + chip.kind, style });
      if (g._fresh) {
        g.append(document.createElementNS(SVGNS, 'rect'), document.createElementNS(SVGNS, 'text'), document.createElementNS(SVGNS, 'title'));
      }
      const text = g.querySelector('text');
      const fit = label => {
        if (g._text !== label) {
          g._text = label;
          text.textContent = label;
          g._w = Math.max(17, Math.ceil(text.getComputedTextLength()) + 11);
          const rect = g.querySelector('rect');
          for (const [k, v] of Object.entries({ x: -g._w / 2, y: -8.5, width: g._w, height: 17, rx: 8.5 })) rect.setAttribute(k, v);
        }
        for (const t of CHIP_TS) {
          const p = path.getPointAtLength(len * t);
          if (clear(p.x, p.y, g._w)) return p;
        }
        return null;
      };
      let spot = fit(chip.text);
      if (!spot && chip.text.length > 1) spot = fit(chip.text.charAt(0));
      spot = spot ?? path.getPointAtLength(len / 2);
      placed.push({ l: spot.x - g._w / 2, r: spot.x + g._w / 2, t: spot.y - 9, b: spot.y + 9 });
      g.setAttribute('transform', `translate(${spot.x.toFixed(1)},${spot.y.toFixed(1)})`);
      g.querySelector('title').textContent = chip.title;
    }
  }

  const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

  // A bright dot that runs along a link as it is drawn (the ripple of a change).
  function comet(edgeId, tone, ms) {
    const path = registry.get('f:' + edgeId);
    if (!path || reducedMotion()) return;
    let len = 0;
    try { len = path.getTotalLength(); } catch { return; }
    const head = document.createElementNS(SVGNS, 'circle');
    head.setAttribute('r', '4.6');
    head.setAttribute('class', 'comet ' + tone);
    gChips.append(head);
    const start = performance.now();
    const step = now => {
      let t = Math.min(1, (now - start) / ms);
      const eased = 1 - (1 - t) * (1 - t);
      try {
        const p = path.getPointAtLength(len * eased);
        head.setAttribute('cx', p.x.toFixed(1));
        head.setAttribute('cy', p.y.toFixed(1));
      } catch { t = 1; }
      if (t < 1) requestAnimationFrame(step);
      else {
        head.classList.add('gone');
        setTimeout(() => head.remove(), 320);
      }
    };
    requestAnimationFrame(step);
  }

  // A short-lived bubble over a row ("should be RS47882505") when the ripple reaches it.
  function callout(key, text, tone = 'bad') {
    const row = L.model?.rows.get(key);
    if (!row || row.el.classList.contains('hid')) return;
    const sr = stage.getBoundingClientRect(), r = row.el.getBoundingClientRect();
    const g = document.createElementNS(SVGNS, 'g');
    g.setAttribute('class', 'callout ' + tone);
    const rect = document.createElementNS(SVGNS, 'rect');
    const label = document.createElementNS(SVGNS, 'text');
    label.textContent = text;
    g.append(rect, label);
    gChips.append(g);
    const w = Math.ceil(label.getComputedTextLength()) + 16;
    for (const [k, v] of Object.entries({ x: -w / 2, y: -10, width: w, height: 20, rx: 6 })) rect.setAttribute(k, v);
    let y = r.top - sr.top - 12;
    if (y < 12) y = r.bottom - sr.top + 12;
    const x = Math.min(Math.max(r.left + r.width / 2 - sr.left, w / 2 + 4), sr.width - w / 2 - 4);
    g.setAttribute('transform', `translate(${x.toFixed(1)},${y.toFixed(1)})`);
    setTimeout(() => g.remove(), reducedMotion() ? 1800 : 2600);
  }

  let raf = 0, until = 0;
  function redrawFor(ms) {
    until = Math.max(until, performance.now() + ms);
    redraw();
    if (!raf) {
      raf = requestAnimationFrame(function tick() {
        redraw();
        raf = performance.now() < until ? requestAnimationFrame(tick) : 0;
      });
    }
  }

  // -------------------------------------------------------------- public
  function show(view, { layout: relayout = true } = {}) {
    if (!L.model) return;
    L.view = view ?? emptyView();
    if (relayout) layout(false);
    applyClasses();
    redrawFor(relayout ? 380 : 60);
  }

  function load(graph, findings) {
    registry.forEach(el => el.remove());
    registry.clear();
    document.body.classList.remove('ready');
    L.model = buildModel(graph, findings);
    L.view = emptyView();
    L.expanded = new Set();
    L.order = null;
    build();
    layout(true);
    applyClasses();
    return L.model;
  }

  function pulse(keys, tone = 'bad') {
    const suffix = tone === 'preview' ? '-warn' : '';
    for (const key of keys) {
      const row = L.model.rows.get(key);
      if (!row) continue;
      row.el.classList.remove('pulse', 'pulse-warn');
      void row.el.offsetWidth;
      row.el.classList.add('pulse' + suffix);
      const card = L.model.docs.get(row.doc).el;
      card.classList.remove('ping', 'ping-warn');
      void card.offsetWidth;
      card.classList.add('ping' + suffix);
    }
  }

  stage.addEventListener('click', event => { if (!event.target.closest('.card')) onClear(); });
  new ResizeObserver(() => {
    if (L.model) { layout(false); redrawFor(300); }
  }).observe(stage);

  return {
    load, show, pulse, emptyView, valueView, findingView, correctedView, keysView, edgeView, chainOf, linkBetween,
    swapOf, comet, callout,
    get model() { return L.model; },
    has: key => Boolean(L.model?.rows.has(key)),
    edge: id => L.model?.edgeById.get(id),
    isHidden: key => L.model?.rows.get(key)?.el.classList.contains('hid') ?? false,
  };
}
