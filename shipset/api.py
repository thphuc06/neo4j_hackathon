"""HTTP JSON API and static web page (SPEC 7.8, 7.9)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from shipset.store import EXPECTED_RELATE, GraphStore, engine_version, engine_version_warning

log = logging.getLogger("shipset.api")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
NOT_IMPLEMENTED = "not implemented yet (see docs/PLAN.md)"

SHIPMENTS_QUERY = """
MATCH (s:Shipment)
OPTIONAL MATCH (s)-[:HAS_DOC]->(d:Document)
WITH s, count(d) AS documents
OPTIONAL MATCH (f:Finding) WHERE f.status = 'open' AND f.key STARTS WITH s.key + '/'
RETURN s.ref AS ref, documents, count(f) AS open_findings
ORDER BY ref
"""

# Shipment, its documents, their values and the lineage between values (SPEC 7.8).
# {value_filter} restricts values to current ones unless ?history=1.
SHIPMENT_GRAPH_QUERY = """
MATCH (s:Shipment {{key: $ref}})
OPTIONAL MATCH (s)-[h:HAS_DOC]->(d:Document)
OPTIONAL MATCH p = (d)-[:STATES]->(v:Value {value_filter})
OPTIONAL MATCH q = (v)-[:DERIVED_FROM]->(u:Value {value_filter})
RETURN s, h, d, p, q
"""


def _not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail=NOT_IMPLEMENTED)


def create_app(store_path: str | Path) -> FastAPI:
    """Create the app. One ``GraphStore`` is opened at startup and closed at shutdown."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        warning = engine_version_warning()
        if warning:
            log.warning(warning)
        app.state.store = GraphStore(str(store_path))
        try:
            yield
        finally:
            app.state.store.close()

    app = FastAPI(title="Shipset", version="0.1.0", lifespan=lifespan)

    def store_of(request: Request) -> GraphStore:
        return request.app.state.store

    @app.get("/api/health")
    def health(request: Request) -> dict:
        store = store_of(request)
        nodes = store.read("MATCH (n) RETURN count(n) AS n")[0]["n"]
        relationships = store.read("MATCH ()-[r]->() RETURN count(r) AS n")[0]["n"]
        return {
            "status": "ok",
            "engine_version": engine_version(),
            "expected_engine_version": EXPECTED_RELATE,
            "nodes": nodes,
            "relationships": relationships,
        }

    @app.get("/api/shipments")
    def shipments(request: Request) -> list[dict]:
        return store_of(request).read(SHIPMENTS_QUERY)

    @app.get("/api/shipments/{ref}/graph")
    def shipment_graph(ref: str, request: Request, history: bool = False) -> dict:
        store = store_of(request)
        if not store.read("MATCH (s:Shipment {key: $ref}) RETURN s.key AS key", {"ref": ref}):
            raise HTTPException(status_code=404, detail=f"unknown shipment {ref}")
        value_filter = "" if history else "{current: true}"
        return store.graph(SHIPMENT_GRAPH_QUERY.format(value_filter=value_filter), {"ref": ref})

    # --- Phase 2+ endpoints (SPEC 7.8): reserved, answer 501 for now --------------------------

    @app.get("/api/shipments/{ref}/findings")
    def findings(ref: str) -> None:
        raise _not_implemented()

    @app.post("/api/shipments/{ref}/changes")
    def changes(ref: str) -> None:
        raise _not_implemented()

    @app.post("/api/shipments/{ref}/corrections")
    def corrections(ref: str) -> None:
        raise _not_implemented()

    @app.get("/api/search")
    def search(q: str = "") -> None:
        raise _not_implemented()

    @app.post("/api/reset")
    def reset() -> None:
        raise _not_implemented()

    @app.get("/api/queries")
    def queries() -> None:
        raise _not_implemented()

    # Static page last so it never shadows /api routes.
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return app
