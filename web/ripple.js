// Hop-by-hop ripple along the stale C1 paths of a source change (SPEC 7.9).
// The same animation draws the amber what-if preview (tone 'preview'), which runs on keys alone.

const SETTLE_MS = 380;
const DRAW_MS = 340;
const HOP_DELAY_MS = 480;
const RIPPLE_DURATION_MS = 2600;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// A path as [{key, edge}] steps. A saved change finds each hop's edge by id. A preview has no real
// edge ids (they belong to the rolled-back transaction) and its first node, the new source
// revision, is not on the page yet, so it keeps only the nodes that are and joins them by key.
function stepsOf(lin, path, byKey) {
  if (!byKey) {
    return path.path_node_keys.map((key, i) => ({
      key, edge: i > 0 ? lin.edge(path.path_edge_ids[i - 1]) : null,
    }));
  }
  const keys = path.path_node_keys.filter(key => lin.has(key));
  return keys.map((key, i) => ({ key, edge: i > 0 ? lin.linkBetween(keys[i - 1], key) : null }));
}

// C1 paths already run from the current source value through its previous revision to a stale
// copy, whatever the arrow directions on the graph. Path node n and edge n-1 form hop n.
// Resolves to the final view (all reached rows and links), or null when cancelled.
export async function animateRipple(lin, paths, cancelled, { tone = 'bad' } = {}) {
  const preview = tone === 'preview';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const wait = ms => (reduced ? Promise.resolve() : sleep(ms));
  const walks = paths.map(path => stepsOf(lin, path, preview));
  const hops = Math.max(1, ...walks.map(steps => steps.length - 1));
  const delay = Math.min(HOP_DELAY_MS, RIPPLE_DURATION_MS / hops);

  const reveal = new Set();
  walks.forEach(steps => steps.forEach(step => reveal.add(step.key)));
  const reached = new Set();
  const edges = new Map();
  const frame = () => {
    const view = lin.emptyView();
    view.rows = new Set(reached);
    view[preview ? 'warn' : 'bad'] = new Set(reached);
    view.edges = [...edges.values()];
    view.reveal = reveal;
    return view;
  };

  lin.show(frame());
  await wait(SETTLE_MS);
  for (let hop = 0; hop <= hops; hop++) {
    if (cancelled()) return null;
    const keys = new Set();
    const fresh = [];
    for (const steps of walks) {
      const step = steps[hop];
      if (!step) continue;
      if (lin.has(step.key)) keys.add(step.key);
      const edge = hop > 0 ? step.edge : null;
      if (edge && !edges.has(edge.id)) {
        const view = lin.edgeView(edge, tone);
        edges.set(edge.id, view);
        fresh.push(view);
      }
    }
    if (hop > 0 && fresh.length) {
      lin.show(frame(), { layout: false });
      await wait(DRAW_MS);
      if (cancelled()) return null;
    }
    keys.forEach(key => reached.add(key));
    lin.show(frame(), { layout: false });
    lin.pulse(keys, tone);
    if (hop < hops) await wait(Math.max(0, delay - (fresh.length ? DRAW_MS : 0)));
  }
  return frame();
}
