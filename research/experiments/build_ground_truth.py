"""Hand-built ground truth for the President Eisenhower Bay 42 plan cells.

Everything here was read by a person from the documents in output/pdf/ (draft B/L, Bay 42 plan,
NTSB MIR-25-06 Figure 6 and Table 1). The label of a plan cell is decided by position, not by the
text a model read from the cell, so extraction misreads cannot leak into the labels.

Run: .venv\\Scripts\\python research\\experiments\\build_ground_truth.py
Writes: ground_truth.json (labels + evidence) and fig6_actual_vgm.json (Figure 6 transcription).
"""

from __future__ import annotations

import json

from _common import HERE, bl_rows, reviewed_plan_rows

TIERS = [92, 90, 88, 86, 84, 82]  # plan level 1..6 from the top = Figure 6 tier labels

# Figure 6 (NTSB MIR-25-06 p.9), metric tonnes, as printed in each cell. Port rows 16..06 have a
# value in every cell. Starboard rows 05..15 show a value only in the dashed cells (the 39
# mis-entered containers) and in the three bottom cells of rows 05, 07, 09.
FIG6_PORT = {  # tier -> values for rows 16, 14, 12, 10, 08, 06
    92: [3.7, 28.1, 28.3, 28.1, 27.6, 3.9],
    90: [25.1, 26.0, 27.0, 26.0, 25.8, 26.7],
    88: [10.9, 20.7, 19.5, 21.5, 21.4, 22.2],
    86: [15.7, 23.0, 23.9, 23.7, 23.7, 23.7],
    84: [23.9, 19.6, 23.6, 23.4, 23.9, 23.8],
    82: [23.5, 28.6, 23.9, 23.2, 23.6, 25.0],
}
PORT_ROWS = [16, 14, 12, 10, 8, 6]
FIG6_STBD = {  # (row, tier) -> value, dashed (mis-entered cohort) cells plus bottom row cells
    (7, 92): 28.3, (9, 92): 25.9, (11, 92): 25.8,
    (5, 90): 28.1, (7, 90): 28.3, (9, 90): 27.1, (11, 90): 25.9, (13, 90): 27.0, (15, 90): 27.0,
    (15, 88): 28.6,
    (5, 82): 23.6, (7, 82): 23.6, (9, 82): 23.8,
}
# Cells outlined with a dashed line in Figure 6 = the 20 deck containers of the 39 (MIR p.8, p.10).
DASHED = {(r, t) for r in (14, 12, 10, 8) for t in (92,)} | {(r, 90) for r in PORT_ROWS}
DASHED |= {(7, 92), (9, 92), (11, 92)} | {(r, 90) for r in (5, 7, 9, 11, 13, 15)} | {(15, 88)}

# (row, level_from_top) -> (B/L container, stub as a person reads it with ? for unreadable,
#                           label, grade, note)
CELLS = {
    (16, 2): ("APZU4789180", "PZU478918", "match", "two_channels",
              "Stub unique in B/L; Figure 6 row 16 tier 90 = 25.1 vs B/L 25,138 kg."),
    (14, 1): ("TCNU7936445", "CNU793644", "unresolvable", "conflict",
              "Stub unique in B/L, but Figure 6 row 14 tier 92 = 28.1 t vs B/L 26,590 kg. No B/L "
              "row weighs 26.5 t at a deck position in Figure 6, and row 14 total (Table 1, 146.2 t) "
              "fits Figure 6 values (146.0 t), not the B/L weights (145.5 t). Sources cannot settle."),
    (14, 2): ("CMAU4708219", "MAU470821", "unresolvable", "conflict",
              "Stub unique in B/L, but Figure 6 row 14 tier 90 = 26.0 t vs B/L 27,052 kg."),
    (12, 1): ("APHU7035710", "PHU703571", "match", "two_channels",
              "Figure 6 row 12 tier 92 = 28.3 vs B/L 28,395 kg."),
    (12, 2): ("BEAU4025684", "EAU402568", "match", "two_channels",
              "Figure 6 row 12 tier 90 = 27.0 vs B/L 27,070 kg."),
    (10, 1): ("MAGU5727701", "AGU57277?", "match", "two_channels_digit_unread",
              "Last digit unreadable; only MAGU5727701 fits; Figure 6 row 10 tier 92 = 28.1 vs "
              "28,195 kg."),
    (10, 2): ("MAGU5437620", "AGU543762", "match", "two_channels",
              "Figure 6 row 10 tier 90 = 26.0 vs B/L 26,054 kg."),
    (8, 1): ("GESU6768428", "ESU67?842", "match", "two_channels_digit_unread",
             "Owner note: ambiguous serial digit. Only GESU6768428 fits; Figure 6 row 8 tier 92 = "
             "27.6 vs 27,615 kg."),
    (8, 2): ("TRLU7434006", "RLU743400", "match", "two_channels",
             "Figure 6 row 8 tier 90 = 25.8 vs B/L 25,855 kg."),
    (6, 2): ("TGHU9816420", "GHU9?1642", "match", "two_channels_digit_unread",
             "One digit unclear; only TGHU9816420 fits; Figure 6 row 6 tier 90 = 26.7 vs 26,735 kg."),
    (7, 1): ("CAAU6349299", "AAU634929", "match", "two_channels",
             "Figure 6 row 7 tier 92 = 28.3 vs B/L 28,395 kg."),
    (9, 1): ("CMAU8549835", "MAU854983", "match", "two_channels",
             "Figure 6 row 9 tier 92 = 25.9 vs B/L 25,946 kg."),
    (11, 1): ("TCNU4017394", "CNU401739", "match", "two_channels",
              "Figure 6 row 11 tier 92 = 25.8 vs B/L 25,800 kg."),
    (5, 2): ("APHU7029208", "PHU702920", "match", "two_channels",
             "Figure 6 row 5 tier 90 = 28.1 vs B/L 28,141 kg."),
    (7, 2): ("CMAU5522147", "MAU552214", "match", "two_channels",
             "Figure 6 row 7 tier 90 = 28.3 vs B/L 28,291 kg."),
    (9, 2): ("BEAU4672910", "EAU467291", "match", "two_channels",
             "Figure 6 row 9 tier 90 = 27.1 vs B/L 27,107 kg."),
    (11, 2): ("CMAU4832615", "MAU483261", "match", "two_channels",
              "Figure 6 row 11 tier 90 = 25.9 vs B/L 25,955 kg; plan cell 5.8 t."),
    (13, 2): ("SEGU6201892", "EGU620189", "match", "two_channels",
              "Figure 6 row 13 tier 90 = 27.0 vs B/L 27,052 kg."),
    (15, 2): ("TRHU8690004", "RHU869000", "match", "two_channels",
              "Figure 6 row 15 tier 90 = 27.0 vs B/L 27,043 kg."),
    (15, 3): ("FCIU9009014", "CIU90090?", "match", "two_channels_digit_unread",
              "Last digit unreadable; only FCIU9009014 fits; Figure 6 row 15 tier 88 = 28.6 vs "
              "28,649 kg."),
}


def fig6_value(row: int, tier: int):
    """Figure 6 actual VGM at a position, or None when the figure prints no value there."""
    if row in PORT_ROWS:
        return FIG6_PORT[tier][PORT_ROWS.index(row)]
    return FIG6_STBD.get((row, tier))


def main() -> None:
    bl = {r["container_id"]: r for r in bl_rows()}
    reviewed = {r["container_id"] for r in reviewed_plan_rows()}
    labels = []
    for (row, level), (container, stub, label, grade, note) in CELLS.items():
        tier = TIERS[level - 1]
        kg = float(bl[container]["raw_amount"])
        fig = fig6_value(row, tier)
        assert (row, tier) in DASHED, (row, tier)
        diff = None if fig is None else round(kg / 1000 - fig, 3)
        if label == "match":
            assert diff is not None and abs(diff) <= 0.10, (container, diff)
        else:
            assert abs(diff) > 0.5, (container, diff)
        labels.append({
            "row": row, "level_from_top": level, "tier": tier, "label": label, "grade": grade,
            "bl_container": container, "bl_page": bl[container]["page"], "bl_kg": kg,
            "stub_human_reading": stub, "stub_in_reviewed_json": stub in reviewed,
            "fig6_actual_vgm_t": fig, "bl_minus_fig6_t": diff, "evidence": note,
        })
    assert len(labels) == 20 and len(DASHED) == 20
    truth = {
        "case": "NTSB DCA24FM023 / MIR-25-06, President Eisenhower, bay 42 deck",
        "method": "Positions in the Bay 42 plan crops are matched to Figure 6 by row and tier. "
                  "A cell is a cohort cell (a row of the 39-container B/L) only if Figure 6 "
                  "outlines it with a dashed line. Labels: match = stub fits exactly one B/L row "
                  "and Figure 6 weight at the position agrees with that row within 0.1 t; "
                  "unresolvable = stub fits one row but Figure 6 contradicts the weight; none = "
                  "cell is not dashed in Figure 6, so it is not a row of this B/L.",
        "tolerance_t": 0.10,
        "cohort_cells": labels,
        "everything_else": "none",
        "counts": {"match": sum(1 for x in labels if x["label"] == "match"),
                   "unresolvable": sum(1 for x in labels if x["label"] == "unresolvable"),
                   "of_which_digit_unread": sum(1 for x in labels if x["grade"].endswith("unread"))},
        "caveats": [
            "Labels for 'match' use Figure 6, the same channel the deterministic variant uses, so "
            "that variant is partly graded against its own evidence. The experiment therefore "
            "measures safe behaviour (no wrong links, correct deferral) and cost, not discovery.",
            "The 4 digit_unread labels are 'match' because only one B/L row fits any reading of "
            "the cell; scoring also reports them as unresolvable (sensitivity).",
            "Figure 6 was transcribed by hand from the crop; Table 1 row 12 total (151.2 t) does "
            "not equal the sum of Figure 6 row 12 (146.2 t), so Figure 6 or Table 1 contains a "
            "typo somewhere.",
        ],
    }
    (HERE / "ground_truth.json").write_text(json.dumps(truth, indent=1))
    fig = {"unit": "metric tonnes", "source": "NTSB MIR-25-06 p.9 Figure 6", "tiers": TIERS,
           "port": {str(t): dict(zip(PORT_ROWS, v)) for t, v in FIG6_PORT.items()},
           "starboard_values": {f"{r}/{t}": v for (r, t), v in sorted(FIG6_STBD.items())},
           "dashed": sorted(f"{r}/{t}" for r, t in DASHED)}
    (HERE / "fig6_actual_vgm.json").write_text(json.dumps(fig, indent=1))
    print("ground truth ok", truth["counts"])


if __name__ == "__main__":
    main()
