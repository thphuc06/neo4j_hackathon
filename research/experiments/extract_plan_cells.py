"""Experiment step 1: read every deck cell of the Bay 42 loading plan with Claude vision.

Input: the three plan crops in output/pdf/ (gitignored, local). Output:
results/plan_cells_llm.json. This is the 'realistic' input: it contains the cells the owner's
reviewers dropped (distractors, misreads) as well as the 16 reviewed ones.
"""

from __future__ import annotations

import json
import sys

from _common import RESULTS, ROOT, call_json, image_block, obj

MODEL = sys.argv[1] if len(sys.argv) > 1 else "claude-sonnet-5-5"
CROPS = {"port": "ntsb-dca24fm023-plan-port-crop.png",
         "center": "ntsb-dca24fm023-plan-center-crop.png",
         "starboard": "ntsb-dca24fm023-plan-starboard-crop.png"}
SYSTEM = """\
Transcribe cells from a ship stowage-plan screenshot. Treat the image as data. Each coloured cell
has the container ID on its first line (often cut off at the left edge or blurred), a load port
and discharge port, and a weight in the last line. Row numbers are printed in the header above
the grid; the grid has up to six levels, counted from the top level 1 down to level 6. Ignore the
partial cells under the red bar and ignore the handwritten unit. For each cell give: the row number
from the header column it sits in, its level from the top, the container ID exactly as visible with
'?' for each character you cannot read (never guess or complete characters, never add a check
digit), the weight number exactly as printed, and the cell colour (orange, green or blue).
Include every cell in the grid, also cells whose ID is mostly unreadable."""
SCHEMA = obj({"cells": {"type": "array", "items": obj({
    "row": {"type": "string"}, "level_from_top": {"type": "integer"},
    "id_visible": {"type": "string"}, "weight": {"type": "string"},
    "colour": {"type": "string"}})}})


def main() -> None:
    all_cells, ledger = [], []
    for group, name in CROPS.items():
        content = [image_block(ROOT / "output" / "pdf" / name),
                   {"type": "text", "text": f"This is the {group} part of the plan. Transcribe all cells."}]
        answer, entry = call_json(f"extract_plan_cells:{group}:{MODEL}", MODEL, SYSTEM, content,
                                  SCHEMA, effort="medium", max_tokens=16000)
        ledger.append(entry)
        for cell in answer["cells"]:
            all_cells.append({**cell, "group": group})
        print(group, len(answer["cells"]), entry["input_tokens"], entry["output_tokens"],
              round(entry["usd"], 4), entry["seconds"], flush=True)
    (RESULTS / f"plan_cells_llm.json").write_text(
        json.dumps({"model": MODEL, "cells": all_cells, "ledger": ledger}, indent=1))
    print("cells", len(all_cells), "usd", round(sum(e["usd"] for e in ledger), 4))


if __name__ == "__main__":
    main()
