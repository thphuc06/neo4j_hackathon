// Hop-by-hop ripple along the stale C1 paths of a source change (SPEC 7.9).

const SETTLE_MS = 380;
const DRAW_MS = 340;
const HOP_DELAY_MS = 480;
const RIPPLE_DURATION_MS = 2600;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// C1 paths already run from the current source value through its previous revision to a stale
// copy, whatever the arrow directions on the graph. Path node n and edge n-1 form hop n.
// Resolves to the final view (all reached rows and links), or null when cancelled.
export async function animateRipple(lin, paths, cancelled) {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const wait = ms => (reduced ? Promise.resolve() : sleep(ms));
  const hops = Math.max(1, ...paths.map(path => path.path_edge_ids.length));
  const delay = Math.min(HOP_DELAY_MS, RIPPLE_DURATION_MS / hops);

  const reveal = new Set();
  paths.forEach(path => path.path_node_keys.forEach(key => reveal.add(key)));
  const reached = new Set();
  const edges = new Map();
  const frame = () => {
    const view = lin.emptyView();
    view.rows = new Set(reached);
    view.bad = new Set(reached);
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
    for (const path of paths) {
      const key = path.path_node_keys[hop];
      if (key !== undefined && lin.has(key)) keys.add(key);
      const edge = hop > 0 ? lin.edge(path.path_edge_ids[hop - 1]) : null;
      if (edge && !edges.has(edge.id)) {
        const view = lin.edgeView(edge, 'bad');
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
    lin.pulse(keys);
    if (hop < hops) await wait(Math.max(0, delay - (fresh.length ? DRAW_MS : 0)));
  }
  return frame();
}
