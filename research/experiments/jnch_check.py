"""JNCH case 3383103: what exact-ID resolution settles, and why fuzzy matching must not touch seals.

Run: .venv/Scripts/python research/experiments/jnch_check.py   (writes results/jnch_check.json)
"""

from __future__ import annotations

import difflib
import itertools
import json
from collections import defaultdict

from _common import RESULTS, ROOT
from shipset.normalize import iso6346_valid


def main() -> None:
    data = json.loads((ROOT / "data" / "jnch-3383103.json").read_text(encoding="utf-8"))
    claims = defaultdict(list)  # container -> [(source, role, seal)]
    for rec in data["records"]:
        for container, seal in (rec.get("seals") or {}).items():
            claims[container].append((rec["id"], "declared", seal))
        for container, seal in (rec.get("observed_seals") or {}).items():
            claims[container].append((rec["id"], "observed", seal))
    table, seals = {}, set()
    for container, rows in claims.items():
        declared = {s for _, r, s in rows if r == "declared"}
        observed = defaultdict(list)
        for src, role, seal in rows:
            seals.add(seal)
            if role == "observed":
                observed[seal].append(src)
        if len(observed) > 1:
            status = "observed_sources_conflict"
        elif declared and set(observed) != declared:
            status = "observed_differs_from_declared_corroborated" if len(
                next(iter(observed.values()))) > 1 else "observed_differs_from_declared"
        else:
            status = "agree"
        table[container] = {"iso6346_valid": iso6346_valid(container), "declared": sorted(declared),
                            "observed": {k: v for k, v in observed.items()}, "status": status}
    pairs = []
    for a, b in itertools.combinations(sorted(seals), 2):
        pairs.append({"a": a, "b": b, "hamming": sum(x != y for x, y in zip(a, b)),
                      "similarity_ratio": round(difflib.SequenceMatcher(None, a, b).ratio(), 3)})
    out = {
        "containers": table,
        "seal_pairs": pairs,
        "fuzzy_threshold_0.9_would_merge": [p for p in pairs if p["similarity_ratio"] >= 0.9],
        "weight_basis_note": {
            "bl_gross_per_container_kg": 26532, "bl_total_gross_kg": 53064,
            "terminal_follow_up_cont_wt_kg": 30820,
            "difference_kg": 30820 - 26532,
            "reading": "The B/L gross weight and the terminal container weight are different "
                       "quantities (cargo gross vs weighed container). The difference is not a "
                       "discrepancy until the basis of each figure is known.",
        },
    }
    (RESULTS / "jnch_check.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1)[:3500])


if __name__ == "__main__":
    main()
