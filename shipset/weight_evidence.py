"""Load sourced maritime weight claims and compare matched containers."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from decimal import Decimal
from itertools import combinations
from pathlib import Path

from shipset.evidence_normalize import AUTHORITY, DOCUMENT_TYPES, container_identity, weight_kg
from shipset.store import GraphStore, Transaction

DATA_DIRECTORY = Path(__file__).resolve().parent.parent / "data"
CARGO_BASIS = "gross_cargo_weight"
PLAN_BASIS = "planned_vgm"
VGM_BASIS = "verified_vgm"
WEIGHED_BASIS = "weighed_gross_mass"
WEIGHT_BASES = (CARGO_BASIS, PLAN_BASIS, VGM_BASIS, WEIGHED_BASIS)
#: Bases that weigh the container together with its cargo.
GROSS_MASS_BASES = (VGM_BASIS, WEIGHED_BASIS)
SCOPES = ("container", "single_container_total")
SHIPMENT_CASE_PREFIXES = ("upload:", "upload-ref:")
#: Section 4.6: claims of one basis differ by more than max(50 kg, 0.5 %), and the implied tare.
DISAGREEMENT_FLOOR_KG = Decimal(50)
DISAGREEMENT_RATIO = Decimal("0.005")
TARE_RANGE_KG = (1500, 5000)

_SAVE_CASE = """
MERGE (c:EvidenceCase {key: $key})
SET c.title = $title, c.kind = $kind, c.topic = $topic, c.vessel = $vessel,
    c.bay = $bay, c.investigation_url = $investigation_url
"""

_SAVE_VESSEL = """
MATCH (c:EvidenceCase {key: $case_key})
MERGE (v:EvidenceVessel {key: $vessel_key})
ON CREATE SET v.name = $vessel
MERGE (c)-[:ON_VESSEL]->(v)
"""

_SAVE_BAY = """
MATCH (c:EvidenceCase {key: $case_key})
MERGE (b:EvidenceBay {key: $bay_key})
ON CREATE SET b.number = $bay
SET b.labels = $labels
MERGE (c)-[:HAS_BAY]->(b)
"""

_SAVE_DOCUMENTS = """
MATCH (c:EvidenceCase {key: $case_key})
UNWIND $sources AS source
MERGE (d:EvidenceDocument {key: source.key})
SET d.name = source.title, d.document_type = source.document_type,
    d.page = source.page, d.source_url = source.url, d.source_sha256 = source.sha256,
    d.file = source.file, d.pages = source.pages, d.source_note = source.source_note,
    d.extraction_model = source.extraction_model, d.extraction_method = source.extraction_method,
    d.extraction_rows_proposed = source.rows_proposed,
    d.extraction_rows_retained = source.rows_retained
MERGE (c)-[:HAS_EVIDENCE]->(d)
"""

_SAVE_WEIGHTS = """
UNWIND $weights AS item
MATCH (d:EvidenceDocument {key: item.document_key})
MERGE (w:WeightObservation {key: item.key})
SET w.document_key = item.document_key, w.basis = item.basis,
    w.container_id = item.container_id, w.container_no = item.container_no,
    w.match = item.match, w.raw_amount = item.raw_amount, w.unit = item.unit, w.kg = item.kg,
    w.page = item.page, w.evidence = item.evidence, w.bay = item.bay,
    w.plan_row = item.plan_row, w.display_level_from_top = item.display_level_from_top,
    w.identifier_scope = item.identifier_scope, w.source_crop = item.source_crop,
    w.scope = item.scope, w.warnings = item.warnings
MERGE (d)-[:STATES_WEIGHT]->(w)
"""

_LINK_CONTAINERS = """
UNWIND $weights AS item
MATCH (w:WeightObservation {key: item.key})
MERGE (b:EvidenceContainer {key: item.container_key})
ON CREATE SET b.number = item.container_no
MERGE (w)-[:FOR_CONTAINER]->(b)
"""

_LINK_BAYS = """
UNWIND $weights AS item
MATCH (w:WeightObservation {key: item.key}), (b:EvidenceBay {key: item.bay_key})
MERGE (w)-[:PLANNED_IN]->(b)
"""

_SAVE_AGGREGATES = """
UNWIND $aggregates AS item
MATCH (d:EvidenceDocument {key: item.document_key})
MERGE (a:AggregateObservation {key: item.key})
SET a.document_key = item.document_key, a.measure = item.measure, a.label = item.label,
    a.value = item.value, a.unit = item.unit, a.basis = item.basis, a.page = item.page,
    a.printed_page = item.printed_page, a.evidence = item.evidence
MERGE (d)-[:STATES_AGGREGATE]->(a)
"""

_READ_CASE = "MATCH (c:EvidenceCase {key: $case_key}) RETURN c"
_DOCUMENT_CASE = """
MATCH (c:EvidenceCase)-[:HAS_EVIDENCE]->(:EvidenceDocument {key: $document_key})
RETURN c.key AS key
"""
_CASE_WEIGHTS = """
MATCH (:EvidenceCase {key: $case_key})-[:HAS_EVIDENCE]->(:EvidenceDocument)
      -[:STATES_WEIGHT]->(w:WeightObservation)
RETURN w
"""


def canonical_bay(label: object) -> str | None:
    """The 40-foot bay a bay label belongs to: 41, 42 and 43 are all bay 42 (ISO bay numbering)."""
    digits = re.sub(r"\D", "", str(label or ""))
    if not digits:
        return None
    number = int(digits)
    if number % 2 == 1:
        number = number + 1 if number % 4 == 1 else number - 1
    return str(number)


def bay_aliases(label: object) -> list[str]:
    """Every label that names the same physical 40-foot bay."""
    bay = canonical_bay(label)
    if bay is None:
        return []
    number = int(bay)
    return [str(number - 1), bay, str(number + 1)] if number % 2 == 0 else [bay]


def _kg(raw_amount: str, unit: str) -> Decimal:
    return weight_kg(str(raw_amount).strip(), str(unit).strip())["kg"]


def _valid_full(number: str) -> bool:
    """Whether ``number`` is a full container ID whose ISO 6346 check digit matches."""
    identity = container_identity(number)
    return identity["kind"] == "full" and bool(identity["check_digit_ok"])


def _number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _source_key(case_key: str, source_id: str) -> str:
    return f"{case_key}/{source_id}"


def _observation_rows(case_key: str, observations: list[dict]) -> list[dict]:
    # Use full, valid IDs from this case. A loading-plan stem identifies a container
    # only when one of those IDs supplies the check digit.
    candidates: dict[str, set[str]] = defaultdict(set)
    identities = [container_identity(item["container_id"]) for item in observations]
    for identity in identities:
        if identity["kind"] == "full" and identity["check_digit_ok"]:
            candidates[identity["normalized"][:-1]].add(identity["normalized"])

    rows = []
    for index, (item, identity) in enumerate(zip(observations, identities), start=1):
        basis = item["basis"]
        if basis not in WEIGHT_BASES:
            raise ValueError(f"Unknown weight basis: {basis!r}.")
        number = identity["normalized"]
        container, match = None, "unmatched"
        if identity["kind"] == "full":
            container, match = number, "exact" if identity["check_digit_ok"] else "check_digit"
        elif (basis == PLAN_BASIS and identity["kind"] == "stem"
              and len(candidates[number]) == 1):
            container, = candidates[number]
            match = "iso6346_stem"
        document_key = item.get("document_key") or _source_key(case_key, item["source_id"])
        bay = item.get("bay") if basis == PLAN_BASIS else None
        rows.append({
            **item,
            "key": item.get("key") or f"{document_key}/weight/{index}",
            "document_key": document_key,
            "raw_amount": str(item["raw_amount"]),
            "kg": _number(_kg(item["raw_amount"], item["unit"])),
            "container_no": container,
            "container_key": f"{case_key}/{container}" if container else None,
            "match": match,
            "bay": str(bay) if bay is not None else None,
            "bay_key": f"{case_key}/bay/{canonical_bay(bay)}" if bay is not None else None,
        })
    return rows


def _write_case_context(tx: Transaction, case: dict, weights: list[dict]) -> None:
    case_key, vessel, bay = case["key"], case["vessel"], case["bay"]
    tx.execute(_SAVE_CASE, case)
    if vessel:
        tx.execute(_SAVE_VESSEL, {"case_key": case_key, "vessel_key": f"{case_key}/vessel",
                                  "vessel": vessel})
    bays = {canonical_bay(row["bay"]) for row in weights if row["bay"] is not None}
    if bay is not None:
        bays.add(canonical_bay(bay))
    for number in sorted(bays - {None}):
        tx.execute(_SAVE_BAY, {"case_key": case_key, "bay_key": f"{case_key}/bay/{number}",
                               "bay": number, "labels": bay_aliases(number)})


def _write_weights(tx: Transaction, weights: list[dict]) -> None:
    if weights:
        tx.execute(_SAVE_WEIGHTS, {"weights": weights})
        tx.execute(_LINK_CONTAINERS, {"weights": [row for row in weights if row["container_no"]]})
        tx.execute(_LINK_BAYS, {"weights": [row for row in weights if row["bay"] is not None]})


def _save_case(tx: Transaction, data: dict) -> str:
    case_key = "public:" + data["case_id"].removeprefix("ntsb-").upper()
    observations = data.get("observations", [])
    bay = data.get("bay")
    weights = _observation_rows(case_key, observations)
    _write_case_context(tx, {
        "key": case_key, "title": data["title"], "kind": "public",
        "topic": "weights" if observations else "aggregate", "vessel": data.get("vessel"),
        "bay": str(bay) if bay is not None else None,
        "investigation_url": data.get("investigation_url"),
    }, weights)
    extraction = {item["source_id"]: item for item in data.get("extraction", [])}
    sources = []
    for record in data["sources"]:
        run = extraction.get(record["id"], {})
        sources.append({
            "key": _source_key(case_key, record["id"]), "title": record["title"],
            "document_type": record.get("evidence_basis") or "investigation_report",
            "page": record.get("page"), "url": record["url"], "sha256": record.get("sha256"),
            "file": record.get("file"), "pages": record.get("pages"),
            "source_note": record.get("source_note"), "extraction_model": run.get("model"),
            "extraction_method": run.get("method"), "rows_proposed": run.get("rows_proposed"),
            "rows_retained": run.get("rows_retained"),
        })
    tx.execute(_SAVE_DOCUMENTS, {"case_key": case_key, "sources": sources})
    _write_weights(tx, weights)
    aggregates = [
        {**row, "key": f"{_source_key(case_key, row['source_id'])}/aggregate/{index}",
         "document_key": _source_key(case_key, row["source_id"])}
        for index, row in enumerate(data.get("aggregates", []), start=1)
    ]
    if aggregates:
        tx.execute(_SAVE_AGGREGATES, {"aggregates": aggregates})
    return case_key


def load_public_weight_cases(store: GraphStore) -> None:
    """Load weight observations and associated aggregate research from checked-in sources."""
    cases: dict[str, dict] = {}
    catalogue = DATA_DIRECTORY / "maritime-sources.json"
    if catalogue.is_file():
        records = json.loads(catalogue.read_text(encoding="utf-8"))["cases"]
        cases.update({item["case_id"]: item for item in records})
    extraction = DATA_DIRECTORY / "ntsb-dca24fm023.json"
    if extraction.is_file():
        data = json.loads(extraction.read_text(encoding="utf-8"))
        context = cases.get(data["case_id"], {})
        sources = {row["id"]: row for row in context.get("sources", [])}
        for row in data["sources"]:
            sources[row["id"]] = {**sources.get(row["id"], {}), **row}
        cases[data["case_id"]] = {**context, **data, "sources": list(sources.values())}

    def write(tx: Transaction) -> None:
        from shipset import resolution

        keys = [_save_case(tx, case) for case in cases.values()]
        resolution.refresh(tx, keys)

    if cases:
        store.transaction(write)


def _alnum(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _clean_weights(reviewed: dict, document_key: str) -> list[dict]:
    """Validate the reviewed rows and attach their server-computed warnings and scope."""
    rows = reviewed["observations"]
    distinct = {container_identity(row["container_id"])["normalized"] for row in rows}
    observations = []
    for index, row in enumerate(rows, start=1):
        basis = row["basis"]
        identity = container_identity(row["container_id"])
        number = identity["normalized"]
        if identity["kind"] == "invalid" or (
            identity["kind"] != "full" and basis != PLAN_BASIS
        ):
            reason = identity["reason"] or "a weight of this basis needs a full number"
            raise ValueError(
                f"Invalid container identifier for this weight basis: {number} ({reason})."
            )
        quote = row["evidence"].strip()
        if number not in _alnum(quote):
            raise ValueError("The reviewed excerpt must include the source container identifier.")
        scope = row.get("scope") or "container"
        if scope not in SCOPES:
            raise ValueError("The scope must be container or single_container_total.")
        if scope == "single_container_total" and len(distinct) != 1:
            raise ValueError("A shipment total belongs to one container, but this document "
                             "lists more than one.")
        warnings = ["check_digit"] if identity["check_digit_ok"] is False else []
        warnings.extend(weight_kg(row["raw_amount"], row["unit"])["warnings"])
        observations.append({**row, "document_key": document_key, "evidence": quote,
                             "key": f"{document_key}/weight/{index}", "scope": scope,
                             "warnings": warnings})
    return observations


def _write_vessel_document(tx: Transaction, reviewed: dict, observations: list[dict],
                           references: list[dict], names: dict) -> str:
    case_key, document_key = names["case_key"], names["document_key"]
    case_id, digest = names["case_id"], reviewed["source_sha256"]
    vessel = (reviewed.get("vessel") or "").strip()
    bay = str(reviewed.get("bay") or "").strip() or None
    prior = tx.read(_DOCUMENT_CASE, {"document_key": document_key})
    if prior:
        if prior[0]["key"] != case_key:
            raise ValueError("This file has already been reviewed under another case.")
        return case_key
    saved = tx.read(_READ_CASE, {"case_key": case_key})
    current = saved[0]["c"]["props"] if saved else {}
    current_vessel = current.get("vessel")
    current_bay = current.get("bay")
    if current_vessel and vessel and current_vessel.casefold() != vessel.casefold():
        raise ValueError("The selected case uses a different vessel.")
    if current_bay and bay and canonical_bay(current_bay) != canonical_bay(bay):
        raise ValueError("The selected case uses a different bay.")
    case_vessel, case_bay = current_vessel or vessel, current_bay or bay
    if not case_vessel:
        raise ValueError("Enter the vessel for this weight case, or choose its shipment case.")

    stored = [row["w"]["props"] for row in tx.read(_CASE_WEIGHTS, {"case_key": case_key})]
    claims = [
        {**row, "bay": case_bay if row["basis"] == PLAN_BASIS else None}
        for row in stored + observations
    ]
    weights = _observation_rows(case_key, claims)
    _write_case_context(tx, {
        "key": case_key, "title": f"{case_vessel} · {case_id}", "kind": "upload",
        "topic": "weights", "vessel": case_vessel, "bay": case_bay, "investigation_url": None,
    }, weights)
    tx.execute(_SAVE_DOCUMENTS, {"case_key": case_key, "sources": [{
        "key": document_key, "title": reviewed["name"].strip(), "document_type": "weight_document",
        "page": None, "url": None, "sha256": digest, "file": None, "pages": None,
    }]})
    _write_references(tx, case_key, document_key, references)
    _write_weights(tx, weights)
    from shipset import resolution

    resolution.apply_rules(tx, case_key)
    return case_key


def _write_references(tx: Transaction, case_key: str, document_key: str,
                      references: list[dict]) -> None:
    from shipset import evidence

    evidence.write_references(tx, case_key, document_key, references)


def _write_shipment_document(tx: Transaction, reviewed: dict, observations: list[dict],
                             references: list[dict], names: dict) -> dict:
    """Attach a reviewed weight file to a shipment case chosen by the linking rules of 4.4."""
    from shipset import evidence

    document_key, document_type = names["document_key"], names["document_type"]
    explicit = (reviewed.get("case_key") or "").strip() or None
    existing = tx.read(evidence._DOCUMENT_CASE, {"key": document_key})
    if existing:
        evidence._check_retry(existing[0]["key"], explicit, references)
        return {"case_key": existing[0]["key"],
                "linked_by": existing[0]["linked_by"] or "reference"}
    numbers = {container_identity(row["container_id"])["normalized"] for row in observations}
    case, linked_by = evidence._choose_case(tx, explicit, references, numbers,
                                            AUTHORITY.get(document_type))
    case_key = case["case_key"]
    if "title" not in case:
        case = {**case, "title": case_key, "bill_of_lading": None, "kind": "upload"}
    evidence._write_document(tx, case, {
        "document_key": document_key, "document_type": document_type,
        "name": reviewed["name"].strip(), "page": None, "source_url": None,
        "source_sha256": reviewed["source_sha256"], "linked_by": linked_by,
    }, [], references)
    stored = [row["w"]["props"] for row in tx.read(_CASE_WEIGHTS, {"case_key": case_key})]
    _write_weights(tx, _observation_rows(case_key, stored + observations))
    return {"case_key": case_key, "linked_by": linked_by}


def save_weight_document(store: GraphStore, reviewed: dict) -> dict:
    """Save one reviewed weight file; return its case key and how it was linked (if shipment).

    With ``case_key`` (an existing ``upload:`` or ``upload-ref:`` shipment case), or with
    references and no vessel or case ID, the weights join a shipment case by the linking rules
    of the seal pipeline. Otherwise they go to the vessel case of ``case_id`` as before.
    """
    from shipset import evidence

    digest = reviewed["source_sha256"]
    name = reviewed["name"].strip()
    if not name or not reviewed["observations"]:
        raise ValueError("A weight document needs a filename and reviewed observations.")
    references = evidence._clean_references(reviewed)
    explicit = (reviewed.get("case_key") or "").strip() or None
    shipment = explicit is not None or (
        not (reviewed.get("vessel") or "").strip() and not reviewed.get("case_id")
        and bool(references)
    )
    document_key = f"upload-weight:{digest}"
    observations = _clean_weights(reviewed, document_key)
    if shipment:
        document_type = reviewed.get("document_type") or "weight_document"
        if document_type != "weight_document" and (
            document_type not in DOCUMENT_TYPES or document_type == "unsupported"
        ):
            raise ValueError("Choose a supported document type for this weight document.")
        names = {"document_key": document_key, "document_type": document_type}
        return store.transaction(
            lambda tx: _write_shipment_document(tx, reviewed, observations, references, names))

    case_id = (reviewed.get("case_id") or f"CASE-{digest[:12]}").strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,59}", case_id):
        raise ValueError("Use letters, digits and hyphens in the weight case ID.")
    names = {"case_key": f"upload-weight:{case_id}", "document_key": document_key,
             "case_id": case_id}
    key = store.transaction(
        lambda tx: _write_vessel_document(tx, reviewed, observations, references, names))
    return {"case_key": key, "linked_by": None}


def save_reviewed_weights(store: GraphStore, reviewed: dict) -> str:
    """Save one reviewed file and connect observations within its case."""
    return save_weight_document(store, reviewed)["case_key"]


def _planned_findings(weights: list[dict]) -> list[dict]:
    by_container: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for observation in weights:
        number = observation.get("container_no")
        if number and observation["basis"] in (CARGO_BASIS, PLAN_BASIS):
            by_container[number][observation["basis"]].append(observation)

    findings = []
    for number, claims in sorted(by_container.items()):
        for gross in claims[CARGO_BASIS]:
            for planned in claims[PLAN_BASIS]:
                gross_kg = _kg(gross["raw_amount"], gross["unit"])
                planned_kg = _kg(planned["raw_amount"], planned["unit"])
                delta = gross_kg - planned_kg
                if delta >= 0:
                    findings.append({
                        "container_no": number,
                        "status": "planned_below_cargo" if delta else "planned_equals_cargo",
                        "delta_kg": _number(delta),
                        "gross_cargo_weight": gross,
                        "planned_vgm": planned,
                    })
    return findings


def _document_of(claim: dict) -> object:
    return claim.get("document_key") or claim.get("key") or id(claim)


def _disagreement_findings(weights: list[dict]) -> list[dict]:
    """Two documents give weights for the same container that differ too much.

    Same basis gives ``cargo_weight_disagreement``. A shipper's VGM against a weighing by
    customs, a terminal or a weighbridge gives ``vgm_weighing_disagreement``.
    """
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for observation in weights:
        number = observation.get("container_no")
        if number and observation["basis"] in (CARGO_BASIS, *GROSS_MASS_BASES):
            family = CARGO_BASIS if observation["basis"] == CARGO_BASIS else "gross_mass"
            grouped[(number, family)].append(observation)

    findings = []
    for (number, _family), claims in sorted(grouped.items()):
        for first, second in combinations(claims, 2):
            if _document_of(first) == _document_of(second):
                continue
            first_kg, second_kg = (_kg(c["raw_amount"], c["unit"]) for c in (first, second))
            tolerance = max(DISAGREEMENT_FLOOR_KG, max(first_kg, second_kg) * DISAGREEMENT_RATIO)
            if abs(first_kg - second_kg) > tolerance:
                same = first["basis"] == second["basis"]
                if not same and first["basis"] != VGM_BASIS:
                    first, second = second, first
                findings.append({
                    "container_no": number,
                    "status": "cargo_weight_disagreement" if same
                    else "vgm_weighing_disagreement",
                    "basis": first["basis"] if same else None,
                    "delta_kg": _number(abs(first_kg - second_kg)),
                    "tolerance_kg": _number(tolerance),
                    "claims": [first, second],
                })
    return findings


def _tare_findings(weights: list[dict]) -> list[dict]:
    """A container-plus-cargo mass minus the gross cargo weight is no plausible tare."""
    by_container: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for observation in weights:
        number = observation.get("container_no")
        if number and observation["basis"] in (CARGO_BASIS, *GROSS_MASS_BASES):
            by_container[number][observation["basis"]].append(observation)

    low, high = TARE_RANGE_KG
    findings = []
    for number, claims in sorted(by_container.items()):
        for gross in claims[CARGO_BASIS]:
            for basis in GROSS_MASS_BASES:
                for mass in claims[basis]:
                    tare = _kg(mass["raw_amount"], mass["unit"]) - _kg(
                        gross["raw_amount"], gross["unit"])
                    if not low <= tare <= high:
                        findings.append({
                            "container_no": number,
                            "status": "vgm_tare_implausible",
                            "basis": basis,
                            "delta_kg": _number(tare),
                            "tare_range_kg": [low, high],
                            "gross_cargo_weight": gross,
                            "gross_mass": mass,
                            # Kept for readers of the first version of this finding.
                            basis: mass,
                        })
    return findings


def comparison_findings(weights: list[dict]) -> list[dict]:
    """Compare the weight claims of one case (section 4.6).

    ``planned_below_cargo`` and ``planned_equals_cargo`` flag a planned VGM that leaves no tare;
    ``cargo_weight_disagreement`` flags two documents that differ by more than max(50 kg, 0.5 %);
    ``vgm_tare_implausible`` flags a VGM minus cargo outside 1,500-5,000 kg.
    """
    return (_planned_findings(weights) + _disagreement_findings(weights)
            + _tare_findings(weights))


def comparison_candidates(weights: list[dict], case_bay: str | None) -> list[dict]:
    """Suggest a unique same-bay clipped identifier for review, without joining it."""
    if not case_bay:
        return []
    cargo: dict[str, dict[str, dict]] = defaultdict(dict)
    planned: dict[str, dict[str, dict]] = defaultdict(dict)
    for row in weights:
        number = row.get("container_no")
        if row["basis"] == CARGO_BASIS and number and _valid_full(number):
            cargo[number[1:-1]][row["key"]] = row
        elif (row["basis"] == PLAN_BASIS and not number
              and canonical_bay(row.get("bay")) == canonical_bay(case_bay)):
            identity = container_identity(row["container_id"])
            if identity["kind"] == "clipped":
                planned[identity["normalized"]][row["key"]] = row

    candidates = []
    for tail, plan_rows in sorted(planned.items()):
        if len(plan_rows) != 1 or len(cargo[tail]) != 1:
            continue
        plan, = plan_rows.values()
        gross, = cargo[tail].values()
        delta = _kg(gross["raw_amount"], gross["unit"]) - _kg(plan["raw_amount"], plan["unit"])
        if delta > 0:
            candidates.append({
                "container_no": gross["container_no"], "status": "candidate_below_cargo",
                "delta_kg": _number(delta), "gross_cargo_weight": gross,
                "planned_vgm": {**plan, "match": "clipped_tail_candidate"},
                "review_note": "Only a shortened plan identifier is available. Confirm both "
                               "documents identify the same container before treating this as "
                               "a weight discrepancy.",
            })
    return candidates
