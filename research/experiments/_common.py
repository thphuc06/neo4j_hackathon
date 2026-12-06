"""Shared helpers for the document-graph-resolution experiments (read-only use of shipset)."""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
sys.path.insert(0, str(ROOT))

# US$ per million tokens, from the claude-api skill model table cached 2026-11-03
# (Haiku 5.5 price is for prompts up to 100K tokens).
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
BUDGET_FILE = RESULTS / "spend.json"
_LOCK = threading.Lock()
HARD_CAP_USD = 3.00


def load_ntsb() -> dict:
    """The audited NTSB extraction checked into data/."""
    return json.loads((ROOT / "data" / "ntsb-dca24fm023.json").read_text(encoding="utf-8"))


def bl_rows() -> list[dict]:
    """The 39 draft B/L cargo rows."""
    return [o for o in load_ntsb()["observations"] if o["basis"] == "gross_cargo_weight"]


def reviewed_plan_rows() -> list[dict]:
    """The 16 reviewed plan cells."""
    return [o for o in load_ntsb()["observations"] if o["basis"] == "planned_vgm"]


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Dollar cost of one call."""
    pin, pout = PRICES[model]
    return (input_tokens * pin + output_tokens * pout) / 1_000_000


def spent_so_far() -> float:
    """Total recorded API spend of these experiments."""
    with _LOCK:
        if not BUDGET_FILE.exists():
            return 0.0
        return sum(r["usd"] for r in json.loads(BUDGET_FILE.read_text()))


def record_spend(label: str, model: str, usage, seconds: float) -> dict:
    """Append one call to the spend ledger and return it."""
    entry = {
        "label": label,
        "model": model,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "seconds": round(seconds, 2),
        "usd": cost_usd(model, usage.input_tokens, usage.output_tokens),
    }
    with _LOCK:
        ledger = json.loads(BUDGET_FILE.read_text()) if BUDGET_FILE.exists() else []
        ledger.append(entry)
        BUDGET_FILE.write_text(json.dumps(ledger, indent=1))
    return entry


def client():
    """Anthropic client from the environment key (never printed)."""
    import anthropic

    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY is not set in this process")
    return anthropic.Anthropic(api_key=key, timeout=180.0, max_retries=1)


def thinking_for(model: str):
    """Model-specific thinking setting verified in CLAUDE.md (via shipset.ask)."""
    from shipset.ask import thinking_for as tf

    return tf(model)


def call_json(label: str, model: str, system: str, content: list, schema: dict,
              effort: str = "low", max_tokens: int = 8000) -> tuple[dict, dict]:
    """One structured-output call; returns (parsed answer, ledger entry). Enforces the cap."""
    if spent_so_far() > HARD_CAP_USD - 0.25:
        raise SystemExit(f"stopping: spend {spent_so_far():.2f} is near the US${HARD_CAP_USD} cap")
    kwargs = {}
    think = thinking_for(model)
    if think is not None:
        kwargs["thinking"] = think
    started = time.time()
    response = client().messages.create(
        model=model, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": content}],
        output_config={"format": {"type": "json_schema", "schema": schema}, "effort": effort},
        **kwargs,
    )
    seconds = time.time() - started
    entry = record_spend(label, model, response.usage, seconds)
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    return json.loads(text), {**entry, "stop_reason": response.stop_reason}


def image_block(path: Path) -> dict:
    """A base64 PNG content block."""
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}


def obj(properties: dict) -> dict:
    """Strict JSON-schema object (all keys required, no extras)."""
    return {"type": "object", "additionalProperties": False,
            "required": list(properties), "properties": properties}
