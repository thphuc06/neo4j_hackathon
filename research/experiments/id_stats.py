"""ISO 6346 check-digit behaviour and tail-collision statistics on the real B/L numbers.

Run: .venv/Scripts/python research/experiments/id_stats.py   (writes results/id_stats.json)
"""

from __future__ import annotations

import itertools
import json
import string

from _common import RESULTS, bl_rows
from resolve import id_compare, id_tier, parse_stub
from shipset.normalize import iso6346_check_digit, iso6346_valid


def main() -> None:
    numbers = [r["container_id"] for r in bl_rows()]
    out = {"bl_rows": len(numbers), "bl_valid_check_digit": sum(iso6346_valid(n) for n in numbers)}

    # single-character digit substitutions in serial + check digit (positions 4..10)
    total = undetected = 0
    for n in numbers:
        for pos in range(4, 11):
            for d in string.digits:
                if d == n[pos]:
                    continue
                total += 1
                undetected += iso6346_valid(n[:pos] + d + n[pos + 1:])
    out["single_digit_substitution"] = {"tested": total, "still_valid": undetected}

    total = undetected = 0
    for n in numbers:
        for pos in range(4, 10):  # adjacent transpositions inside serial + check digit
            if n[pos] == n[pos + 1]:
                continue
            swapped = n[:pos] + n[pos + 1] + n[pos] + n[pos + 2:]
            total += 1
            undetected += iso6346_valid(swapped)
    out["adjacent_transposition"] = {"tested": total, "still_valid": undetected}

    # how many valid full numbers does a stub allow when no B/L list limits the answer?
    out["valid_numbers_per_stub"] = {
        "9_chars_first_letter_and_check_digit_missing": 26,
        "10_chars_check_digit_missing": 1,
        "note": "A 9-char stub fits one valid number for every possible first owner letter: the "
                "check digit can always be recomputed, so it cannot choose between them.",
    }
    # check: owner letter alternatives for one stub really all produce a valid number
    stub = "CNU793644"
    fits = [f"{L}{stub}{iso6346_check_digit(L + stub)}" for L in string.ascii_uppercase]
    out["example_stub_CNU793644_valid_completions"] = len(set(fits))

    # tail collisions inside the B/L (characters 2-10)
    tails = [n[1:10] for n in numbers]
    dists = sorted(sum(a != b for a, b in zip(x, y)) for x, y in itertools.combinations(tails, 2))
    out["bl_tail_pairwise_mismatches"] = {"pairs": len(dists), "min": dists[0],
                                          "pairs_le_2": sum(d <= 2 for d in dists),
                                          "pairs_le_3": sum(d <= 3 for d in dists)}

    # false-candidate rate of ID-only matching, on the cells read from the plan
    det = json.loads((RESULTS / "deterministic.json").read_text())
    truth_cells = {f"{x['row']}/{x['level_from_top']}" for x in json.loads(
        (RESULTS.parent / "ground_truth.json").read_text())["cohort_cells"]}
    best = {"none_cells": 0, "le0": 0, "le1": 0, "le2": 0, "le3": 0}
    for c in det["cells_F"]:
        if c["pos"] in truth_cells:
            continue
        form, stub = parse_stub(c["stub"])
        if not form:
            continue
        best["none_cells"] += 1
        m = min(id_compare(form, stub, n)[0] for n in numbers)
        for k, lim in (("le0", 0), ("le1", 1), ("le2", 2), ("le3", 3)):
            best[k] += m <= lim
    out["non_cohort_cells_vs_bl_best_id_mismatch"] = best
    (RESULTS / "id_stats.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
