"""Cypher and projection for the shipment graph (SPEC 7.8)."""

from __future__ import annotations

from shipset.checks import run_checks
from shipset.store import GraphStore

SHIPMENT_GRAPH = """
MATCH (s:Shipment {key: $ref})
OPTIONAL MATCH (s)-[h:HAS_DOC]->(d:Document)
OPTIONAL MATCH (d)-[written:STATES]->(v:Value) WHERE $history OR v.current = $current
OPTIONAL MATCH (v)-[copied:DERIVED_FROM]->(upstream:Value)
WHERE $history OR upstream.current = $current
OPTIONAL MATCH (v)-[superseded:SUPERSEDES]->(past:Value) WHERE $history
RETURN s, h, d, written, v, copied, upstream, superseded, past
"""

FINDING_PATHS = """
MATCH (s:Shipment {key: $ref})-[:HAS_DOC]->(d:Document)
MATCH (d)-[rel:STATES|HAS_LINE]->(node)
WHERE node.key IN $keys
RETURN d AS a, rel AS r, node AS b
UNION ALL
MATCH (a)-[r]->(b)
WHERE elementId(r) IN $edges
RETURN a, r, b
"""


SOURCE_LINES = """
MATCH (s:Shipment {key: $ref})-[:HAS_DOC]->(d:Document {role: $role})
MATCH (d)-[rel:HAS_LINE]->(line:Line {current: true})
RETURN d, rel, line
"""


def _merge(*graphs: dict) -> dict:
    """Union of graph JSON dicts, de-duplicated by element id."""
    return {
        kind: list({item["id"]: item for g in graphs for item in g[kind]}.values())
        for kind in ("nodes", "edges")
    }


def shipment_view(
    store: GraphStore, ref: str, *, history: bool = False, lines: bool = False
) -> dict:
    """Return values and lineage, including the evidence needed to highlight each finding.

    With ``lines`` the current line items of the source documents are added, for the page's
    "Edit fields" form (SPEC 7.9).
    """
    graph = store.graph(SHIPMENT_GRAPH, {"ref": ref, "history": history, "current": True})
    if lines:
        graph = _merge(graph, store.graph(SOURCE_LINES, {"ref": ref, "role": "source"}))
    findings = run_checks(store, ref)
    if not findings:
        return graph

    keys = {key for finding in findings for key in finding.path_node_keys}
    edges = {edge for finding in findings for edge in finding.path_edge_ids}
    params = {"ref": ref, "keys": sorted(keys), "edges": sorted(edges)}
    return _merge(graph, store.graph(FINDING_PATHS, params))
