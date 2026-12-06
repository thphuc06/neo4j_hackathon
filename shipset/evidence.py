"""Document claims kept in a local Relate graph, with provenance for each observed seal."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from shipset import weight_evidence
from shipset.normalize import normalize
from shipset.store import GraphStore, Transaction

PUBLIC_CASE = Path(__file__).resolve().parent.parent / "data" / "jnch-3383103.json"
UPLOAD_TYPES = ("bill_of_lading", "terminal_incident_report", "terminal_operations_email")

_CASES = """
MATCH (c:EvidenceCase)
RETURN c.key AS key, c.bill_of_lading AS bill_of_lading, c.title AS title, c.kind AS kind,
       coalesce(c.topic, 'seals') AS topic, c.investigation_url AS investigation_url,
       c.vessel AS vessel, c.bay AS bay
ORDER BY kind, title
"""

_CASE_GRAPH = """
MATCH (c:EvidenceCase {key: $key})
OPTIONAL MATCH (c)-[ship:ON_VESSEL]->(v:EvidenceVessel)
OPTIONAL MATCH (c)-[bay:HAS_BAY]->(b0:EvidenceBay)
OPTIONAL MATCH (c)-[has:HAS_EVIDENCE]->(d:EvidenceDocument)
OPTIONAL MATCH (d)-[states:STATES_SEAL]->(s:SealObservation)
OPTIONAL MATCH (s)-[about:FOR_CONTAINER]->(b:EvidenceContainer)
OPTIONAL MATCH (d)-[weighs:STATES_WEIGHT]->(w:WeightObservation)
OPTIONAL MATCH (w)-[target:FOR_CONTAINER]->(b1:EvidenceContainer)
OPTIONAL MATCH (w)-[planned:PLANNED_IN]->(b2:EvidenceBay)
OPTIONAL MATCH (d)-[reported:STATES_AGGREGATE]->(a:AggregateObservation)
RETURN c, ship, v, bay, b0, has, d, states, s, about, b, weighs, w, target, b1,
       planned, b2, reported, a
"""

_SAVE_DOCUMENT = """
MERGE (c:EvidenceCase {key: $case_key})
ON CREATE SET c.bill_of_lading = $bill_of_lading, c.kind = $kind, c.title = $title
MERGE (d:EvidenceDocument {key: $document_key})
ON CREATE SET d.document_type = $document_type, d.name = $name, d.page = $page,
              d.source_url = $source_url, d.source_sha256 = $source_sha256
MERGE (c)-[:HAS_EVIDENCE]->(d)
"""

_SAVE_CLAIMS = """
MATCH (d:EvidenceDocument {key: $document_key})
UNWIND $claims AS item
MERGE (b:EvidenceContainer {key: item.container_key})
ON CREATE SET b.number = item.container_no
MERGE (s:SealObservation {key: item.key})
ON CREATE SET s.container_no = item.container_no, s.seal_no = item.seal_no,
              s.page = item.page, s.evidence = item.evidence, s.role = item.role,
              s.document_key = $document_key
MERGE (d)-[:STATES_SEAL]->(s)
MERGE (s)-[:FOR_CONTAINER]->(b)
"""

_DOCUMENT_CASE = """
MATCH (c:EvidenceCase)-[:HAS_EVIDENCE]->(:EvidenceDocument {key: $key})
RETURN c.key AS key
"""

_DECLARED_CONTAINERS = """
MATCH (:EvidenceCase {key: $key})-[:HAS_EVIDENCE]->(:EvidenceDocument)
      -[:STATES_SEAL]->(s:SealObservation {role: 'declared'})
RETURN DISTINCT s.container_no AS number
"""


def _write_document(
    tx: Transaction, case: dict, source: dict, observations: Iterable[dict]
) -> None:
    document_key = source["document_key"]
    role = "declared" if source["document_type"] == "bill_of_lading" else "observed"
    claims = []
    for index, observation in enumerate(observations, start=1):
        claims.append({
            **observation,
            "key": f"{document_key}/{index}",
            "container_key": f"{case['case_key']}/{observation['container_no']}",
            "role": role,
        })
    tx.execute(_SAVE_DOCUMENT, {**case, **source})
    if claims:
        tx.execute(_SAVE_CLAIMS, {"document_key": document_key, "claims": claims})


def _load_seal_case(store: GraphStore) -> None:
    if not PUBLIC_CASE.is_file():
        return
    data = json.loads(PUBLIC_CASE.read_text(encoding="utf-8"))
    bill_of_lading = data["shipment"]["bill_of_lading"]
    case = {
        "case_key": f"public:{bill_of_lading}",
        "bill_of_lading": bill_of_lading,
        "title": f"Nhava Sheva customs case · {data['shipment']['bill_of_entry']}",
        "kind": "public",
    }
    pdf_url = data["source"]["pdf_url"]

    def write(tx: Transaction) -> None:
        for record in data["records"]:
            page = record["printed_page"]
            source = {
                "document_key": f"{case['case_key']}/{record['id']}",
                "document_type": record["type"],
                "name": record["id"].replace("-", " ").capitalize(),
                "page": page,
                "source_url": f"{pdf_url}#page={record['pdf_page']}",
                "source_sha256": None,
            }
            seals = record.get("seals", record.get("observed_seals", {}))
            observations = (
                {"container_no": number, "seal_no": seal, "page": page,
                 "evidence": f"{number} / {seal}"}
                for number, seal in seals.items()
            )
            _write_document(tx, case, source, observations)

    store.transaction(write)


def load_public_case(store: GraphStore) -> None:
    """Load source-backed public cases without a provider key."""
    _load_seal_case(store)
    weight_evidence.load_public_weight_cases(store)


def save_reviewed_document(store: GraphStore, reviewed: dict) -> str:
    """Persist one reviewed file atomically, with retry-safe identity based on its bytes."""
    bill_of_lading = reviewed["bill_of_lading"].strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{2,59}", bill_of_lading):
        raise ValueError("Enter a valid bill of lading number.")
    document_type = reviewed["document_type"]
    if document_type not in UPLOAD_TYPES:
        raise ValueError("This document type is not supported for seal comparison.")
    case_key = f"upload:{bill_of_lading}"
    case = {"case_key": case_key, "bill_of_lading": bill_of_lading,
            "title": f"Bill of lading {bill_of_lading}", "kind": "upload"}
    source = {
        "document_key": f"upload:{reviewed['source_sha256']}",
        "document_type": document_type,
        "name": reviewed["name"].strip(),
        "page": None,
        "source_url": None,
        "source_sha256": reviewed["source_sha256"],
    }
    if not source["name"]:
        raise ValueError("The uploaded document needs a filename.")
    observations = []
    for review in reviewed["observations"]:
        number = normalize("container_no", review["container_no"])
        if not re.fullmatch(r"[A-Z]{4}[0-9]{7}", number):
            raise ValueError("A container number must contain four letters and seven digits.")
        seal = review["seal_no"].strip()
        if not seal or not review["evidence"].strip():
            raise ValueError("Every observation needs a seal number and source text.")
        quote = normalize("seal_no", review["evidence"])
        normalized_seal = normalize("seal_no", seal)
        if not normalized_seal or number not in quote or normalized_seal not in quote:
            raise ValueError("The source excerpt must include the reviewed container and seal.")
        observations.append({**review, "container_no": number, "seal_no": seal})

    def write(tx: Transaction) -> None:
        existing = tx.read(_DOCUMENT_CASE, {"key": source["document_key"]})
        if existing:
            if existing[0]["key"] != case_key:
                raise ValueError("This file has already been reviewed under another case.")
            return
        if document_type != "bill_of_lading":
            declared = {row["number"] for row in tx.read(_DECLARED_CONTAINERS, {"key": case_key})}
            if not declared:
                raise ValueError("Import the bill of lading for this case first.")
            unknown = {row["container_no"] for row in observations} - declared
            if unknown:
                raise ValueError("Containers missing from this bill of lading: "
                                 + ", ".join(sorted(unknown)))
        _write_document(tx, case, source, observations)

    store.transaction(write)
    return case_key


def list_cases(store: GraphStore) -> list[dict]:
    return store.read(_CASES)


def _status(claims: list[dict]) -> str:
    declared = {normalize("seal_no", c["seal_no"]) for c in claims if c["role"] == "declared"}
    observed = {normalize("seal_no", c["seal_no"]) for c in claims if c["role"] == "observed"}
    if len(declared) > 1:
        return "conflicting_declarations"
    if len(observed) > 1:
        return "conflicting_observations"
    if not declared or not observed:
        return "incomplete"
    return "match" if declared == observed else "mismatch"


def case_detail(store: GraphStore, key: str) -> dict | None:
    graph = store.graph(_CASE_GRAPH, {"key": key})
    if not graph["nodes"]:
        return None
    case = next(node["props"] for node in graph["nodes"] if node["label"] == "EvidenceCase")
    case.setdefault("topic", "seals")
    documents = [node["props"] for node in graph["nodes"] if node["label"] == "EvidenceDocument"]
    grouped: dict[str, list[dict]] = defaultdict(list)
    for node in graph["nodes"]:
        if node["label"] == "SealObservation":
            grouped[node["props"]["container_no"]].append(node["props"])
    containers = [
        {"container_no": number, "status": _status(claims),
         "claims": sorted(claims, key=lambda row: (row["role"], row["page"], row["document_key"]))}
        for number, claims in sorted(grouped.items())
    ]
    weights = [node["props"] for node in graph["nodes"] if node["label"] == "WeightObservation"]
    aggregates = [
        node["props"] for node in graph["nodes"] if node["label"] == "AggregateObservation"
    ]
    resolved = None
    if case.get("topic") == "weights":
        from shipset import resolution

        resolved = resolution.case_resolution(store, key)
        if resolved["cells"]:
            links = resolution.linked_containers(resolved)
            weights = [
                {**row, "container_no": links[row["key"]]["container_no"],
                 "match": "decision", "decision_key": links[row["key"]]["key"],
                 "decision_method": links[row["key"]]["method"]}
                if row["key"] in links and not row.get("container_no") else row
                for row in weights
            ]
            _merge_graph(graph, store.graph(resolution.RESOLUTION_GRAPH, {"key": key}))
        else:
            resolved = None
    return {"case": case, "documents": documents, "containers": containers, "weights": weights,
            "weight_findings": weight_evidence.comparison_findings(weights),
            "weight_candidates": weight_evidence.comparison_candidates(weights, case.get("bay")),
            "resolution": resolved, "aggregates": aggregates, "graph": graph}


def _merge_graph(graph: dict, extra: dict) -> None:
    """Add the nodes and relationships of ``extra`` that ``graph`` does not have yet."""
    for name in ("nodes", "edges"):
        seen = {item["id"] for item in graph[name]}
        graph[name].extend(item for item in extra[name] if item["id"] not in seen)
