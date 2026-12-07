import { documentName, fieldName } from './lineage.js';
import { placeGraphTargets, startGraphMotion } from './graph-motion.js';

const SVG = 'http://www.w3.org/2000/svg';
const DETAIL = new Set(['Value', 'Line']);
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const MIN_SCALE = .14;
const MAX_SCALE = 5;
const WEIGHT_LABELS = { gross_cargo_weight: 'Cargo', planned_vgm: 'Planned VGM', verified_vgm: 'Verified VGM', weighed_gross_mass: 'Weighed' };
const REFERENCE_LABELS = { bill_of_lading: 'B/L', booking: 'Booking', shipping_bill: 'SB', bill_of_entry: 'BoE',
  manifest: 'IGM', invoice: 'Invoice', other: 'Ref' };
const squareDistance = (a, b) => (a.x - b.x) ** 2 + (a.y - b.y) ** 2;
const motionOK = () => !matchMedia('(prefers-reduced-motion: reduce)').matches;

function svg(tag, attributes = {}) {
  const element = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}

function label(node) {
  const props = node.props;
  if (node.label === 'Document') return documentName(props.type);
  if (node.label === 'Value') return fieldName(props.field);
  if (node.label === 'Line') return `Line ${props.no}`;
  if (node.label === 'Finding') return `${props.check} · ${fieldName(node.key.split('/').at(-1).split('@')[0])}`;
  if (node.label === 'EvidenceCase') return props.vessel ? `Case · ${props.vessel}` : props.bill_of_lading || props.title;
  if (node.label === 'EvidenceBay') return `Bay ${props.number}`;
  if (node.label === 'WeightObservation') return props.container_id || 'Weight record';
  if (node.label === 'SealObservation') return props.party && props.party !== 'unknown' ? `${props.seal_no} · ${props.party}` : props.seal_no;
  if (node.label === 'EvidenceReference') return `${REFERENCE_LABELS[props.kind] || 'Ref'} · ${props.value}`;
  if (node.label === 'AggregateObservation') return props.label || 'Published figure';
  if (node.label === 'SlotObservation') return `Slot ${props.slot}`;
  if (node.label === 'Decision') return `→ ${props.container_no || 'no link'}`;
  return props.name || props.number || node.key;
}

function subtitle(node) {
  if (node.label === 'Value') return String(node.props.raw);
  if (node.label === 'Line') return node.props.description ?? '';
  if (node.label === 'WeightObservation') {
    const basis = WEIGHT_LABELS[node.props.basis] || 'Weight';
    const amount = Number.isFinite(node.props.kg) ? `${node.props.kg.toLocaleString('en')} kg`
      : `${node.props.raw_amount} ${node.props.unit}`;
    return `${basis} · ${amount}`;
  }
  if (node.label === 'AggregateObservation') return `${node.props.value} ${node.props.unit || ''}`.trim();
  if (node.label === 'SlotObservation') return `Figure 6 · ${node.props.raw_amount} ${node.props.unit}`;
  if (node.label === 'Decision') {
    const status = { confirmed: 'Linked', proposed: 'Review', rejected: 'Rejected' }[node.props.status] || 'Decision';
    const method = String(node.props.method || '');
    const by = method.startsWith('rule:') ? 'ID + weight' : method.startsWith('llm:') ? 'Haiku + verifier'
      : method.startsWith('human:') ? 'reviewer' : method;
    return `${status} · ${by}`;
  }
  return '';
}

function dimensions(node) {
  if (node.label === 'Shipment') return { width: 98, height: 36 };
  if (DETAIL.has(node.label)) return { width: 122, height: 41 };
  if (node.label === 'EvidenceCase') return { width: 184, height: 38 };
  if (node.label === 'EvidenceDocument') return { width: 152, height: 30 };
  if (node.label === 'EvidenceReference') return { width: Math.max(96, Math.min(214, label(node).length * 6.1 + 20)), height: 28 };
  if (['WeightObservation', 'AggregateObservation', 'SlotObservation', 'Decision'].includes(node.label)) return { width: 146, height: 37 };
  return { width: Math.max(68, Math.min(144, label(node).length * 6.1 + 20)), height: 28 };
}

function compareValues(a, b) {
  if (a?.label !== 'Value' || b?.label !== 'Value') return null;
  const left = a.props, right = b.props;
  if (left.raw === right.raw) return { mark: '=', text: `${left.raw} → ${right.raw}` };
  if (left.norm != null && left.norm === right.norm) {
    const norm = String(left.norm);
    return { mark: norm.length <= 10 ? `≡ ${norm}` : '≡', text: `${left.raw} → ${right.raw}` };
  }
  return { mark: '≠', text: `${left.raw} → ${right.raw}` };
}

function place(positions, key, node, preferred) {
  const size = dimensions(node);
  let x = preferred.x, y = preferred.y;
  for (let attempt = 0; attempt < 150; attempt++) {
    const radius = 22 * Math.sqrt(attempt);
    const angle = attempt * GOLDEN_ANGLE;
    x = preferred.x + Math.cos(angle) * radius;
    y = preferred.y + Math.sin(angle) * radius;
    let collision = false;
    for (const other of positions.values()) {
      if (Math.abs(x - other.x) < (size.width + other.width) / 2 + 7 &&
          Math.abs(y - other.y) < (size.height + other.height) / 2 + 8) {
        collision = true;
        break;
      }
    }
    if (!collision) break;
  }
  positions.set(key, { x, y, ...size });
}

// Shipment ownership supplies the starting positions. Shared entities sit between the documents
// that refer to them, so links can cross the canvas without separate shipment frames.
function overviewPositions(nodes, incident, parent) {
  const positions = new Map();
  const hubs = [...nodes.values()].filter(node => node.label === 'Shipment');
  hubs.forEach((node, i) => {
    const angle = Math.PI + i * 2 * Math.PI / Math.max(hubs.length, 1);
    place(positions, node.key, node, { x: 490 * Math.cos(angle), y: 218 * Math.sin(angle) });
  });
  for (const hub of hubs) {
    const center = positions.get(hub.key);
    const docs = [...nodes.values()].filter(node => node.label === 'Document' && parent(node.key) === hub.key);
    docs.forEach((node, i) => {
      const angle = Math.PI / 5 + i * 2 * Math.PI / docs.length;
      place(positions, node.key, node, { x: center.x + 145 * Math.cos(angle), y: center.y + 116 * Math.sin(angle) });
    });
  }
  const shared = [...nodes.values()].filter(node => !positions.has(node.key) && !DETAIL.has(node.label));
  shared.sort((a, b) => (incident.get(b.key)?.size ?? 0) - (incident.get(a.key)?.size ?? 0));
  for (const node of shared) {
    const anchors = [...new Set([...(incident.get(node.key) ?? [])].map(key => positions.has(key) ? key : parent(key)))];
    const known = anchors.map(key => positions.get(key)).filter(Boolean);
    const point = known.length ? {
      x: known.reduce((sum, item) => sum + item.x, 0) / known.length,
      y: known.reduce((sum, item) => sum + item.y, 0) / known.length,
    } : { x: 0, y: 0 };
    place(positions, node.key, node, point);
  }
  return positions;
}

export function createGraphCanvas({ root, info, zoomIn, zoomOut, fitButton, onNavigate, onClear,
  onDragStart, layout, draggable = false }) {
  const world = svg('g');
  const links = svg('g', { class: 'network-links' });
  const blocks = svg('g', { class: 'network-blocks' });
  const effects = svg('g', { class: 'network-effects', 'aria-hidden': 'true' });
  world.append(links, blocks, effects);
  root.append(world);
  let data = null;
  let relationNeighbors = new Map();
  let state = {};
  let base = new Map();
  let positions = new Map();
  let shown = new Map();
  let drawnEdges = [];
  let focused = null;
  let hovered = null;
  let cluster = new Set();
  let signature = '';
  let camera = { x: 0, y: 0, k: 1 };
  let animation = 0;
  let drag = null;
  let dragged = false;
  let fitted = false;
  const adjusted = new Map();
  const traceAdjustments = new Map();
  let motion = null;
  let motionFrame = 0;

  root.classList.toggle('can-move-nodes', draggable);

  const offsets = () => state.trace ? traceAdjustments : adjusted;

  function parent(key) {
    const parts = key.split('/');
    const doc = parts.slice(0, 2).join('/');
    if (parts.length > 2 && data.nodes.get(doc)?.label === 'Document') return doc;
    if (parts.length > 1 && data.nodes.get(parts[0])?.label === 'Shipment') return parts[0];
    return null;
  }

  function adjacent(key) {
    const neighbors = new Set([key]);
    if (!key) return neighbors;
    const parentKey = parent(key);
    if (parentKey) neighbors.add(parentKey);
    const incident = state.relation ? relationNeighbors.get(state.relation) : data.incident;
    for (const other of incident?.get(key) ?? []) {
      neighbors.add(other);
      const doc = parent(other);
      if (doc) neighbors.add(doc);
      const source = data.nodes.get(other)?.props.document_key;
      if (!state.relation && source && data.nodes.has(source)) neighbors.add(source);
    }
    if (!state.relation) for (const pair of state.comparisons ?? []) {
      if (pair.a === key) neighbors.add(pair.b);
      if (pair.b === key) neighbors.add(pair.a);
    }
    if (!state.relation && data.nodes.get(key)?.label === 'Document') {
      for (const child of data.incident.get(key) ?? []) {
        if (!DETAIL.has(data.nodes.get(child)?.label)) continue;
        for (const other of data.incident.get(child) ?? []) {
          const doc = parent(other);
          if (doc && doc !== key) neighbors.add(doc);
        }
      }
    }
    return neighbors;
  }

  function load(next) {
    stopNodeMotion({ finish: true });
    for (const key of adjusted.keys()) if (!next.nodes.has(key)) adjusted.delete(key);
    traceAdjustments.clear();
    data = next;
    relationNeighbors = new Map();
    for (const { type, from, to } of data.edges) {
      if (!relationNeighbors.has(type)) relationNeighbors.set(type, new Map());
      const neighbors = relationNeighbors.get(type);
      if (!neighbors.has(from.key)) neighbors.set(from.key, new Set());
      if (!neighbors.has(to.key)) neighbors.set(to.key, new Set());
      neighbors.get(from.key).add(to.key);
      neighbors.get(to.key).add(from.key);
    }
    focused = hovered = null;
    cluster = new Set();
    signature = '';
    fitted = false;
    base = layout ? layout(data, dimensions) : overviewPositions(data.nodes, data.incident, parent);
    effects.replaceChildren();
    info.hidden = true;
  }

  function eligible(node) {
    return !state.filter || data.owners.get(node.key)?.has(state.filter);
  }

  function detailsOfView() {
    return new Set([...(state.keys ?? []), ...(state.view?.rows ?? []), ...(state.view?.reveal ?? []), ...cluster]);
  }

  function draw(next = state) {
    if (!data) return;
    state = next;
    const emphasized = detailsOfView();
    const visible = new Set();
    const selected = data.edges.filter(edge => (!state.relation || edge.type === state.relation)
      && eligible(edge.from) && eligible(edge.to));
    if (!state.relation) {
      for (const node of data.nodes.values()) if (base.has(node.key) && eligible(node)) visible.add(node.key);
    } else {
      for (const edge of selected) {
        const a = base.has(edge.from.key) ? edge.from.key : parent(edge.from.key);
        const b = base.has(edge.to.key) ? edge.to.key : parent(edge.to.key);
        visible.add(a && a !== b ? a : edge.from.key);
        visible.add(b && a !== b ? b : edge.to.key);
      }
    }
    for (const key of emphasized) {
      const node = data.nodes.get(key);
      if (!node || !eligible(node)) continue;
      visible.add(key);
      const ancestor = parent(key);
      if (ancestor) visible.add(ancestor);
    }
    if (state.trace) for (const key of visible) {
      if (!state.trace.has(key)) visible.delete(key);
    }
    const nextSignature = JSON.stringify([state.filter, state.relation, [...visible], state.view?.edges, state.comparisons,
      focused, state.trace ? [...state.trace] : null]);
    if (nextSignature !== signature) {
      signature = nextSignature;
      rebuild(visible, selected);
    }
    paint();
    if (!focused) {
      info.hidden = shown.size > 0 || !(state.filter || state.relation);
      if (!info.hidden) info.textContent = 'No nodes match these filters.';
    }
    if (!fitted) fit();
  }

  function rebuild(visible, selected) {
    stopNodeMotion({ finish: true });
    const saved = offsets();
    positions = new Map([...base].filter(([key]) => visible.has(key))
      .map(([key, point]) => [key, { ...point, ...state.trace?.get(key), ...saved.get(key) }]));
    for (const key of visible) {
      const node = data.nodes.get(key);
      if (positions.has(key) || !node) continue;
      const anchor = base.get(parent(key));
      place(positions, key, node, saved.get(key) ?? anchor ?? { x: 0, y: 0 });
    }
    shown = new Map();
    const nodes = document.createDocumentFragment();
    for (const [key, point] of positions) {
      const node = data.nodes.get(key);
      const secondary = subtitle(node);
      const printed = node.label === 'SealObservation' ? node.props.label : '';
      const extra = node.props.additional ? 'additional seal' : '';
      const description = [label(node), secondary, printed, extra, draggable ? '' : key].filter(Boolean).join(' · ');
      const item = svg('g', {
        class: 'graph-node', 'data-key': key, 'data-label': node.label,
        'data-role': node.props.role ?? '', 'data-basis': node.props.basis ?? '', 'data-status': node.props.status ?? '',
        'data-additional': node.props.additional ? 'true' : '', role: 'button', tabindex: 0,
        'aria-label': description, transform: `translate(${point.x} ${point.y})`,
      });
      const title = svg('title');
      title.textContent = description;
      const text = svg('text', { y: secondary ? -4 : 4 });
      text.textContent = truncate(label(node), Math.floor((point.width - 10) / 6.2));
      item.append(title, svg('rect', { x: -point.width / 2, y: -point.height / 2, width: point.width, height: point.height, rx: 5 }), text);
      if (secondary) {
        const value = svg('text', { y: 12, class: 'graph-node-value' });
        value.textContent = truncate(secondary, Math.floor((point.width - 10) / 5.7));
        item.append(value);
      }
      item.append(svg('text', { x: -point.width / 2 + 11, y: -point.height / 2 + 12,
        class: 'graph-node-hop', visibility: 'hidden' }));
      item.addEventListener('pointerenter', () => { if (!motion) { hovered = key; paint(); } });
      item.addEventListener('pointerleave', () => { if (hovered === key) { hovered = null; paint(); } });
      if (!draggable) item.addEventListener('click', () => { if (!dragged) onNavigate(key); });
      item.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onNavigate(key); }
      });
      nodes.append(item);
      shown.set(key, item);
    }
    blocks.replaceChildren(nodes);
    const representative = key => positions.has(key) ? key : parent(key);
    const displayed = new Map();
    for (const edge of selected) {
      const a = representative(edge.from.key), b = representative(edge.to.key);
      if (!a || !b || a === b || !positions.has(a) || !positions.has(b)) continue;
      const pair = `${edge.type}|${a}|${b}`;
      if (!displayed.has(pair)) displayed.set(pair, { a, b, type: edge.type, id: edge.id });
    }
    for (const edge of state.view?.edges ?? []) {
      const type = edge.sup ? 'SUPERSEDES' : edge.cmp ? '' : 'DERIVED_FROM';
      if (state.relation && state.relation !== type) continue;
      if (!positions.has(edge.a) || !positions.has(edge.b)) continue;
      displayed.delete(`${type}|${edge.b}|${edge.a}`);
      displayed.set(`${type}|${edge.a}|${edge.b}`, { ...edge, type });
    }
    for (const edge of state.comparisons ?? []) {
      if (state.relation || !positions.has(edge.a) || !positions.has(edge.b)) continue;
      displayed.set(`comparison|${edge.a}|${edge.b}`, { ...edge, type: 'EVIDENCE_COMPARISON' });
    }
    drawnEdges = [...displayed.values()].map(edge => {
      const a = positions.get(edge.a), b = positions.get(edge.b);
      const line = svg('line', { x1: a.x, y1: a.y, x2: b.x, y2: b.y, class: 'graph-edge',
        'data-relation': edge.type, 'data-tone': edge.tone ?? '' });
      const comparison = edge.caption || (edge.type === 'DERIVED_FROM' && compareValues(data.nodes.get(edge.a), data.nodes.get(edge.b)));
      let badge = null;
      if (comparison) {
        const title = svg('title');
        title.textContent = comparison.text;
        line.append(title);
        badge = svg('text', { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 4, class: 'graph-link-label',
          'data-tone': edge.tone ?? '', visibility: 'hidden' });
        badge.textContent = comparison.mark;
      }
      return { ...edge, line, badge };
    });
    links.replaceChildren(...drawnEdges.map(edge => edge.line), ...drawnEdges.flatMap(edge => edge.badge ? [edge.badge] : []));
  }

  function paint() {
    const cited = new Set(state.keys ?? []);
    const contextual = new Set([...(state.view?.rows ?? []), ...cluster]);
    const pointer = hovered ? adjacent(hovered) : new Set();
    const selected = new Set([...cited, ...contextual]);
    const lit = motion ? new Set(motion.points.keys())
      : draggable && selected.size ? selected : new Set([...selected, ...pointer]);
    for (const key of lit) {
      const ancestor = parent(key);
      if (ancestor) lit.add(ancestor);
    }
    for (const [key, item] of shown) {
      item.classList.toggle('is-muted', lit.size > 0 && !lit.has(key));
      item.classList.toggle('is-cited', cited.has(key));
      item.classList.toggle('is-focused', focused === key || state.lift === key);
      if (draggable) item.setAttribute('aria-pressed', String(focused === key));
      item.classList.toggle('is-neighbor', cluster.has(key) || pointer.has(key));
      item.classList.toggle('is-grabbed', motion?.key === key && !motion.released);
      item.dataset.tone = state.view?.warn.has(key) ? 'preview' : state.view?.bad.has(key) ? 'bad'
        : state.view?.ok.has(key) ? 'ok' : '';
      item.classList.toggle('is-stale', state.view?.swap.has(key) ?? false);
      const hop = state.view?.hops.get(key);
      const badge = item.querySelector('.graph-node-hop');
      badge.textContent = hop ?? '';
      badge.setAttribute('visibility', hop ? 'visible' : 'hidden');
    }
    for (const { a, b, line, badge } of drawnEdges) {
      const both = lit.has(a) && lit.has(b);
      line.classList.toggle('is-muted', lit.size > 0 && !both);
      line.classList.toggle('is-lit', both);
      badge?.setAttribute('visibility', state.trace || (both && lit.size < 25) ? 'visible' : 'hidden');
    }
  }

  function truncate(text, length) {
    return text.length > length ? `${text.slice(0, length - 1)}…` : text;
  }

  function transform(next) {
    camera = next;
    world.setAttribute('transform', `translate(${camera.x} ${camera.y}) scale(${camera.k})`);
    root.classList.toggle('network-distant', camera.k < .62);
    root.dataset.zoom = camera.k.toFixed(2);
  }

  function move(next, animated) {
    cancelAnimationFrame(animation);
    if (!animated || !motionOK()) { transform(next); return; }
    const start = performance.now(), before = camera;
    const tick = now => {
      const progress = Math.min((now - start) / 320, 1);
      const eased = 1 - (1 - progress) ** 3;
      transform({ x: before.x + (next.x - before.x) * eased, y: before.y + (next.y - before.y) * eased,
        k: before.k + (next.k - before.k) * eased });
      if (progress < 1) animation = requestAnimationFrame(tick);
    };
    animation = requestAnimationFrame(tick);
  }

  function fit(keys = [], animated = false) {
    const requested = keys.map(key => positions.get(key)).filter(Boolean);
    const items = requested.length ? requested : [...positions.values()];
    const { width, height } = root.getBoundingClientRect();
    if (!items.length || !width || !height) return;
    const left = Math.min(...items.map(item => item.x - item.width / 2));
    const right = Math.max(...items.map(item => item.x + item.width / 2));
    const top = Math.min(...items.map(item => item.y - item.height / 2));
    const bottom = Math.max(...items.map(item => item.y + item.height / 2));
    const k = Math.max(MIN_SCALE, Math.min(requested.length ? 2.5 : 1.3,
      (width - 62) / (right - left), (height - 62) / (bottom - top)));
    fitted = true;
    move({ x: width / 2 - (left + right) / 2 * k, y: height / 2 - (top + bottom) / 2 * k, k }, animated);
  }

  function visit(key, { zoom = true } = {}) {
    const node = data.nodes.get(key);
    if (!node) return;
    focused = key;
    hovered = null;
    cluster = adjacent(key);
    draw();
    const center = positions.get(key);
    if (!center) return;
    const neighbors = [...cluster].filter(key => positions.has(key))
      .sort((a, b) => squareDistance(positions.get(a), center) - squareDistance(positions.get(b), center));
    if (zoom) fit(neighbors.filter(key => squareDistance(positions.get(key), center) < 275 ** 2).slice(0, 18), true);
    const kind = node.label === 'Document' ? documentName(node.props.type) : label(node);
    info.textContent = [kind, subtitle(node), `${cluster.size - 1} related nodes`].filter(Boolean).join(' · ');
    info.hidden = false;
  }

  function clearFocus({ preserveCamera = false } = {}) {
    const hadFocus = Boolean(focused);
    focused = hovered = null;
    cluster = new Set();
    info.hidden = true;
    if (hadFocus && !preserveCamera) fitted = false;
  }

  function zoom(factor, x, y) {
    const k = Math.min(MAX_SCALE, Math.max(MIN_SCALE, camera.k * factor));
    const scale = k / camera.k;
    move({ k, x: x - (x - camera.x) * scale, y: y - (y - camera.y) * scale }, false);
  }

  function zoomCenter(factor) {
    const { width, height } = root.getBoundingClientRect();
    zoom(factor, width / 2, height / 2);
  }

  function stopNodeMotion({ finish = false } = {}) {
    cancelAnimationFrame(motionFrame);
    motionFrame = 0;
    if (finish && motion?.released) {
      if (motion.dirty) placeGraphTargets(motion);
      for (const [id, target] of motion.targets) setCardPosition(id, target.x, target.y, motion.saved);
      moveAttachedEdges(motion.points);
    }
    if (motion) shown.get(motion.key)?.classList.remove('is-grabbed');
    motion = null;
    root.classList.remove('is-settling');
  }

  function startNodeMotion(key) {
    stopNodeMotion({ finish: true });
    clearFocus({ preserveCamera: true });
    onDragStart?.();
    state = { ...state, keys: [] };
    motion = { ...startGraphMotion(key, positions, drawnEdges), saved: offsets(),
      last: performance.now(), animated: motionOK() };
    blocks.append(shown.get(key));
    paint();
  }

  function updateNodeMotion(now) {
    motionFrame = 0;
    if (!motion) return;
    if (motion.dirty) {
      placeGraphTargets(motion);
      motion.dirty = false;
    }
    const { points, key, targets, released, animated, saved } = motion;
    const dt = Math.min(Math.max(now - motion.last, 1), 48);
    motion.last = now;
    let settled = true;
    for (const [id, start] of points) {
      const point = positions.get(id);
      const { x: targetX, y: targetY } = targets.get(id);
      const moving = Math.hypot(targetX - point.x, targetY - point.y) > .18;
      const fraction = (id === key && !released) || !moving || !animated ? 1 : 1 - Math.exp(-dt / start.damping);
      setCardPosition(id, point.x + (targetX - point.x) * fraction, point.y + (targetY - point.y) * fraction, saved);
      if (fraction < 1) settled = false;
    }
    moveAttachedEdges(points);
    if (released && settled) { stopNodeMotion(); paint(); }
    else if (!settled) queueNodeMotion();
  }

  function setCardPosition(key, x, y, saved) {
    Object.assign(positions.get(key), { x, y });
    saved.set(key, { x, y });
    shown.get(key).setAttribute('transform', `translate(${x} ${y})`);
  }

  function moveAttachedEdges(points) {
    for (const edge of drawnEdges) {
      if (!points.has(edge.a) && !points.has(edge.b)) continue;
      const a = positions.get(edge.a), b = positions.get(edge.b);
      for (const [attr, value] of Object.entries({ x1: a.x, y1: a.y, x2: b.x, y2: b.y })) edge.line.setAttribute(attr, value);
      edge.badge?.setAttribute('x', (a.x + b.x) / 2);
      edge.badge?.setAttribute('y', (a.y + b.y) / 2 - 4);
    }
  }

  function queueNodeMotion() {
    if (!motionFrame) motionFrame = requestAnimationFrame(updateNodeMotion);
  }

  function pointerPosition(event, element) {
    return new DOMPoint(event.clientX, event.clientY).matrixTransform(element.getScreenCTM().inverse());
  }

  root.addEventListener('wheel', event => {
    event.preventDefault();
    if (drag?.key && dragged) return;
    const bounds = root.getBoundingClientRect();
    zoom(Math.exp(-event.deltaY * .0014), event.clientX - bounds.left, event.clientY - bounds.top);
  }, { passive: false });
  root.addEventListener('pointerdown', event => {
    if (event.button !== 0 || drag) return;
    cancelAnimationFrame(animation);
    if (!motion?.released) stopNodeMotion();
    dragged = false;
    const key = draggable ? event.target.closest?.('.graph-node')?.dataset.key : null;
    drag = { id: event.pointerId, key, x: event.clientX, y: event.clientY, before: camera,
      origin: key ? pointerPosition(event, world) : null };
    if (draggable) root.setPointerCapture(event.pointerId);
  });
  root.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!dragged && Math.hypot(dx, dy) < 5) return;
    if (!dragged) {
      if (!draggable) root.setPointerCapture(event.pointerId);
      if (drag.key) startNodeMotion(drag.key);
    }
    dragged = true;
    root.classList.add('is-dragging');
    if (drag.key && motion && !motion.released) {
      const pointer = pointerPosition(event, world);
      motion.x = pointer.x - drag.origin.x;
      motion.y = pointer.y - drag.origin.y;
      motion.dirty = true;
      queueNodeMotion();
    } else if (!drag.key) transform({ ...drag.before, x: drag.before.x + dx, y: drag.before.y + dy });
  });
  const release = event => {
    if (event.pointerId !== drag?.id) return;
    const key = drag.key;
    drag = null;
    root.classList.remove('is-dragging');
    if (draggable && !dragged && event.type === 'pointerup') {
      if (key) onNavigate(key);
      else onClear?.();
    }
    if (!motion || !key || !dragged) return;
    motion.released = true;
    motion.dirty = true;
    root.classList.add('is-settling');
    paint();
    queueNodeMotion();
  };
  root.addEventListener('pointerup', release);
  root.addEventListener('pointercancel', release);
  root.addEventListener('lostpointercapture', release);
  root.addEventListener('pointerleave', event => {
    hovered = null;
    if (!draggable && !dragged) release(event);
    paint();
  });
  zoomIn.addEventListener('click', () => zoomCenter(1.27));
  zoomOut.addEventListener('click', () => zoomCenter(1 / 1.27));
  fitButton.addEventListener('click', () => { clearFocus(); fitted = true; draw(); fit([], true); });
  new ResizeObserver(() => {
    if (!fitted) fit();
  }).observe(root);

  function pulse(keys) {
    if (!motionOK()) return;
    for (const key of keys) shown.get(key)?.querySelector('rect')?.animate(
      [{ strokeWidth: '6px' }, { strokeWidth: '1.5px' }], { duration: 500 });
  }

  function comet(id, tone, ms) {
    const edge = drawnEdges.find(edge => edge.id === id);
    if (!edge || !motionOK()) return;
    const a = positions.get(edge.a), b = positions.get(edge.b);
    const dot = svg('circle', { r: 4, class: 'graph-comet', 'data-tone': tone });
    const motion = svg('animateMotion', { path: `M${a.x} ${a.y} L${b.x} ${b.y}`, dur: `${ms}ms` });
    dot.append(motion);
    effects.append(dot);
    motion.beginElement?.();
    setTimeout(() => dot.remove(), ms);
  }

  function callout(key, text, tone) {
    const point = positions.get(key);
    if (!point || !motionOK()) return;
    const note = svg('text', { x: point.x, y: point.y - point.height / 2 - 8, class: 'graph-callout', 'data-tone': tone });
    note.textContent = text;
    effects.append(note);
    setTimeout(() => note.remove(), 2400);
  }

  return { load, draw, visit, clearFocus, fitKeys: keys => fit(keys, true),
    resetCamera: () => { fitted = false; },
    resetLayout: () => { stopNodeMotion(); offsets().clear(); signature = ''; clearFocus(); fitted = false; draw(); },
    resetTrace: () => traceAdjustments.clear(),
    pulse, comet, callout };
}
