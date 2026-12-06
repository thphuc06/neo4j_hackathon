"""Load sourced maritime weight claims and compare matched containers."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from shipset.normalize import iso6346_valid, normalize
from shipset.store import GraphStore, Transaction

DATA_DIRECTORY = Path(__file__).resolve().parent.parent / "data"
CARGO_BASIS = "gross_cargo_weight"
PLAN_BASIS = "planned_vgm"
WEIGHT_BASES = (CARGO_BASIS, PLAN_BASIS, "verified_vgm")

_NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_STEM = re.compile(r"[A-Z]{3}[UJZ]\d{6}")
_CLIPPED_TAIL = re.compile(r"[A-Z]{2}[UJZ]\d{6}")
_UNIT_TO_KG = {
    **dict.fromkeys(("kg", "kgs", "kilogram", "kilograms"), Decimal(1)),
    **dict.fromkeys(("t", "mt", "tonne", "tonnes", "metric ton", "metric tons"), Decimal(1000)),
    **dict.fromkeys(("metric tonne", "metric tonnes"), Decimal(1000)),
    **dict.fromkeys(("lb", "lbs", "pound", "pounds"), Decimal("0.45359237")),
}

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
    w.identifier_scope = item.identifier_scope, w.source_crop = item.source_crop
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
    amount = str(raw_amount).strip()
    factor = _UNIT_TO_KG.get(unit.strip().lower().rstrip("."))
    if factor is None or not _NUMBER.fullmatch(amount):
        raise ValueError(f"Invalid weight amount or unit: {raw_amount!r} {unit!r}.")
    weight = Decimal(amount.replace(",", "")) * factor
    if weight <= 0:
        raise ValueError("Weights must be greater than zero.")
    return weight


def _number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _source_key(case_key: str, source_id: str) -> str:
    return f"{case_key}/{source_id}"


def _observation_rows(case_key: str, observations: list[dict]) -> list[dict]:
    # Use full, valid IDs from this case. A loading-plan stem identifies a container
    # only when one of those IDs supplies the check digit.
    candidates: dict[str, set[str]] = defaultdict(set)
    numbers = [normalize("container_no", item["container_id"]) for item in observations]
    for number in numbers:
        if iso6346_valid(number):
            candidates[number[:-1]].add(number)

    rows = []
    for index, (item, number) in enumerate(zip(observations, numbers), start=1):
        basis = item["basis"]
        if basis not in WEIGHT_BASES:
            raise ValueError(f"Unknown weight basis: {basis!r}.")
        container, match = None, "unmatched"
        if iso6346_valid(number):
            container, match = number, "exact"
        elif basis == PLAN_BASIS and _STEM.fullmatch(number) and len(candidates[number]) == 1:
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


def save_reviewed_weights(store: GraphStore, reviewed: dict) -> str:
    """Save one reviewed file and connect observations within its upload case."""
    digest = reviewed["source_sha256"]
    case_id = (reviewed.get("case_id") or f"CASE-{digest[:12]}").strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,59}", case_id):
        raise ValueError("Use letters, digits and hyphens in the weight case ID.")
    case_key, document_key = f"upload-weight:{case_id}", f"upload-weight:{digest}"
    vessel = (reviewed.get("vessel") or "").strip()
    bay = str(reviewed.get("bay") or "").strip() or None
    name = reviewed["name"].strip()
    if not name or not reviewed["observations"]:
        raise ValueError("A weight document needs a filename and reviewed observations.")

    observations = []
    for index, row in enumerate(reviewed["observations"], start=1):
        basis = row["basis"]
        number = normalize("container_no", row["container_id"])
        abbreviated_plan_id = basis == PLAN_BASIS and (
            _STEM.fullmatch(number) or _CLIPPED_TAIL.fullmatch(number)
        )
        if not (iso6346_valid(number) or abbreviated_plan_id):
            raise ValueError(f"Invalid container identifier for this weight basis: {number}.")
        quote = row["evidence"].strip()
        if number not in normalize("container_no", quote):
            raise ValueError("The reviewed excerpt must include the source container identifier.")
        observations.append({**row, "document_key": document_key, "evidence": quote,
                             "key": f"{document_key}/weight/{index}"})

    def write(tx: Transaction) -> None:
        prior = tx.read(_DOCUMENT_CASE, {"document_key": document_key})
        if prior:
            if prior[0]["key"] != case_key:
                raise ValueError("This file has already been reviewed under another case.")
            return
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
            raise ValueError("Enter the vessel for this weight case.")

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
            "key": document_key, "title": name, "document_type": "weight_document", "page": None,
            "url": None, "sha256": digest, "file": None, "pages": None,
        }]})
        _write_weights(tx, weights)
        from shipset import resolution

        resolution.apply_rules(tx, case_key)

    store.transaction(write)
    return case_key


def comparison_findings(weights: list[dict]) -> list[dict]:
    """Flag a planned VGM below cargo weight or equal to it, leaving no tare."""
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


def comparison_candidates(weights: list[dict], case_bay: str | None) -> list[dict]:
    """Suggest a unique same-bay clipped identifier for review, without joining it."""
    if not case_bay:
        return []
    cargo: dict[str, dict[str, dict]] = defaultdict(dict)
    planned: dict[str, dict[str, dict]] = defaultdict(dict)
    for row in weights:
        number = row.get("container_no")
        if row["basis"] == CARGO_BASIS and number and iso6346_valid(number):
            cargo[number[1:-1]][row["key"]] = row
        elif (row["basis"] == PLAN_BASIS and not number
              and canonical_bay(row.get("bay")) == canonical_bay(case_bay)):
            tail = normalize("container_no", row["container_id"])
            if _CLIPPED_TAIL.fullmatch(tail):
                planned[tail][row["key"]] = row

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
