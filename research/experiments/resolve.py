"""Deterministic resolution of plan cells to B/L rows, and scoring against the ground truth.

Variants produced here (all on the same cell list; see report section 5):
  baseline  today's shipset logic (weight_evidence._observation_rows + comparison_candidates)
  b0        auto-link on a unique ID-compatible B/L row, no other evidence (diagnostic)
  b         blocking + comparison levels + Fellegi-Sunter style additive weights + 3-way decision
The LLM stage (adjudicate.py) consumes the 'review' decisions of variant b.

Run: .venv\\Scripts\\python research\\experiments\\resolve.py
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict

from _common import HERE, RESULTS, bl_rows, load_ntsb, reviewed_plan_rows
from build_ground_truth import DASHED, TIERS, fig6_value

TOL_T = 0.10 + 1e-9          # Figure 6 is printed to 0.1 t; B/L weights are to the kg
GATE_T = 0.30 + 1e-9         # plan weight this close to Figure 6 = correctly booked = not in the cohort
LINK_AT = 9.0
REVIEW_AT = 0.0
ID_POINTS = {"exact": 8.0, "wildcard": 7.0, "edit1": 3.0, "edit2": 1.5, "far": -4.0}


# ---------------------------------------------------------------------------- cell inputs
def cells_from_llm() -> list[dict]:
    """All deck cells read by Claude from the three plan crops (input F)."""
    data = json.loads((RESULTS / "plan_cells_llm.json").read_text())
    cells = []
    for c in data["cells"]:
        weight = re.sub(r"[^0-9.]", "", c["weight"])
        cells.append({"row": int(c["row"]), "level": c["level_from_top"],
                      "stub": c["id_visible"], "plan_t": float(weight) if weight else None,
                      "colour": c["colour"], "group": c["group"]})
    return cells


def cells_from_reviewed() -> list[dict]:
    """The 16 cells in the repository's reviewed extraction (input R16)."""
    return [{"row": int(o["plan_row"]), "level": o["display_level_from_top"],
             "stub": o["container_id"], "plan_t": float(o["raw_amount"]), "colour": "orange",
             "group": o["source_crop"]} for o in reviewed_plan_rows()]


def annotate(cell: dict) -> dict:
    """Add the position (tier) and the Figure 6 value to a cell."""
    tier = TIERS[cell["level"] - 1]
    return {**cell, "tier": tier, "pos": f"{cell['row']}/{cell['level']}",
            "fig6": fig6_value(cell["row"], tier), "dashed": (cell["row"], tier) in DASHED}


# ---------------------------------------------------------------------------- ID comparison
def parse_stub(raw: str):
    """Return (form, text): form 9 = owner chars 2-3, U, serial; 10 = no check digit; 11 = full."""
    text = re.sub(r"[^A-Z0-9?]", "", raw.upper())
    if len(text) == 10 and text[0] == "?":
        text = text[1:]
    return (len(text), text) if len(text) in (9, 10, 11) else (None, text)


def segment(number: str, form: int) -> str:
    """The part of a full container number that a stub of this form shows."""
    return {9: number[1:10], 10: number[:10], 11: number}[form]


def id_compare(stub_form: int, stub: str, number: str) -> tuple[int, int]:
    """Return (mismatches, wildcards) of a stub against one full number."""
    target = segment(number, stub_form)
    mism = sum(1 for a, b in zip(stub, target) if a != "?" and a != b)
    return mism, stub.count("?")


def id_tier(mism: int, wild: int) -> str:
    """Comparison level for a (mismatches, wildcards) pair."""
    if wild >= 3:
        return "far"
    if mism == 0:
        return "wildcard" if wild else "exact"
    return {1: "edit1", 2: "edit2"}.get(mism, "far")


# ---------------------------------------------------------------------------- variant b
def score_cell(cell: dict, bl: list[dict]) -> dict:
    """Score every plausible B/L row for one cell; return candidates and a 3-way decision."""
    form, stub = parse_stub(cell["stub"])
    fig = cell["fig6"]
    band = [r for r in bl if fig is not None and abs(float(r["raw_amount"]) / 1000 - fig) <= TOL_T]
    gate = 0.0
    if fig is not None and cell["plan_t"] is not None and abs(cell["plan_t"] - fig) <= GATE_T:
        gate = -8.0
    rows = []
    for r in bl:
        number = r["container_id"]
        if form:
            mism, wild = id_compare(form, stub, number)
            tier = id_tier(mism, wild)
        else:
            mism, wild, tier = 99, 0, "far"
        kg_t = float(r["raw_amount"]) / 1000
        in_band = fig is not None and abs(kg_t - fig) <= TOL_T
        if tier == "far" and not in_band:
            continue
        if mism > 2 and not in_band:
            continue
        rows.append({"number": number, "kg_t": kg_t, "tier": tier, "mism": mism, "wild": wild,
                     "in_band": in_band, "bl_page": r["page"]})
    order = ["exact", "wildcard", "edit1", "edit2", "far"]
    for r in rows:
        better_or_equal = sum(1 for o in rows if order.index(o["tier"]) <= order.index(r["tier"])
                              and o["tier"] != "far")
        tie = -3.0 * (better_or_equal - 1) if r["tier"] != "far" else 0.0
        if fig is None:
            wt = 0.0
        elif r["in_band"]:
            wt = 5.0 - 0.5 * math.log2(len(band))
        else:
            d = abs(r["kg_t"] - fig)
            wt = -2.0 if d <= 0.5 else -6.0
        r.update({"pts_id": ID_POINTS[r["tier"]], "pts_tie": tie, "pts_weight": round(wt, 2),
                  "pts_gate": gate})
        r["score"] = round(r["pts_id"] + tie + wt + gate, 2)
    rows.sort(key=lambda r: (-r["score"], r["mism"], r["wild"]))
    out = {"candidates": rows[:5], "decision": "none", "container": None, "flags": []}
    if not rows:
        return out
    best = rows[0]
    second = rows[1]["score"] if len(rows) > 1 else -99
    negative = best["pts_weight"] < 0 or best["pts_gate"] < 0 or best["tier"] == "far"
    if best["tier"] in ("exact", "wildcard") and best["pts_weight"] < 0:
        out["flags"].append("id_fits_but_weight_at_position_contradicts")
    if best["score"] >= LINK_AT and not negative and best["score"] - second >= 4:
        out.update(decision="link", container=best["number"])
    elif best["score"] >= REVIEW_AT or out["flags"]:
        out.update(decision="review", container=best["number"])
    out["best_score"] = best["score"]
    return out


def variant_b2(cells: list[dict], bl: list[dict]) -> dict:
    """Plain-code relaxation of b (added after seeing b): accept an edit<=2 ID that is the single
    closest ID among the rows whose weight agrees at the position, with no contradiction."""
    out = {}
    for c in cells:
        res = score_cell(c, bl)
        cands = res["candidates"]
        res = {**res, "decision": "none" if res["decision"] == "none" else res["decision"]}
        if res["decision"] == "review" and cands:
            best = cands[0]
            rivals = [x for x in cands[1:] if x["in_band"] and x["tier"] != "far"
                      and x["mism"] <= best["mism"]]
            if (best["tier"] != "far" and best["in_band"] and best["pts_gate"] == 0
                    and best["pts_weight"] > 0 and not rivals):
                res["decision"] = "link"
        out[c["pos"]] = res
    return out


def variant_b3(cells: list[dict], bl: list[dict]) -> dict:
    """b2 plus a one-to-one pass (added after seeing b2): a B/L row linked to one cell cannot also
    explain another cell. A remaining review cell is linked when exactly one unclaimed row fits
    its weight band and that row is within 3 mismatches. Closed-world risk: 19 of the 39 rows are
    stowed elsewhere, so an unclaimed row in the band may belong to one of them."""
    out = variant_b2(cells, bl)
    by_pos = {c["pos"]: c for c in cells}
    claimed = {d["container"] for d in out.values() if d["decision"] == "link"}
    for pos, d in out.items():
        if d["decision"] != "review" or not d.get("candidates"):
            continue
        cell = by_pos[pos]
        form, stub = parse_stub(cell["stub"])
        fig = cell["fig6"]
        if fig is None or not form or d["flags"]:
            continue
        free = [r for r in bl if r["container_id"] not in claimed
                and abs(float(r["raw_amount"]) / 1000 - fig) <= TOL_T]
        if len(free) == 1 and id_compare(form, stub, free[0]["container_id"])[0] <= 3:
            out[pos] = {**d, "decision": "link", "container": free[0]["container_id"]}
            claimed.add(free[0]["container_id"])
    return out


def variant_b(cells: list[dict], bl: list[dict]) -> dict:
    """Run variant b over cells; key = position."""
    return {c["pos"]: score_cell(c, bl) for c in cells}


def variant_b0(cells: list[dict], bl: list[dict]) -> dict:
    """ID-only: link when exactly one B/L row is exact or wildcard-compatible."""
    out = {}
    for c in cells:
        form, stub = parse_stub(c["stub"])
        hits = []
        if form:
            for r in bl:
                m, w = id_compare(form, stub, r["container_id"])
                if id_tier(m, w) in ("exact", "wildcard"):
                    hits.append(r["container_id"])
        out[c["pos"]] = ({"decision": "link", "container": hits[0]} if len(hits) == 1
                         else {"decision": "none", "container": None})
    return out


# ---------------------------------------------------------------------------- baseline
def variant_baseline(cells: list[dict]) -> dict:
    """Today's shipset path: weight_evidence rows -> comparison_candidates (never auto-links)."""
    from shipset.weight_evidence import _observation_rows, comparison_candidates

    observations = [{**r, "source_id": "bl"} for r in bl_rows()]
    for c in cells:
        if c["plan_t"] is None:
            continue
        observations.append({"source_id": "plan", "basis": "planned_vgm", "container_id": c["stub"],
                             "raw_amount": str(c["plan_t"]), "unit": "Mt", "page": 1,
                             "bay": "42", "evidence": c["stub"], "_pos": c["pos"]})
    rows = _observation_rows("public:DCA24FM023", observations)
    found = comparison_candidates(rows, "42")
    out = {c["pos"]: {"decision": "none", "container": None} for c in cells}
    by_key = {r["key"]: r for r in rows}
    for item in found:
        key = item["planned_vgm"]["key"]
        pos = by_key[key]["_pos"]
        out[pos] = {"decision": "review", "container": item["container_no"]}
    return out


# ---------------------------------------------------------------------------- scoring
def truth_map() -> dict:
    """position -> ground-truth entry."""
    data = json.loads((HERE / "ground_truth.json").read_text())
    return {f"{x['row']}/{x['level_from_top']}": x for x in data["cohort_cells"]}


def evaluate(decisions: dict, cells: list[dict], unread_as_unresolvable: bool = False) -> dict:
    """Score decisions per cell against the labels; list every wrong or unsafe link."""
    truth = truth_map()
    m = defaultdict(int)
    wrong, unsafe, review_list = [], [], []
    for c in cells:
        pos = c["pos"]
        d = decisions[pos]
        t = truth.get(pos)
        label = t["label"] if t else "none"
        if t and unread_as_unresolvable and t["grade"].endswith("unread"):
            label = "unresolvable"
        m["cells"] += 1
        m[f"label_{label}"] += 1
        if d["decision"] == "link":
            if label == "match" and d["container"] == t["bl_container"]:
                m["correct_links"] += 1
            elif label == "unresolvable":
                m["links_on_unresolvable"] += 1
                unsafe.append({"pos": pos, "stub": c["stub"], "linked": d["container"],
                               "candidate_truth": t["bl_container"], "why": t["evidence"]})
            else:
                m["wrong_links"] += 1
                wrong.append({"pos": pos, "stub": c["stub"], "linked": d["container"],
                              "truth": t["bl_container"] if t else None, "label": label})
        elif d["decision"] == "review":
            m["review_total"] += 1
            if label == "match":
                hit = d["container"] == t["bl_container"] or any(
                    x["number"] == t["bl_container"] for x in d.get("candidates", []))
                m["review_on_match_with_right_candidate" if hit else "review_on_match_wrong"] += 1
            elif label == "unresolvable":
                m["review_on_unresolvable"] += 1
            else:
                m["review_on_none_cells"] += 1
            review_list.append({"pos": pos, "stub": c["stub"], "proposed": d["container"],
                                "label": label})
        else:
            if label == "match":
                m["missed_matches"] += 1
    return {**m, "wrong_link_list": wrong, "unsafe_link_list": unsafe, "review_list": review_list}


def main() -> None:
    bl = bl_rows()
    f_cells = [annotate(c) for c in cells_from_llm()]
    r16 = [annotate(c) for c in cells_from_reviewed()]
    results = {"inputs": {"F_cells": len(f_cells), "R16_cells": len(r16), "bl_rows": len(bl)}}
    runs = {
        "baseline_F": (variant_baseline(f_cells), f_cells),
        "baseline_R16": (variant_baseline(r16), r16),
        "b0_id_only_F": (variant_b0(f_cells, bl), f_cells),
        "b_F": (variant_b(f_cells, bl), f_cells),
        "b2_plain_rule_F": (variant_b2(f_cells, bl), f_cells),
        "b3_one_to_one_F": (variant_b3(f_cells, bl), f_cells),
        "b_R16": (variant_b(r16, bl), r16),
    }
    results["decisions"] = {k: v[0] for k, v in runs.items()}
    results["metrics"] = {k: evaluate(v[0], v[1]) for k, v in runs.items()}
    results["metrics_unread_as_unresolvable"] = {
        k: evaluate(v[0], v[1], True) for k, v in runs.items() if k.endswith("_F")}
    results["cells_F"] = f_cells
    (RESULTS / "deterministic.json").write_text(json.dumps(results, indent=1))
    keys = ["cells", "correct_links", "wrong_links", "links_on_unresolvable", "review_total",
            "review_on_match_with_right_candidate", "review_on_match_wrong",
            "review_on_unresolvable", "review_on_none_cells", "missed_matches"]
    for name, met in results["metrics"].items():
        print(name, {k: met.get(k, 0) for k in keys})
        for w in met["wrong_link_list"]:
            print("   WRONG", w)
        for w in met["unsafe_link_list"]:
            print("   UNSAFE", w["pos"], w["stub"], w["linked"])


if __name__ == "__main__":
    main()
