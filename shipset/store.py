"""``GraphStore``: the only place that talks to Relate (SPEC 7.2, 7.5).

Facts this module relies on (SPEC section 3, verified on Relate 1.5.0):

* A connection may only be used on the thread that opened it, so one worker thread owns the
  connection and every call is marshalled to it.
* ``RELATE_SNAPSHOT_FORMAT=json`` must be set before a store is first created; the codec is
  fixed at creation.
* Transactions use ``autocommit = False`` with ``commit()`` / ``rollback()``.
* ``graph.json`` is only rewritten at a checkpoint; ``flush()`` forces one.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, TypeVar

import relate

from shipset.schema import SCHEMA_STATEMENTS

#: The Relate version this project is tested against (NFR-10).
EXPECTED_RELATE = "1.5.0"

T = TypeVar("T")


def engine_version() -> str | None:
    """Return ``relate.__version__`` if the package exposes it, otherwise ``None``."""
    return getattr(relate, "__version__", None)


def engine_version_warning() -> str | None:
    """Return a warning sentence when the engine differs from ``EXPECTED_RELATE``, else ``None``."""
    found = engine_version()
    if found == EXPECTED_RELATE:
        return None
    return (
        f"Shipset is tested with Relate {EXPECTED_RELATE}, but found "
        f"{found if found is not None else 'an unknown version'}."
    )


def _plain(value: Any) -> Any:
    """Turn Relate nodes and relationships in a result row into plain JSON-friendly values."""
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if hasattr(value, "element_id"):
        if hasattr(value, "labels"):
            return {
                "id": value.element_id,
                "labels": list(value.labels),
                "props": dict(value.properties),
            }
        return {
            "id": value.element_id,
            "type": value.type,
            "source": value.start_node_element_id,
            "target": value.end_node_element_id,
            "props": dict(value.properties),
        }
    return value


class GraphStore:
    """A Relate directory store behind one worker thread.

    Opens the store inside the worker thread. ``read``, ``graph``, ``write_tx``,
    ``apply_schema``, ``flush`` and ``close`` may be called from any thread.
    """

    def __init__(self, path: str, *, read_only: bool = False):
        # The codec is chosen when a store is first created and cannot change afterwards.
        os.environ["RELATE_SNAPSHOT_FORMAT"] = "json"
        self.path = str(path)
        self.read_only = read_only
        self._closed = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="shipset-store")
        try:
            self._conn = self._call(self._open)
        except BaseException:
            self._executor.shutdown(wait=True)
            raise

    # -- plumbing -----------------------------------------------------------------------------

    def _open(self) -> Any:
        if not self.read_only:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        return relate.connect(self.path, read_only=self.read_only)

    def _call(self, fn: Callable[..., T], *args: Any) -> T:
        """Run ``fn`` on the worker thread and return its result (or raise its exception)."""
        if self._closed:
            raise RuntimeError("GraphStore is closed")
        return self._executor.submit(fn, *args).result()

    # -- public interface (SPEC 7.5) ----------------------------------------------------------

    def read(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Run a read query and return rows as plain dicts (graph values become dicts)."""

        def work() -> list[dict]:
            cursor = self._conn.execute(cypher, params or {})
            return [{k: _plain(v) for k, v in dict(row).items()} for row in cursor.fetchall()]

        return self._call(work)

    def graph(self, cypher: str, params: dict | None = None) -> dict:
        """Run a query and return its nodes and relationships as ``{"nodes", "edges"}``."""

        def work() -> dict:
            result = self._conn.execute(cypher, params or {}).graph()
            nodes = []
            for node in result.nodes:
                props = dict(node.properties)
                labels = list(node.labels)
                nodes.append(
                    {
                        "id": node.element_id,
                        "key": props.get("key"),
                        "label": labels[0] if labels else None,
                        "props": props,
                    }
                )
            edges = [
                {
                    "id": rel.element_id,
                    "source": rel.start_node_element_id,
                    "target": rel.end_node_element_id,
                    "type": rel.type,
                    "props": dict(rel.properties),
                }
                for rel in result.relationships
            ]
            return {"nodes": nodes, "edges": edges}

        return self._call(work)

    def write_tx(self, statements: list[tuple[str, dict]]) -> None:
        """Run all statements in one transaction, then flush. All-or-nothing."""
        if self.read_only:
            raise RuntimeError("GraphStore was opened read-only")

        def work() -> None:
            conn = self._conn
            conn.autocommit = False
            try:
                try:
                    for cypher, params in statements:
                        conn.execute(cypher, params or {})
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
            finally:
                conn.autocommit = True
            conn.flush()

        self._call(work)

    def apply_schema(self) -> None:
        """Create the constraints and indexes of ``shipset.schema`` (idempotent)."""
        if self.read_only:
            raise RuntimeError("GraphStore was opened read-only")

        def work() -> None:
            for statement in SCHEMA_STATEMENTS:
                self._conn.execute(statement)
            self._conn.flush()

        self._call(work)

    def flush(self) -> None:
        """Force a checkpoint so ``graph.json`` reflects every committed change."""
        if self.read_only:
            return
        self._call(self._conn.flush)

    def close(self) -> None:
        """Flush (when writable), close the connection and stop the worker thread."""
        if self._closed:
            return

        def work() -> None:
            try:
                if not self.read_only:
                    self._conn.flush()
            finally:
                self._conn.close()

        try:
            self._call(work)
        finally:
            self._closed = True
            self._executor.shutdown(wait=True)

    # -- extras -------------------------------------------------------------------------------

    def engine_version(self) -> str | None:
        """Version of the Relate engine in use (see module-level ``engine_version``)."""
        return engine_version()

    def __enter__(self) -> GraphStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
