"""Collect every variant's numbers into results/summary.json and print the report tables.

Run: .venv/Scripts/python research/experiments/summarize.py
"""

from __future__ import annotations

import json

import resolve
from _common import RESULTS, bl_rows

KEYS = ["correct_links", "wrong_links", "links_on_unresolvable", "review_total",
        "review_on_match_with_right_candidate", "review_on_unresolvable",
        "review_on_none_cells", "missed_matches"]


def row(name, met, llm=None):
    """One table row."""
    r = {"variant": name, **{k: met.get(k, 0) for k in KEYS}}
    if llm:
        r.update({"llm_calls": llm["cases"], "tokens_in": llm["tokens_in"],
                  "tokens_out": llm["tokens_out"], "wall_s": llm["wall_seconds"],
                  "call_s": llm["sum_call_seconds"], "usd": llm["usd"]})
    return r


def main() -> None:
    det = json.loads((RESULTS / "deterministic.json").read_text())
    rows = []
    for name in ("baseline_R16", "baseline_F", "b0_id_only_F", "b_R16", "b_F", "b2_plain_rule_F",
                 "b3_one_to_one_F"):
        rows.append(row(name, det["metrics"][name]))
    for mode in ("c", "d"):
        for model in ("claude-haiku-5-5", "claude-sonnet-5-5"):
            d = json.loads((RESULTS / f"llm_{mode}_{model}.json").read_text())
            rows.append(row(f"{mode}_{model}_raw", d["metrics_raw"], d))
            rows.append(row(f"{mode}_{model}_gated", d["metrics_gated"], d))
    # stability of c on a second run
    runs2 = {}
    for model in ("claude-haiku-5-5", "claude-sonnet-5-5"):
        d = json.loads((RESULTS / f"llm_c_{model}_run2.json").read_text())
        runs2[model] = {"gated": {k: d["metrics_gated"].get(k, 0) for k in KEYS},
                        "raw": {k: d["metrics_raw"].get(k, 0) for k in KEYS}}
    ledger = json.loads((RESULTS / "spend.json").read_text())
    by_label = {}
    for e in ledger:
        key = e["label"].split(":")[0] + ":" + e["label"].split(":")[1] + ":" + e["model"] if e[
            "label"].startswith("adjudicate") else e["label"].split(":")[0] + ":" + e["model"]
        by_label.setdefault(key, [0, 0.0])
        by_label[key][0] += 1
        by_label[key][1] += e["usd"]
    # threshold sensitivity of variant b (link threshold), without any LLM
    bl = bl_rows()
    cells = [resolve.annotate(c) for c in resolve.cells_from_llm()]
    sens = {}
    for thr in (7.0, 8.0, 9.0, 10.0, 11.0, 12.0):
        resolve.LINK_AT = thr
        m = resolve.evaluate(resolve.variant_b(cells, bl), cells)
        sens[str(thr)] = {k: m.get(k, 0) for k in KEYS}
    resolve.LINK_AT = 9.0
    out = {"rows": rows, "llm_c_second_run": runs2,
           "link_threshold_sensitivity_variant_b": sens,
           "unread_as_unresolvable_variant_b": {
               k: det["metrics_unread_as_unresolvable"]["b_F"].get(k, 0) for k in KEYS},
           "spend_total_usd": round(sum(e["usd"] for e in ledger), 4),
           "spend_calls": len(ledger),
           "spend_by_step_usd": {k: {"calls": v[0], "usd": round(v[1], 4)} for k, v in by_label.items()}}
    (RESULTS / "summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
