"""Situation 4: the plan header says Bay 41(aft), the NTSB docket and report say bay 42.

Runs the repository's comparison_candidates on the 16 reviewed cells twice: with the bay the
reviewers typed (42) and with the literal header text (41).

Run: .venv/Scripts/python research/experiments/bay_label_test.py
"""

from __future__ import annotations

import json

from _common import RESULTS, bl_rows, reviewed_plan_rows
from shipset.weight_evidence import _observation_rows, comparison_candidates


def run(plan_bay: str, case_bay: str) -> int:
    """Number of candidate pairs the baseline produces."""
    obs = [{**r, "source_id": "bl"} for r in bl_rows()]
    obs += [{**r, "source_id": "plan", "bay": plan_bay} for r in reviewed_plan_rows()]
    rows = _observation_rows("public:DCA24FM023", obs)
    return len(comparison_candidates(rows, case_bay))


def main() -> None:
    out = {"plan_bay_42_case_bay_42": run("42", "42"),
           "plan_bay_41_case_bay_42": run("41", "42"),
           "plan_bay_41_case_bay_41": run("41", "41")}
    (RESULTS / "bay_label_test.json").write_text(json.dumps(out, indent=1))
    print(out)


if __name__ == "__main__":
    main()
