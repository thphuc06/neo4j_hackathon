import { documentName, fieldName } from './lineage.js';

const SVG = 'http://www.w3.org/2000/svg';
const DETAIL = new Set(['Value', 'Line']);
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const MIN_SCALE = .14;
const MAX_SCALE = 5;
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
  return props.name || props.number || node.key;
}

function subtitle(node) {
  if (node.label === 'Value') return String(node.props.raw);
  if (node.label === 'Line') return node.props.description ?? '';
  return '';
}

function dimensions(node) {
  if (node.label === 'Shipment') return { width: 98, height: 36 };
  if (DETAIL.has(node.label)) return { width: 122, height: 41 };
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

export function createGraphCanvas({ root, info, zoomIn, zoomOut, fitButton, onNavigate }) {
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
    base = overviewPositions(data.nodes, data.incident, parent);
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
    const nextSignature = JSON.stringify([state.filter, state.relation, [...visible], state.view?.edges, focused]);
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
    positions = new Map([...base].filter(([key]) => visible.has(key)));
    for (const key of visible) {
      const node = data.nodes.get(key);
      if (positions.has(key) || !node) continue;
      const anchor = base.get(parent(key));
      place(positions, key, node, anchor ?? { x: 0, y: 0 });
    }
    shown = new Map();
    const nodes = document.createDocumentFragment();
    for (const [key, point] of positions) {
      const node = data.nodes.get(key);
      const item = svg('g', {
        class: 'graph-node', 'data-key': key, 'data-label': node.label,
        'data-role': node.props.role ?? '', role: 'button', tabindex: 0,
        'aria-label': `${label(node)}, ${key}`, transform: `translate(${point.x} ${point.y})`,
      });
      const title = svg('title');
      const secondary = subtitle(node);
      title.textContent = [label(node), secondary, key].filter(Boolean).join(' · ');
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
      item.addEventListener('pointerenter', () => { hovered = key; paint(); });
      item.addEventListener('pointerleave', () => { if (hovered === key) { hovered = null; paint(); } });
      item.addEventListener('click', () => { if (!dragged) onNavigate(key); });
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
    drawnEdges = [...displayed.values()].map(edge => {
      const a = positions.get(edge.a), b = positions.get(edge.b);
      const line = svg('line', { x1: a.x, y1: a.y, x2: b.x, y2: b.y, class: 'graph-edge',
        'data-relation': edge.type, 'data-tone': edge.tone ?? '' });
      const comparison = edge.type === 'DERIVED_FROM' && compareValues(data.nodes.get(edge.a), data.nodes.get(edge.b));
      let badge = null;
      if (comparison) {
        const title = svg('title');
        title.textContent = comparison.text;
        line.append(title);
        badge = svg('text', { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 4, class: 'graph-link-label', visibility: 'hidden' });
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
    const lit = new Set([...cited, ...contextual, ...pointer]);
    for (const key of lit) {
      const ancestor = parent(key);
      if (ancestor) lit.add(ancestor);
    }
    for (const [key, item] of shown) {
      item.classList.toggle('is-muted', lit.size > 0 && !lit.has(key));
      item.classList.toggle('is-cited', cited.has(key));
      item.classList.toggle('is-focused', focused === key || state.lift === key);
      item.classList.toggle('is-neighbor', cluster.has(key) || pointer.has(key));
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
      badge?.setAttribute('visibility', both && lit.size < 25 ? 'visible' : 'hidden');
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

  function visit(key) {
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
    fit(neighbors.filter(key => squareDistance(positions.get(key), center) < 275 ** 2).slice(0, 18), true);
    const kind = node.label === 'Document' ? documentName(node.props.type) : label(node);
    info.textContent = [kind, subtitle(node), `${cluster.size - 1} related nodes`].filter(Boolean).join(' · ');
    info.hidden = false;
  }

  function clearFocus() {
    if (!focused) return;
    focused = hovered = null;
    cluster = new Set();
    info.hidden = true;
    fitted = false;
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

  root.addEventListener('wheel', event => {
    event.preventDefault();
    const bounds = root.getBoundingClientRect();
    zoom(Math.exp(-event.deltaY * .0014), event.clientX - bounds.left, event.clientY - bounds.top);
  }, { passive: false });
  root.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    cancelAnimationFrame(animation);
    dragged = false;
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, before: camera };
  });
  root.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!dragged && Math.hypot(dx, dy) < 5) return;
    if (!dragged) root.setPointerCapture(event.pointerId);
    dragged = true;
    root.classList.add('is-dragging');
    transform({ ...drag.before, x: drag.before.x + dx, y: drag.before.y + dy });
  });
  const release = () => { drag = null; root.classList.remove('is-dragging'); };
  root.addEventListener('pointerup', release);
  root.addEventListener('pointercancel', release);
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
    resetCamera: () => { fitted = false; }, pulse, comet, callout };
}
