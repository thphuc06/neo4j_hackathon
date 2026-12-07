"""Document claims kept in a local Relate graph, with provenance for each observed seal."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from shipset import weight_evidence
from shipset.evidence_normalize import (
    AUTHORITY,
    DOCUMENT_TYPES,
    REFERENCE_KINDS,
    SEAL_PARTIES,
    container_identity,
    merge_references,
    normalize_reference,
    normalize_seal,
    reference_match_key,
    reference_problem,
)
from shipset.store import GraphStore, Transaction

PUBLIC_CASE = Path(__file__).resolve().parent.parent / "data" / "jnch-3383103.json"
#: Types whose rows can carry a seal (section 2): everything except weights, plans and unknowns.
_NO_SEAL_TYPES = ("weighbridge_ticket", "stowage_plan", "unsupported")
UPLOAD_TYPES = tuple(kind for kind in DOCUMENT_TYPES if kind not in _NO_SEAL_TYPES)
MAX_REFERENCES = 20
SEAL_CASE_PREFIXES = ("upload:", "upload-ref:")
LINKED_BY = ("reviewer", "reference", "container", "new")
_REFERENCE_TITLES = {
    "bill_of_lading": "Bill of lading",
    "booking": "Booking",
    "shipping_bill": "Shipping bill",
    "bill_of_entry": "Bill of entry",
    "manifest": "Manifest",
    "invoice": "Invoice",
    "other": "Reference",
}
_CHOOSE_CASE = "Choose the case this document belongs to."
_AMBIGUOUS_CASE = "This document matches more than one case. " + _CHOOSE_CASE
_PARTY_BUCKETS_OPEN = ("carrier", "shipper", "unknown")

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

_REFERENCE_GRAPH = """
MATCH (c:EvidenceCase {key: $key})-[has:HAS_REFERENCE]->(r:EvidenceReference)
OPTIONAL MATCH (c)-[:HAS_EVIDENCE]->(d:EvidenceDocument)-[cites:CITES]->(r)
RETURN c, has, r, d, cites
"""

_SAVE_DOCUMENT = """
MERGE (c:EvidenceCase {key: $case_key})
ON CREATE SET c.bill_of_lading = $bill_of_lading, c.kind = $kind, c.title = $title
MERGE (d:EvidenceDocument {key: $document_key})
ON CREATE SET d.document_type = $document_type, d.name = $name, d.page = $page,
              d.source_url = $source_url, d.source_sha256 = $source_sha256,
              d.part = $part
SET d.linked_by = $linked_by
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
SET s.party = item.party, s.label = item.label, s.file_key = item.file_key
MERGE (d)-[:STATES_SEAL]->(s)
MERGE (s)-[:FOR_CONTAINER]->(b)
"""

_SAVE_REFERENCES = """
MATCH (c:EvidenceCase {key: $case_key}), (d:EvidenceDocument {key: $document_key})
UNWIND $references AS item
MERGE (r:EvidenceReference {key: item.key})
SET r.kind = item.kind, r.value = item.value
MERGE (c)-[:HAS_REFERENCE]->(r)
MERGE (d)-[:CITES]->(r)
"""

_CASE_MANIFESTS = """
MATCH (:EvidenceCase {key: $case_key})-[:HAS_REFERENCE]->(r:EvidenceReference)
WHERE r.kind = 'manifest'
RETURN r.value AS value
"""

_DOCUMENT_CASE = """
MATCH (c:EvidenceCase)-[:HAS_EVIDENCE]->(d:EvidenceDocument {key: $key})
RETURN c.key AS key, d.linked_by AS linked_by
"""

_FILE_CASE = """
MATCH (c:EvidenceCase)-[:HAS_EVIDENCE]->(d:EvidenceDocument)
WHERE d.key = $key OR d.key STARTS WITH $part_prefix
RETURN c.key AS key, d.linked_by AS linked_by
LIMIT 1
"""

_CASE_EXISTS = "MATCH (c:EvidenceCase {key: $key}) RETURN c.key AS key"

_REFERENCE_CASES = """
UNWIND $keys AS reference_key
MATCH (c:EvidenceCase)-[:HAS_REFERENCE]->(:EvidenceReference {key: reference_key})
WHERE c.key STARTS WITH 'upload:' OR c.key STARTS WITH 'upload-ref:'
RETURN DISTINCT c.key AS key
"""

_BILL_CASES = """
MATCH (c:EvidenceCase)
WHERE c.key STARTS WITH 'upload:' OR c.key STARTS WITH 'upload-ref:'
OPTIONAL MATCH (c)-[:HAS_REFERENCE]->(r:EvidenceReference)
WHERE r.kind = 'bill_of_lading'
RETURN c.key AS key, c.bill_of_lading AS bill, collect(r.value) AS bills
"""

_CASE_BILLS = """
MATCH (:EvidenceCase {key: $case_key})-[:HAS_REFERENCE]->(r:EvidenceReference)
WHERE r.kind = 'bill_of_lading'
RETURN r.value AS value
"""

_CONTAINER_CASES = """
MATCH (c:EvidenceCase)-[:HAS_EVIDENCE]->(:EvidenceDocument)-[:STATES_SEAL]->(s:SealObservation)
WHERE c.key STARTS WITH 'upload:' OR c.key STARTS WITH 'upload-ref:'
WITH c, collect(DISTINCT s.container_no) AS numbers
WHERE any(n IN numbers WHERE n IN $numbers)
RETURN c.key AS key, numbers
"""

_BILL_CONTAINERS = """
MATCH (:EvidenceCase {key: $key})-[:HAS_EVIDENCE]->(d:EvidenceDocument)
      -[:STATES_SEAL]->(s:SealObservation)
WHERE d.document_type = 'bill_of_lading'
RETURN DISTINCT s.container_no AS number
"""


def _role(document_type: str) -> str:
    return "declared" if AUTHORITY.get(document_type) == "declared" else "observed"


def _write_document(
    tx: Transaction, case: dict, source: dict, observations: Iterable[dict],
    references: Iterable[dict] = (),
) -> None:
    document_key = source["document_key"]
    role = _role(source["document_type"])
    claims = []
    for index, observation in enumerate(observations, start=1):
        claims.append({
            **observation,
            "key": f"{document_key}/{index}",
            "container_key": f"{case['case_key']}/{observation['container_no']}",
            "role": role,
            "party": observation.get("seal_party") or "unknown",
            "label": observation.get("seal_label"),
            "file_key": source.get("file_key") or document_key,
        })
    document = {key: value for key, value in source.items() if key != "file_key"}
    tx.execute(_SAVE_DOCUMENT, {"linked_by": None, "part": None, **case, **document})
    if claims:
        tx.execute(_SAVE_CLAIMS, {"document_key": document_key, "claims": claims})
    write_references(tx, case["case_key"], document_key, references)


def write_references(tx: Transaction, case_key: str, document_key: str,
                     references: Iterable[dict]) -> None:
    """Join a document and its case to their references (section 4.4).

    A bare manifest number cites the line-numbered form the case already holds, so one IGM
    stays one node. A bill of lading printed without separators cites the form the case holds.
    """
    references = list(references)
    if any(item["kind"] == "bill_of_lading" for item in references):
        held = {reference_match_key(row["value"]): row["value"]
                for row in tx.read(_CASE_BILLS, {"case_key": case_key})}
        references = [
            {**item, "normalized": held.get(reference_match_key(item["normalized"]),
                                            item["normalized"])}
            if item["kind"] == "bill_of_lading" else item
            for item in references
        ]
    if any(item["kind"] == "manifest" for item in references):
        held = [row["value"] for row in tx.read(_CASE_MANIFESTS, {"case_key": case_key})]
        references = [
            {**item, "normalized": next(
                (value for value in sorted(held) if value.startswith(item["normalized"] + "/")),
                item["normalized"])}
            if item["kind"] == "manifest" else item
            for item in references
        ]
    rows, seen = [], set()
    for item in references:
        key = f"{item['kind']}:{item['normalized']}"
        if key not in seen:
            seen.add(key)
            rows.append({"key": key, "kind": item["kind"], "value": item["normalized"]})
    if rows:
        tx.execute(_SAVE_REFERENCES, {"case_key": case_key, "document_key": document_key,
                                      "references": rows})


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


def _clean_references(reviewed: dict) -> list[dict]:
    """Return the reviewed references with normalised values; the legacy B/L field joins them."""
    raw = [dict(item) for item in reviewed.get("references") or []]
    legacy = (reviewed.get("bill_of_lading") or "").strip()
    if legacy and not any(item.get("kind") == "bill_of_lading" for item in raw):
        raw.insert(0, {"kind": "bill_of_lading", "value": legacy})
    references, seen = [], set()
    for item in raw:
        kind = item.get("kind")
        if kind not in REFERENCE_KINDS:
            raise ValueError("Use a known reference type: " + ", ".join(REFERENCE_KINDS) + ".")
        value = normalize_reference(kind, str(item.get("value") or ""))
        pattern = r"[A-Z0-9][A-Z0-9./-]{2,59}" if kind == "bill_of_lading" else r"\S{2,60}"
        if not re.fullmatch(pattern, value) or reference_problem(kind, value):
            name = "bill of lading number" if kind == "bill_of_lading" else f"{kind} reference"
            raise ValueError(f"Enter a valid {name}.")
        if (kind, value) not in seen:
            seen.add((kind, value))
            references.append({"kind": kind, "value": item["value"], "normalized": value})
    if len(references) > MAX_REFERENCES:
        raise ValueError(f"A document can cite at most {MAX_REFERENCES} references.")
    return merge_references(references)


def _clean_observations(reviewed: dict) -> list[dict]:
    observations = []
    for review in reviewed["observations"]:
        identity = container_identity(review["container_no"])
        if identity["kind"] != "full":
            reason = identity["reason"] or "a seal needs a full number of 4 letters and 7 digits"
            raise ValueError(
                f"A container number must contain four letters and seven digits: "
                f"{review['container_no']} ({reason})."
            )
        number = identity["normalized"]
        seal = review["seal_no"].strip()
        if not seal or not review["evidence"].strip():
            raise ValueError("Every observation needs a seal number and source text.")
        party = review.get("seal_party") or "unknown"
        if party not in SEAL_PARTIES:
            raise ValueError("The seal party must be one of: " + ", ".join(SEAL_PARTIES) + ".")
        quote = re.sub(r"[^A-Z0-9]", "", review["evidence"].upper())
        normalized_seal = re.sub(r"[^A-Z0-9]", "", normalize_seal(seal))
        if not normalized_seal or number not in quote or normalized_seal not in quote:
            raise ValueError("The source excerpt must include the reviewed container and seal.")
        label = (review.get("seal_label") or "").strip() or None
        part = " ".join((review.get("source_document") or "").split()) or None
        observations.append({**review, "container_no": number, "seal_no": seal,
                             "seal_party": party, "seal_label": label,
                             "source_document": part})
    return observations


def _document_parts(file_key: str, name: str, observations: list[dict]) -> list[dict]:
    """Split a packet's rows by the document within the file that reports them.

    A file with one titled document (or none) stays one node keyed by its bytes. A packet with
    several, such as two panchanamas on different dates, gets one node per document, ordered by
    first page and keyed ``{file_key}#{n}``. Rows without a title form their own part.
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    titles: dict[str, str | None] = {}
    for row in observations:
        title = row.get("source_document")
        group = title.casefold() if title else ""
        titles.setdefault(group, title)
        groups[group].append(row)
    if len(groups) == 1:
        return [{"document_key": file_key, "name": name, "part": None, "page": None,
                 "observations": observations}]
    ordered = sorted(groups, key=lambda group: (min(row["page"] for row in groups[group]),
                                                group))
    return [
        {"document_key": f"{file_key}#{index}",
         "name": f"{name} · {titles[group] or 'other pages'}",
         "part": titles[group],
         "page": min(row["page"] for row in groups[group]),
         "observations": groups[group]}
        for index, group in enumerate(ordered, start=1)
    ]


def _unique(candidates: Iterable[str]) -> str | None:
    found = sorted(set(candidates))
    if len(found) > 1:
        raise ValueError(_AMBIGUOUS_CASE)
    return found[0] if found else None


def _choose_case(
    tx: Transaction, explicit: str | None, references: list[dict], numbers: set[str],
    authority: str | None,
) -> tuple[dict, str]:
    """Pick the case for a document by the linking rules of section 4.4; return it and why."""
    if explicit:
        if not explicit.startswith(SEAL_CASE_PREFIXES) or not tx.read(_CASE_EXISTS,
                                                                      {"key": explicit}):
            raise ValueError("The selected case does not exist.")
        return {"case_key": explicit}, "reviewer"
    bills = [item for item in references if item["kind"] == "bill_of_lading"]
    if bills:
        bill = bills[0]["normalized"]
        wanted = {reference_match_key(item["normalized"]) for item in bills}
        found = _unique(
            row["key"] for row in tx.read(_BILL_CASES, {})
            if wanted & {reference_match_key(value) for value in [row["bill"], *row["bills"]]
                         if value})
        if found:
            return {"case_key": found}, "reference"
        return {"case_key": f"upload:{bill}", "bill_of_lading": bill,
                "title": f"Bill of lading {bill}", "kind": "upload"}, "reference"
    keys = [f"{item['kind']}:{item['normalized']}" for item in references]
    found = _unique(row["key"] for row in tx.read(_REFERENCE_CASES, {"keys": keys})) if keys \
        else None
    if found:
        return {"case_key": found}, "reference"
    cases = {row["key"]: set(row["numbers"])
             for row in tx.read(_CONTAINER_CASES, {"numbers": sorted(numbers)})}
    found = _unique(
        key for key, held in cases.items()
        if (held <= numbers if authority == "declared" else numbers <= held)
    )
    if found:
        return {"case_key": found}, "container"
    if not references:
        raise ValueError(_CHOOSE_CASE)
    first = references[0]
    return {"case_key": f"upload-ref:{first['kind']}:{first['normalized']}",
            "bill_of_lading": None, "kind": "upload",
            "title": f"{_REFERENCE_TITLES[first['kind']]} {first['normalized']}"}, "new"


def save_document(store: GraphStore, reviewed: dict) -> dict:
    """Persist one reviewed file atomically; return its case key and how it was linked."""
    document_type = reviewed["document_type"]
    if document_type not in UPLOAD_TYPES:
        raise ValueError("This document type is not supported for seal comparison.")
    name = reviewed["name"].strip()
    if not name:
        raise ValueError("The uploaded document needs a filename.")
    references = _clean_references(reviewed)
    observations = _clean_observations(reviewed)
    explicit = (reviewed.get("case_key") or "").strip() or None
    numbers = {row["container_no"] for row in observations}
    authority = AUTHORITY.get(document_type)
    file_key = f"upload:{reviewed['source_sha256']}"
    parts = _document_parts(file_key, name, observations)

    def write(tx: Transaction) -> dict:
        existing = tx.read(_FILE_CASE, {"key": file_key, "part_prefix": file_key + "#"})
        if existing:
            _check_retry(existing[0]["key"], explicit, references)
            return {"case_key": existing[0]["key"],
                    "linked_by": existing[0]["linked_by"] or "reference"}
        case, linked_by = _choose_case(tx, explicit, references, numbers, authority)
        case_key = case["case_key"]
        if authority == "observed":
            declared = {row["number"] for row in tx.read(_BILL_CONTAINERS, {"key": case_key})}
            unknown = numbers - declared
            if declared and unknown:
                raise ValueError("Containers missing from this bill of lading: "
                                 + ", ".join(sorted(unknown)))
        if "title" not in case:
            case = {**case, "title": case_key, "bill_of_lading": None, "kind": "upload"}
        for part in parts:
            source = {
                "document_key": part["document_key"], "document_type": document_type,
                "name": part["name"], "page": part["page"], "part": part["part"],
                "source_url": None, "source_sha256": reviewed["source_sha256"],
                "file_key": file_key, "linked_by": linked_by,
            }
            _write_document(tx, case, source, part["observations"], references)
        return {"case_key": case_key, "linked_by": linked_by}

    return store.transaction(write)


def _check_retry(existing_key: str, explicit: str | None, references: list[dict]) -> None:
    """Reject a repeat save whose explicit choice or B/L points at another case."""
    bills = [item for item in references if item["kind"] == "bill_of_lading"]
    chosen = explicit or (f"upload:{bills[0]['normalized']}" if bills else None)
    if chosen is not None and chosen != existing_key:
        raise ValueError("This file has already been reviewed under another case.")


def save_reviewed_document(store: GraphStore, reviewed: dict) -> str:
    """Persist one reviewed file atomically, with retry-safe identity based on its bytes."""
    return save_document(store, reviewed)["case_key"]


def list_cases(store: GraphStore) -> list[dict]:
    return store.read(_CASES)


def _claim_sets(claims: list[dict], role: str) -> dict[str, dict[str, set[str]]]:
    """Seal sets by party bucket and document, for the claims of one role."""
    buckets: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for claim in claims:
        if claim["role"] == role:
            party = claim.get("party") or "unknown"
            # The documents of one packet file are read together: the same file at two dates
            # records a sequence of examinations, not two disagreeing sources.
            source = claim.get("file_key") or claim.get("document_key")
            buckets[party][source].add(normalize_seal(claim["seal_no"]))
    return buckets


def _conflicting(buckets: dict[str, dict[str, set[str]]]) -> bool:
    """Whether two documents give different seal sets for the same party bucket."""
    return any(len({frozenset(seals) for seals in docs.values()}) > 1
               for docs in buckets.values())


def _seal_review(claims: list[dict]) -> tuple[str, set[str]]:
    """Return the status of one container and the additional observed seals (section 4.5)."""
    declared_sets = _claim_sets(claims, "declared")
    observed_sets = _claim_sets(claims, "observed")
    declared = {seal for docs in declared_sets.values() for seals in docs.values()
                for seal in seals}
    unexpected = set()
    additional = set()
    for claim in claims:
        seal = normalize_seal(claim["seal_no"])
        if claim["role"] != "observed" or seal in declared:
            continue
        if (claim.get("party") or "unknown") in _PARTY_BUCKETS_OPEN:
            unexpected.add(seal)
        else:
            additional.add(seal)
    observed = {seal for docs in observed_sets.values() for seals in docs.values()
                for seal in seals}
    if _conflicting(declared_sets):
        status = "conflicting_declarations"
    elif _conflicting(observed_sets):
        status = "conflicting_observations"
    elif not declared or not observed:
        status = "incomplete"
    elif declared - observed or unexpected:
        status = "mismatch"
    else:
        status = "match"
    return status, (additional if declared else set())


def _status(claims: list[dict]) -> str:
    return _seal_review(claims)[0]


def _container_view(number: str, claims: list[dict]) -> dict:
    status, additional = _seal_review(claims)
    rows = [
        {**claim, "party": claim.get("party") or "unknown",
         "additional": normalize_seal(claim["seal_no"]) in additional}
        for claim in claims
    ]
    return {
        "container_no": number, "status": status,
        "additional_seals": sorted(additional),
        "claims": sorted(rows, key=lambda row: (row["role"], row["page"], row["document_key"])),
    }


def case_detail(store: GraphStore, key: str) -> dict | None:
    graph = store.graph(_CASE_GRAPH, {"key": key})
    if not graph["nodes"]:
        return None
    _merge_graph(graph, store.graph(_REFERENCE_GRAPH, {"key": key}))
    case = next(node["props"] for node in graph["nodes"] if node["label"] == "EvidenceCase")
    case.setdefault("topic", "seals")
    documents = [node["props"] for node in graph["nodes"] if node["label"] == "EvidenceDocument"]
    grouped: dict[str, list[dict]] = defaultdict(list)
    for node in graph["nodes"]:
        if node["label"] == "SealObservation":
            grouped[node["props"]["container_no"]].append(node["props"])
    containers = [_container_view(number, claims) for number, claims in sorted(grouped.items())]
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
    references = sorted(
        (node["props"] for node in graph["nodes"] if node["label"] == "EvidenceReference"),
        key=lambda row: row["key"],
    )
    return {"case": case, "documents": documents, "containers": containers, "weights": weights,
            "references": references,
            "weight_findings": weight_evidence.comparison_findings(weights),
            "weight_candidates": weight_evidence.comparison_candidates(weights, case.get("bay")),
            "resolution": resolved, "aggregates": aggregates, "graph": graph}


def _merge_graph(graph: dict, extra: dict) -> None:
    """Add the nodes and relationships of ``extra`` that ``graph`` does not have yet."""
    for name in ("nodes", "edges"):
        seen = {item["id"] for item in graph[name]}
        graph[name].extend(item for item in extra[name] if item["id"] not in seen)
