import { clearPath } from './graph.js';

const HOP_DELAY_MS = 390;
const RIPPLE_DURATION_MS = 3000;

// C1 paths already run from the current source value through its previous revision
// to a stale copy, regardless of the direction of the arrows on the graph.
export async function animateRipple(cy, paths) {
  const nodesByKey = new Map(cy.nodes().map(node => [node.data('key'), node]));
  const hops = Math.max(...paths.map(path => path.path_edge_ids.length));
  const delay = Math.min(HOP_DELAY_MS, RIPPLE_DURATION_MS / hops);
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

  cy.batch(() => {
    clearPath(cy);
    cy.elements().addClass('dimmed');
  });

  for (let hop = 0; hop <= hops; hop++) {
    if (hop > 0 && !reducedMotion) {
      await new Promise(resolve => setTimeout(resolve, delay));
    }

    const step = cy.collection();
    for (const path of paths) {
      const key = path.path_node_keys[hop];
      if (key === undefined) continue;
      step.merge(nodesByKey.get(key));
      if (hop > 0) step.merge(cy.getElementById(path.path_edge_ids[hop - 1]));
    }

    cy.batch(() => {
      step.removeClass('dimmed').addClass('active-path');
      step.nodes().parents().removeClass('dimmed').addClass('context');
    });
  }
}
