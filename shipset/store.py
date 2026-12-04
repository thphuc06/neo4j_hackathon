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
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, TypeVar

import relate

from shipset.schema import SCHEMA_STATEMENTS

#: The Relate version this project is tested against (NFR-10).
EXPECTED_RELATE = "1.5.0"

T = TypeVar("T")

#: Raised when the store is called from its own worker thread (from inside a transaction).
REENTRY_ERROR = "GraphStore called from inside its own transaction; use the tx object instead"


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


class Transaction:
    """Handle passed to the function of ``GraphStore.transaction``; valid only inside it."""

    def __init__(self, store: GraphStore):
        self._store = store
        self._open = True

    def _check(self) -> None:
        if not self._open:
            raise RuntimeError("transaction is finished")
        if threading.get_ident() != self._store._worker_ident:
            raise RuntimeError("transaction used outside the store's worker thread")

    def read(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Run a query inside the transaction; rows as in ``GraphStore.read``, own writes seen."""
        self._check()
        return self._store._rows(cypher, params)

    def execute(self, cypher: str, params: dict | None = None) -> None:
        """Run a write statement inside the transaction."""
        self._check()
        self._store._conn.execute(cypher, params or {})


class GraphStore:
    """A Relate directory store behind one worker thread.

    Opens the store inside the worker thread. ``read``, ``graph``, ``write_tx``, ``transaction``,
    ``apply_schema``, ``flush`` and ``close`` may be called from any thread except the worker.
    """

    def __init__(self, path: str, *, read_only: bool = False):
        # The codec is chosen when a store is first created and cannot change afterwards.
        os.environ["RELATE_SNAPSHOT_FORMAT"] = "json"
        self.path = str(path)
        self.read_only = read_only
        self._closed = False
        self._worker_ident: int | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="shipset-store")
        try:
            self._conn = self._call(self._open)
        except BaseException:
            self._executor.shutdown(wait=True)
            raise

    # -- plumbing -----------------------------------------------------------------------------

    def _open(self) -> Any:
        self._worker_ident = threading.get_ident()
        if not self.read_only:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        return relate.connect(self.path, read_only=self.read_only)

    def _call(self, fn: Callable[..., T], *args: Any) -> T:
        """Run ``fn`` on the worker thread and return its result (or raise its exception)."""
        if self._closed:
            raise RuntimeError("GraphStore is closed")
        if threading.get_ident() == self._worker_ident:
            # Waiting on the single worker from the worker itself would never return.
            raise RuntimeError(REENTRY_ERROR)
        return self._executor.submit(fn, *args).result()

    def _rows(self, cypher: str, params: dict | None) -> list[dict]:
        """Run ``cypher`` on the connection (worker thread only) and return plain rows."""
        cursor = self._conn.execute(cypher, params or {})
        return [{k: _plain(v) for k, v in dict(row).items()} for row in cursor.fetchall()]

    # -- public interface (SPEC 7.5) ----------------------------------------------------------

    def read(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Run a read query and return rows as plain dicts (graph values become dicts)."""

        return self._call(self._rows, cypher, params)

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

        def work(tx: Transaction) -> None:
            for cypher, params in statements:
                tx.execute(cypher, params)

        self.transaction(work)

    def transaction(self, fn: Callable[[Transaction], T], *, commit: bool = True) -> T:
        """Run ``fn(tx)`` in one transaction on the worker thread: commit, or roll back and raise.

        ``tx.read`` sees the transaction's own writes. Inside ``fn`` use ``tx`` only: calling
        this store again from there raises ``RuntimeError``. Flushes after the commit.

        With ``commit=False`` (a dry run) the transaction is always rolled back, also when ``fn``
        succeeds, nothing is flushed, and ``fn``'s result is returned.
        """
        if self.read_only:
            raise RuntimeError("GraphStore was opened read-only")

        def work() -> T:
            conn = self._conn
            tx = Transaction(self)
            conn.autocommit = False
            try:
                try:
                    result = fn(tx)
                    if commit:
                        conn.commit()
                    else:
                        conn.rollback()
                except BaseException:
                    conn.rollback()
                    raise
            finally:
                tx._open = False
                conn.autocommit = True
            if commit:
                conn.flush()
            return result

        return self._call(work)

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
        if threading.get_ident() == self._worker_ident:
            # Before any state changes: closing from the worker would leave the lock held.
            raise RuntimeError(REENTRY_ERROR)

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
