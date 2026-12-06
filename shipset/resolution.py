"""Resolve shortened plan identifiers to full container numbers with two independent channels.

Channel one compares the plan stub with each bill-of-lading number. Channel two compares each
B/L weight with an independent weight printed for the same deck slot (NTSB Figure 6). A link is
kept as an immutable ``Decision`` node; later decisions supersede earlier ones and are never
edited. Design and evaluation: ``research/document-graph-resolution.md`` section 4.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from decimal import Decimal

from shipset.store import GraphStore, Transaction
from shipset.weight_evidence import (  # noqa: F401  (bay helpers re-exported)
    CARGO_BASIS,
    DATA_DIRECTORY,
    PLAN_BASIS,
    bay_aliases,
    canonical_bay,
)

SLOT_FILES = (DATA_DIRECTORY / "ntsb-dca24fm023-figure6.json",)
TOLERANCE_KG = 100      # Figure 6 prints tonnes to one decimal
GATE_KG = 300           # a plan weight this close to the slot weight was booked correctly
LINK_AT = 9.0
LEAD_AT = 4.0
MAX_CANDIDATES = 5
ID_POINTS = {"exact": 8.0, "wildcard": 7.0, "edit1": 3.0, "edit2": 1.5, "far": -4.0}
_ORDER = ("exact", "wildcard", "edit1", "edit2", "far")
RULE_METHOD = "rule:two-channel-v1"
HUMAN_METHOD = "human:reviewer"
STATUSES = ("proposed", "confirmed", "rejected")

_SAVE_SLOTS = """
MATCH (d:EvidenceDocument {key: $document_key})
UNWIND $slots AS item
MERGE (s:SlotObservation {key: item.key})
SET s.document_key = $document_key, s.basis = item.basis, s.bay = item.bay, s.row = item.row,
    s.tier = item.tier, s.slot = item.slot, s.raw_amount = item.raw_amount, s.unit = item.unit,
    s.kg = item.kg, s.page = item.page, s.evidence = item.evidence, s.outlined = item.outlined
MERGE (d)-[:STATES_SLOT]->(s)
"""

_PLAN_POSITIONS = """
MATCH (:EvidenceDocument {key: $document_key})-[:STATES_WEIGHT]->(w:WeightObservation)
WHERE w.plan_row IS NOT NULL AND w.display_level_from_top IS NOT NULL
RETURN w.key AS key, w.plan_row AS row, w.display_level_from_top AS level, w.bay AS bay
"""

_LINK_SLOTS = """
UNWIND $pairs AS pair
MATCH (w:WeightObservation {key: pair.cell}), (s:SlotObservation {key: pair.slot})
MERGE (w)-[:SAME_SLOT]->(s)
"""

_CASE_INPUTS = """
MATCH (:EvidenceCase {key: $case_key})-[:HAS_EVIDENCE]->(:EvidenceDocument)
      -[:STATES_WEIGHT]->(w:WeightObservation)
OPTIONAL MATCH (w)-[:SAME_SLOT]->(s:SlotObservation)
RETURN w, s
"""

_CASE_DECISIONS = """
MATCH (d:Decision {case_key: $case_key})
OPTIONAL MATCH (newer:Decision)-[:SUPERSEDES]->(d)
RETURN d, newer.key AS superseded_by
"""

_WRITE_DECISION = """
MATCH (w:WeightObservation {key: $plan_key})
MERGE (d:Decision {key: $key})
ON CREATE SET d.type = 'SAME_CONTAINER', d.case_key = $case_key, d.plan_key = $plan_key,
    d.seq = $seq, d.status = $status, d.method = $method, d.container_no = $container_no,
    d.score = $score, d.reason = $reason, d.decided_at = $decided_at, d.model = $model,
    d.verifier = $verifier, d.answer = $answer
MERGE (d)-[:FROM]->(w)
"""

_DECISION_TARGET = """
MATCH (d:Decision {key: $key})
MERGE (c:EvidenceContainer {key: $container_key})
ON CREATE SET c.number = $container_no
MERGE (d)-[:TO]->(c)
"""

_DECISION_SUPPORT = """
MATCH (d:Decision {key: $key})
UNWIND $weights AS item
MATCH (w:WeightObservation {key: item.key})
MERGE (d)-[r:SUPPORTED_BY]->(w)
SET r.role = item.role
"""

_DECISION_SLOT = """
MATCH (d:Decision {key: $key}), (s:SlotObservation {key: $slot_key})
MERGE (d)-[r:SUPPORTED_BY]->(s)
SET r.role = 'slot_weight'
"""

_SUPERSEDE = """
MATCH (d:Decision {key: $key}), (p:Decision {key: $previous})
MERGE (d)-[:SUPERSEDES]->(p)
"""

RESOLUTION_GRAPH = """
MATCH (d:Decision {case_key: $key})-[f:FROM]->(w:WeightObservation)
WHERE NOT (d)<-[:SUPERSEDES]-()
OPTIONAL MATCH (d)-[t:TO]->(c:EvidenceContainer)
OPTIONAL MATCH (w)-[at:SAME_SLOT]->(s:SlotObservation)
OPTIONAL MATCH (doc:EvidenceDocument)-[st:STATES_SLOT]->(s)
RETURN d, f, w, t, c, at, s, st, doc
"""

_REASONS = {
    "link": "{stub} matches {number} ({id_text}); Figure 6 prints {slot_t} t at slot {slot} and "
            "the B/L states {bl_t} t.",
    "contradicted": "{stub} fits {number} ({id_text}), but Figure 6 prints {slot_t} t at slot "
                    "{slot} and the B/L states {bl_t} t.",
    "no_slot": "{stub} fits {number} ({id_text}); no independent weight is printed for this "
               "slot.",
    "cohort": "{stub} fits {number}, but the plan weight already agrees with Figure 6 at slot "
              "{slot}, so this cell is outside the mis-entered cohort.",
    "weak": "Best candidate {number} scores {score} with a lead of {lead}; a link needs {need} "
            "points and a {lead_need}-point lead with no contradicting feature.",
    "none": "No B/L row is close to {stub} by identifier or by the weight at this slot.",
}
_ID_TEXT = {"exact": "every visible character agrees", "wildcard": "agrees apart from {unread} "
            "unread", "edit1": "1 character differs", "edit2": "2 characters differ",
            "far": "{mism} characters differ"}


# -- bays and slots ---------------------------------------------------------------------------

def slot_code(bay: object, row: object, tier: object) -> str:
    """A BAPLIE-style position ``BBBRRTT``."""
    return f"{int(canonical_bay(bay) or 0):03d}{int(row):02d}{int(tier):02d}"


def _case_key(case_id: str) -> str:
    prefix = "ntsb-"
    name = case_id[len(prefix):] if case_id.startswith(prefix) else case_id
    return "public:" + name.upper()


def load_slot_observations(tx: Transaction) -> list[str]:
    """Load checked-in slot weights and connect plan cells at the same slot; return case keys."""
    loaded = []
    for path in SLOT_FILES:
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        case_key = _case_key(data["case_id"])
        document_key = f"{case_key}/{data['source_id']}"
        bay = canonical_bay(data["bay"])
        slots = []
        for item in data["slots"]:
            code = slot_code(bay, item["row"], item["tier"])
            kg = int(Decimal(item["raw_amount"]) * 1000)
            slots.append({
                "key": f"{document_key}/slot/{code}", "basis": data["basis"], "bay": bay,
                "row": int(item["row"]), "tier": int(item["tier"]), "slot": code,
                "raw_amount": item["raw_amount"], "unit": data["unit"], "kg": kg,
                "page": data["page"], "outlined": bool(item.get("outlined")),
                "evidence": f"{data['figure']} row {int(item['row']):02d} tier {item['tier']}: "
                            f"{item['raw_amount']} {data['unit']}",
            })
        if not tx.read("MATCH (d:EvidenceDocument {key: $key}) RETURN d.key AS key",
                       {"key": document_key}):
            continue
        tx.execute(_SAVE_SLOTS, {"document_key": document_key, "slots": slots})
        tiers = data["plan_tiers_from_top"]
        known = {row["key"] for row in slots}
        plan_document = f"{case_key}/{data['plan_source_id']}"
        pairs = []
        for cell in tx.read(_PLAN_POSITIONS, {"document_key": plan_document}):
            level = int(cell["level"])
            if not 1 <= level <= len(tiers) or canonical_bay(cell["bay"] or bay) != bay:
                continue
            key = f"{document_key}/slot/{slot_code(bay, cell['row'], tiers[level - 1])}"
            if key in known:
                pairs.append({"cell": cell["key"], "slot": key})
        if pairs:
            tx.execute(_LINK_SLOTS, {"pairs": pairs})
        loaded.append(case_key)
    return loaded


# -- identifier channel -----------------------------------------------------------------------

def parse_stub(raw: str) -> tuple[int | None, str]:
    """Return (form, text): 9 = owner letters 2-3 + U + serial, 10 = no check digit, 11 = full."""
    text = re.sub(r"[^A-Z0-9?]", "", str(raw).upper())
    if len(text) == 10 and text[0] == "?":
        text = text[1:]
    return (len(text), text) if len(text) in (9, 10, 11) else (None, text)


def _segment(number: str, form: int) -> str:
    return {9: number[1:10], 10: number[:10], 11: number}[form]


def compare_id(form: int, stub: str, number: str) -> dict:
    """Character comparison of a stub with the part of a full number it shows."""
    target = _segment(number, form)
    diffs = [{"at": index + 1, "stub": a, "number": b}
             for index, (a, b) in enumerate(zip(stub, target)) if a != "?" and a != b]
    unread = stub.count("?")
    mism = len(diffs)
    if unread >= 3 or mism > 2:
        level = "far"
    elif mism == 0:
        level = "wildcard" if unread else "exact"
    else:
        level = "edit1" if mism == 1 else "edit2"
    return {"segment": target, "diffs": diffs, "mismatches": mism, "unread": unread,
            "level": level}


# -- two-channel rule -------------------------------------------------------------------------

def _tonnes(kg: float) -> str:
    return f"{kg / 1000:.3f}".rstrip("0").rstrip(".")


def score_cell(cell: dict, bl_rows: list[dict]) -> dict:
    """Score every plausible B/L row for one plan cell and return link, review or none."""
    form, stub = parse_stub(cell["stub"])
    slot = cell.get("slot")
    slot_kg = slot["kg"] if slot else None
    plan_kg = cell.get("plan_kg")
    band = [row for row in bl_rows
            if slot_kg is not None and abs(row["kg"] - slot_kg) <= TOLERANCE_KG]
    gate = -8.0 if (slot_kg is not None and plan_kg is not None
                    and abs(plan_kg - slot_kg) <= GATE_KG) else 0.0
    rows = []
    for row in bl_rows:
        comparison = compare_id(form, stub, row["container_no"]) if form else {
            "segment": "", "diffs": [], "mismatches": 99, "unread": 0, "level": "far"}
        in_band = slot_kg is not None and abs(row["kg"] - slot_kg) <= TOLERANCE_KG
        if comparison["mismatches"] > 2 and not in_band:
            continue
        rows.append({**row, **comparison, "in_band": in_band,
                     "slot_delta_kg": None if slot_kg is None else row["kg"] - slot_kg})
    for row in rows:
        rank = _ORDER.index(row["level"])
        peers = sum(1 for other in rows
                    if other["level"] != "far" and _ORDER.index(other["level"]) <= rank)
        tie = -3.0 * (peers - 1) if row["level"] != "far" else 0.0
        if slot_kg is None:
            weight = 0.0
        elif row["in_band"]:
            weight = 5.0 - 0.5 * math.log2(len(band))
        else:
            weight = -2.0 if abs(row["kg"] - slot_kg) <= 500 else -6.0
        row["points"] = {"id": ID_POINTS[row["level"]], "tie": tie, "weight": round(weight, 2),
                         "gate": gate}
        row["score"] = round(sum(row["points"].values()), 2)
    rows.sort(key=lambda r: (-r["score"], r["mismatches"], r["unread"], r["container_no"]))
    result = {"outcome": "none", "container_no": None, "score": None, "lead": None,
              "flags": [], "candidates": rows[:MAX_CANDIDATES]}
    values = {"stub": cell["stub"], "slot": slot["slot"] if slot else "-",
              "slot_t": slot["raw_amount"] if slot else "-"}
    if not rows:
        result["reason"] = _REASONS["none"].format(**values)
        return result
    best = rows[0]
    lead = best["score"] - (rows[1]["score"] if len(rows) > 1 else -99.0)
    points = best["points"]
    negative = points["weight"] < 0 or points["gate"] < 0 or best["level"] == "far"
    values.update(number=best["container_no"], bl_t=_tonnes(best["kg"]), score=best["score"],
                  lead=round(lead, 2), need=LINK_AT, lead_need=LEAD_AT,
                  id_text=_ID_TEXT[best["level"]].format(unread=best["unread"],
                                                          mism=best["mismatches"]))
    if best["level"] in ("exact", "wildcard") and points["weight"] < 0:
        result["flags"].append("id_fits_but_slot_weight_contradicts")
    if best["level"] != "far" and slot_kg is None:
        result["flags"].append("no_slot_weight")
    if points["gate"] < 0:
        result["flags"].append("outside_mis_entered_cohort")
    result.update(container_no=best["container_no"], score=best["score"], lead=round(lead, 2))
    if best["score"] >= LINK_AT and not negative and lead >= LEAD_AT:
        result.update(outcome="link", reason=_REASONS["link"].format(**values))
    elif best["score"] >= 0 or result["flags"]:
        template = ("contradicted" if "id_fits_but_slot_weight_contradicts" in result["flags"]
                    else "cohort" if "outside_mis_entered_cohort" in result["flags"]
                    else "no_slot" if "no_slot_weight" in result["flags"] else "weak")
        result.update(outcome="review", reason=_REASONS[template].format(**values))
    else:
        result.update(container_no=None, reason=_REASONS["none"].format(**values))
    return result


def verify_link(cell: dict, container_no: str, bl_rows: list[dict]) -> tuple[bool, str]:
    """Deterministic checks for a proposed link; a link they contradict is never accepted."""
    row = next((item for item in bl_rows if item["container_no"] == container_no), None)
    if row is None:
        return False, "The proposed container is not a row of the bill of lading."
    form, stub = parse_stub(cell["stub"])
    if not form:
        return False, "The plan identifier is unreadable."
    comparison = compare_id(form, stub, container_no)
    if comparison["mismatches"] > 3 or comparison["unread"] > 2:
        return False, (f"The identifiers differ too much ({comparison['mismatches']} differing, "
                       f"{comparison['unread']} unread).")
    slot = cell.get("slot")
    if slot is None:
        return False, "No independent weight is printed for this slot."
    if abs(row["kg"] - slot["kg"]) > TOLERANCE_KG:
        return False, (f"The B/L weight {_tonnes(row['kg'])} t contradicts Figure 6 "
                       f"{slot['raw_amount']} t at slot {slot['slot']}.")
    if cell.get("plan_kg") is not None and abs(cell["plan_kg"] - slot["kg"]) <= GATE_KG:
        return False, "The plan weight agrees with Figure 6, so the cell is outside the cohort."
    rivals = sorted(
        other["container_no"] for other in bl_rows
        if other is not row and abs(other["kg"] - slot["kg"]) <= TOLERANCE_KG
        and compare_id(form, stub, other["container_no"])["mismatches"]
        <= comparison["mismatches"])
    if rivals:
        return False, f"Another weight-compatible row is as close by identifier: {rivals[0]}."
    return True, "Identifier and slot weight both support the link."


# -- reading the case -------------------------------------------------------------------------

def _inputs(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    cells, bl = [], []
    for row in rows:
        weight = row["w"]["props"]
        if weight["basis"] == CARGO_BASIS and weight.get("container_no"):
            bl.append({"key": weight["key"], "container_no": weight["container_no"],
                       "kg": weight["kg"], "page": weight.get("page"),
                       "document_key": weight["document_key"]})
        elif weight["basis"] == PLAN_BASIS and not weight.get("container_no"):
            slot = row["s"]["props"] if row.get("s") else None
            cells.append({"key": weight["key"], "stub": weight["container_id"],
                          "plan_kg": weight["kg"], "bay": weight.get("bay"),
                          "row": weight.get("plan_row"),
                          "level": weight.get("display_level_from_top"),
                          "document_key": weight["document_key"], "page": weight.get("page"),
                          "slot": None if slot is None else {
                              key: slot.get(key) for key in (
                                  "key", "slot", "row", "tier", "kg", "raw_amount", "unit",
                                  "page", "document_key", "evidence")}})
    unique = {row["container_no"]: row for row in sorted(bl, key=lambda r: r["key"])}
    cells.sort(key=lambda c: (str(c.get("row") or ""), str(c.get("level") or ""), c["key"]))
    return cells, sorted(unique.values(), key=lambda r: r["container_no"])


def _decisions(rows: list[dict]) -> dict[str, list[dict]]:
    by_cell: dict[str, list[dict]] = {}
    for row in rows:
        decision = {**row["d"]["props"], "superseded_by": row.get("superseded_by")}
        for name in ("verifier", "answer"):
            if isinstance(decision.get(name), str):
                decision[name] = json.loads(decision[name])
        by_cell.setdefault(decision["plan_key"], []).append(decision)
    for history in by_cell.values():
        history.sort(key=lambda d: -d["seq"])
    return by_cell


def _head(history: list[dict]) -> dict | None:
    current = [d for d in history if not d.get("superseded_by")]
    return current[0] if current else None


def _state(head: dict | None) -> str:
    if head is None:
        return "unmatched"
    return {"confirmed": "linked", "proposed": "review", "rejected": "rejected"}[head["status"]]


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _write(tx: Transaction, case_key: str, cell: dict, history: list[dict], *, status: str,
           method: str, container_no: str | None, reason: str, score: float | None = None,
           model: str | None = None, verifier: dict | None = None,
           answer: dict | None = None) -> dict:
    if status not in STATUSES:
        raise ValueError("Unknown decision status.")
    head = _head(history)
    seq = max((d["seq"] for d in history), default=0) + 1
    key = f"{cell['key']}/decision/{seq}"
    tx.execute(_WRITE_DECISION, {
        "key": key, "case_key": case_key, "plan_key": cell["key"], "seq": seq,
        "status": status, "method": method, "container_no": container_no, "score": score,
        "reason": reason, "decided_at": _now(), "model": model,
        "verifier": None if verifier is None else json.dumps(verifier),
        "answer": None if answer is None else json.dumps(answer),
    })
    if container_no:
        tx.execute(_DECISION_TARGET, {"key": key, "container_no": container_no,
                                      "container_key": f"{case_key}/{container_no}"})
    support = [{"key": cell["key"], "role": "plan_cell"}]
    bl_key = next((c["key"] for c in cell.get("candidates", [])
                   if c["container_no"] == container_no), None)
    if bl_key:
        support.append({"key": bl_key, "role": "bl_row"})
    tx.execute(_DECISION_SUPPORT, {"key": key, "weights": support})
    if cell.get("slot"):
        tx.execute(_DECISION_SLOT, {"key": key, "slot_key": cell["slot"]["key"]})
    if head is not None:
        tx.execute(_SUPERSEDE, {"key": key, "previous": head["key"]})
    decision = {"key": key, "seq": seq, "status": status, "method": method,
                "container_no": container_no, "reason": reason, "score": score, "model": model,
                "verifier": verifier, "answer": answer, "plan_key": cell["key"],
                "superseded_by": None}
    history.insert(0, decision)
    if head is not None:
        head["superseded_by"] = key
    return decision


_RULE_STATUS = {"link": "confirmed", "review": "proposed", "none": "rejected"}


def apply_rules(tx: Transaction, case_key: str) -> int:
    """Write a rule decision for each plan cell whose rule outcome changed; return the count."""
    cells, bl = _inputs(tx.read(_CASE_INPUTS, {"case_key": case_key}))
    if not cells or not bl:
        return 0
    decisions = _decisions(tx.read(_CASE_DECISIONS, {"case_key": case_key}))
    written = 0
    for cell in cells:
        result = score_cell(cell, bl)
        history = decisions.get(cell["key"], [])
        head = _head(history)
        status = _RULE_STATUS[result["outcome"]]
        if head is None and result["outcome"] == "none":
            continue
        if head is not None and (not head["method"].startswith("rule:") or (
                head["status"], head.get("container_no")) == (status, result["container_no"])):
            continue
        _write(tx, case_key, {**cell, "candidates": result["candidates"]}, history,
               status=status, method=RULE_METHOD, container_no=result["container_no"],
               reason=result["reason"], score=result["score"])
        written += 1
    return written


def refresh(tx: Transaction, case_keys: list[str]) -> None:
    """Load slot weights, then apply the rule to each listed weight case."""
    load_slot_observations(tx)
    for case_key in case_keys:
        apply_rules(tx, case_key)


def _cell_view(cell: dict, bl: list[dict], history: list[dict]) -> dict:
    result = score_cell(cell, bl)
    head = _head(history)
    return {**cell, "rule": result, "current": head, "history": history, "state": _state(head)}


def case_resolution(store: GraphStore, case_key: str) -> dict:
    """Every plan cell with its rule result, current decision and decision history."""
    cells, bl = _inputs(store.read(_CASE_INPUTS, {"case_key": case_key}))
    decisions = _decisions(store.read(_CASE_DECISIONS, {"case_key": case_key}))
    views = [_cell_view(cell, bl, decisions.get(cell["key"], [])) for cell in cells] if bl else []
    summary = {"cells": len(views), "linked": 0, "review": 0, "rejected": 0, "unmatched": 0,
               "linked_by": {}}
    for view in views:
        summary[view["state"]] += 1
        if view["state"] == "linked":
            method = view["current"]["method"]
            summary["linked_by"][method] = summary["linked_by"].get(method, 0) + 1
    slot_findings = [
        {"plan_key": view["key"], "stub": view["stub"], "slot": view["slot"]["slot"],
         "slot_key": view["slot"]["key"], "plan_kg": view["plan_kg"],
         "slot_kg": view["slot"]["kg"], "delta_kg": view["slot"]["kg"] - view["plan_kg"]}
        for view in views
        if view["slot"] and view["slot"]["kg"] - view["plan_kg"] > GATE_KG
    ]
    return {"cells": views, "summary": summary, "slot_findings": slot_findings,
            "rule": {"tolerance_kg": TOLERANCE_KG, "link_at": LINK_AT, "lead_at": LEAD_AT}}


def linked_containers(resolution: dict) -> dict[str, dict]:
    """Plan cell key -> current confirmed decision."""
    return {view["key"]: view["current"] for view in resolution["cells"]
            if view["state"] == "linked"}


def _cell_in_tx(tx: Transaction, case_key: str, plan_key: str) -> tuple[dict, list[dict], list]:
    cells, bl = _inputs(tx.read(_CASE_INPUTS, {"case_key": case_key}))
    cell = next((item for item in cells if item["key"] == plan_key), None)
    if cell is None:
        raise ValueError("This plan cell is not in the case.")
    decisions = _decisions(tx.read(_CASE_DECISIONS, {"case_key": case_key}))
    return cell, bl, decisions.get(plan_key, [])


def review_cell(store: GraphStore, case_key: str, plan_key: str, *, action: str,
                container_no: str | None = None, note: str = "") -> dict:
    """Record a reviewer's confirm or reject as a new decision that supersedes the current one."""
    if action not in ("confirm", "reject"):
        raise ValueError("Choose confirm or reject.")
    note = " ".join(note.split())[:300]

    def write(tx: Transaction) -> dict:
        cell, bl, history = _cell_in_tx(tx, case_key, plan_key)
        head = _head(history)
        number = container_no or (head or {}).get("container_no")
        if not number or not any(row["container_no"] == number for row in bl):
            raise ValueError("Choose a container from the bill of lading.")
        result = score_cell(cell, bl)
        candidates = result["candidates"] + [row for row in bl if row["container_no"] == number]
        confirm = action == "confirm"
        reason = (f"A reviewer {'confirmed' if confirm else 'rejected'} that {cell['stub']} is "
                  f"{number}." + (f" Note: {note}" if note else ""))
        return _write(tx, case_key, {**cell, "candidates": candidates}, history,
                      status="confirmed" if confirm else "rejected", method=HUMAN_METHOD,
                      container_no=number, reason=reason)

    return store.transaction(write)


def adjudication_case(store: GraphStore, case_key: str, plan_key: str) -> dict:
    """The plan cell, its candidates and its history, for the optional LLM adjudicator."""
    cells, bl = _inputs(store.read(_CASE_INPUTS, {"case_key": case_key}))
    cell = next((item for item in cells if item["key"] == plan_key), None)
    if cell is None:
        raise ValueError("This plan cell is not in the case.")
    decisions = _decisions(store.read(_CASE_DECISIONS, {"case_key": case_key}))
    return {"cell": cell, "bl": bl, "rule": score_cell(cell, bl),
            "history": decisions.get(plan_key, [])}


def record_adjudication(store: GraphStore, case_key: str, plan_key: str, *, method: str,
                        model: str, answer: dict, container_no: str | None) -> dict:
    """Verify an adjudicator's answer and record it; an unverified link stays proposed."""

    def write(tx: Transaction) -> dict:
        cell, bl, history = _cell_in_tx(tx, case_key, plan_key)
        result = score_cell(cell, bl)
        wants_link = answer.get("decision") == "link" and container_no is not None
        if wants_link:
            ok, note = verify_link(cell, container_no, bl)
            cited = set(answer.get("evidence_ids") or [])
            if ok and ("E1" not in cited or len(cited) < 2):
                ok, note = False, "The answer does not cite the stub and a second evidence item."
        else:
            ok, note = False, "The adjudicator did not propose a link."
        # The adjudicator can only add a verified link; any other answer stays a proposal
        # for the reviewer, with its reasoning kept on the decision.
        status = "confirmed" if ok else "proposed"
        target = container_no if wants_link else result["container_no"]
        reason = str(answer.get("reason") or "")[:600]
        candidates = result["candidates"] + [row for row in bl if row["container_no"] == target]
        return _write(tx, case_key, {**cell, "candidates": candidates}, history, status=status,
                      method=method, container_no=target, reason=reason, model=model,
                      verifier={"accepted": ok, "note": note}, answer=answer)

    return store.transaction(write)
