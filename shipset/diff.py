"""Render a read-only comparison of the Relate JSON snapshot against Git HEAD."""

from __future__ import annotations

import json
import subprocess
from difflib import unified_diff
from pathlib import Path

GRAPH_PATH = "data/store/graph.json"
HEAD_GRAPH = f"HEAD:{GRAPH_PATH}"


class DiffError(ValueError):
    """One of the snapshots could not be loaded for comparison."""


def _snapshot(content: bytes, source: str) -> tuple[list[str], list[str]]:
    try:
        graph = json.loads(content.decode("utf-8"))
        if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
            raise ValueError("Expected a graph with a node list")
        current = []
        for node in graph["nodes"]:
            if "Value" not in node["labels"]:
                continue
            props = node["properties"]
            if props["current"] is True:
                field_key = props["key"].rsplit("@", 1)[0]
                current.append(f"{field_key} = {json.dumps(props['raw'])}")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DiffError(f"cannot read {source} as a Relate JSON snapshot") from exc
    return sorted(current), json.dumps(graph, indent=2, sort_keys=True).splitlines()


def render_store_diff(root: Path) -> str:
    """Compare the working snapshot and current document values with the last commit."""
    try:
        working = (root / GRAPH_PATH).read_bytes()
    except FileNotFoundError as exc:
        raise DiffError(f"{GRAPH_PATH} not found. Run `python -m shipset build` first.") from exc
    except OSError as exc:
        raise DiffError(f"could not read {GRAPH_PATH}") from exc

    try:
        committed = subprocess.run(
            ["git", "--no-pager", "show", HEAD_GRAPH], cwd=root, check=True, capture_output=True
        ).stdout
    except subprocess.CalledProcessError as exc:
        raise DiffError(f"could not read {HEAD_GRAPH} in this Git checkout") from exc
    except OSError as exc:
        raise DiffError(f"could not run Git to read {HEAD_GRAPH}") from exc

    old_values, old_graph = _snapshot(committed, HEAD_GRAPH)
    new_values, new_graph = _snapshot(working, GRAPH_PATH)
    graph_diff = "\n".join(unified_diff(old_graph, new_graph, HEAD_GRAPH, GRAPH_PATH, lineterm=""))
    if not graph_diff:
        return f"No changes to {GRAPH_PATH} since HEAD."

    value_diff = "\n".join(
        unified_diff(
            old_values, new_values, "Current values in HEAD", "Current values in store",
            n=0, lineterm="",
        )
    )
    return f"{value_diff}\n\n{graph_diff}" if value_diff else graph_diff
