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


def shipment_view(store: GraphStore, ref: str, *, history: bool = False) -> dict:
    """Return values and lineage, including the evidence needed to highlight each finding."""
    graph = store.graph(SHIPMENT_GRAPH, {"ref": ref, "history": history, "current": True})
    findings = run_checks(store, ref)
    if not findings:
        return graph

    keys = {key for finding in findings for key in finding.path_node_keys}
    edges = {edge for finding in findings for edge in finding.path_edge_ids}
    params = {"ref": ref, "keys": sorted(keys), "edges": sorted(edges)}
    evidence = store.graph(FINDING_PATHS, params)
    return {
        kind: list({item["id"]: item for item in graph[kind] + evidence[kind]}.values())
        for kind in ("nodes", "edges")
    }
