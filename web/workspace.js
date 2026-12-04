import { createGraphCanvas } from './graph-canvas.js';
import { createLineage } from './lineage.js';

const RELATIONS = {
  ABOUT: 'Finding subject', DERIVED_FROM: 'Copied from', EVIDENCE: 'Finding evidence',
  HAS_DOC: 'Shipment documents', HAS_LINE: 'Document lines', INTRODUCED: 'Introduced by a change',
  NAMES: 'Named parties', OF: 'Line products', PACKED_IN: 'Line containers',
  STATES: 'Document values', SUPERSEDES: 'Revisions',
};

export function createWorkspace({ root, info, zoomIn, zoomOut, fitButton, relationSelect, onNavigate }) {
  const canvas = createGraphCanvas({ root, info, zoomIn, zoomOut, fitButton, onNavigate });
  const shipments = new Map();
  let nodes = new Map();
  let owners = new Map();
  let state = {};

  function boardOf(key) {
    return shipments.get(key?.split('/')[0]) ?? null;
  }

  function load(graph, refs, findings) {
    shipments.clear();
    nodes = new Map(graph.nodes.filter(node => node.key).map(node => [node.key, node]));
    const byId = new Map(graph.nodes.map(node => [node.id, node]));
    const edges = graph.edges.flatMap(edge => {
      const from = byId.get(edge.source), to = byId.get(edge.target);
      return from?.key && to?.key ? [{ ...edge, from, to }] : [];
    });
    const known = new Set(refs.map(shipment => shipment.ref));
    const ownRef = node => {
      const ref = node.key.split('/')[0];
      return known.has(ref) ? ref : null;
    };
    owners = new Map();
    const incident = new Map();
    for (const node of nodes.values()) {
      const ref = ownRef(node);
      owners.set(node.key, new Set(ref ? [ref] : []));
      incident.set(node.key, new Set());
    }
    for (const { from, to } of edges) {
      incident.get(from.key).add(to.key);
      incident.get(to.key).add(from.key);
      if (ownRef(from)) owners.get(to.key).add(ownRef(from));
      if (ownRef(to)) owners.get(from.key).add(ownRef(to));
    }
    for (const { ref } of refs) {
      const localNodes = [...nodes.values()].filter(node => ownRef(node) === ref);
      const ids = new Set(localNodes.map(node => node.id));
      const local = { nodes: localNodes, edges: graph.edges.filter(edge => ids.has(edge.source) && ids.has(edge.target)) };
      const localFindings = findings.get(ref) ?? [];
      const lineage = createLineage(local, localFindings, {
        show: view => {
          canvas.draw({ ...state, view, keys: [] });
          if (!view.rows.size && view.reveal.size) canvas.fitKeys([...view.reveal]);
        },
        pulse: canvas.pulse, comet: canvas.comet, callout: canvas.callout,
      });
      shipments.set(ref, { ref, lineage, graph: local, findings: localFindings });
    }
    const selected = relationSelect.value;
    const types = [...new Set(edges.map(edge => edge.type))].sort();
    relationSelect.replaceChildren(new Option('All relationships', ''), ...types.map(type => new Option(RELATIONS[type] ?? type, type)));
    if (types.includes(selected)) relationSelect.value = selected;
    canvas.load({ nodes, edges, incident, owners });
  }

  function render(next) {
    if (next.filter !== state.filter || next.relation !== state.relation) canvas.resetCamera();
    state = next;
    canvas.draw(state);
  }

  function refsFor(keys) {
    const refs = new Set();
    for (const key of keys) for (const ref of owners.get(key) ?? []) refs.add(ref);
    return refs;
  }

  return { load, render, boardOf, refsFor, visit: canvas.visit, node: key => nodes.get(key),
    board: ref => shipments.get(ref), clearTarget: canvas.clearFocus };
}
