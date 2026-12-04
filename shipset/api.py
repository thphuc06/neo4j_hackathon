"""HTTP JSON API and static web page (SPEC 7.8, 7.9)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from dataclasses import asdict
from http import HTTPStatus
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from shipset.change import ChangeResult, CorrectionResult, apply_corrections, receive_change
from shipset.checks import QUERIES, run_checks
from shipset.cli import COUNT_NODES, fixtures_path, persist_all_findings, rebuild_store
from shipset.ingest import ingest_fixtures
from shipset.models import CHECK_NAMES, FINDING_OPEN, Finding
from shipset.parse import parse_with_warnings
from shipset.search import SEARCH_VALUES, search_values
from shipset.store import EXPECTED_RELATE, GraphStore, engine_version, engine_version_warning
from shipset.views import FINDING_PATHS, SHIPMENT_GRAPH, shipment_view

log = logging.getLogger("shipset.api")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
FIXTURES_DIR = fixtures_path()
COUNT_RELATIONSHIPS = "MATCH ()-[r]->() RETURN count(r) AS n"

SHIPMENTS_QUERY = """
MATCH (s:Shipment)
OPTIONAL MATCH (s)-[:HAS_DOC]->(d:Document)
WITH s, count(d) AS documents
OPTIONAL MATCH (f:Finding) WHERE f.status = $open AND f.key STARTS WITH s.key + '/'
RETURN s.ref AS ref, documents, count(f) AS open_findings
ORDER BY ref
"""

SHIPMENT_EXISTS = "MATCH (s:Shipment {key: $ref}) RETURN s.key AS key"


def _error_response(status: int, detail: str, headers=None) -> JSONResponse:
    return JSONResponse(
        {"error": HTTPStatus(status).name.lower(), "detail": detail},
        status_code=status,
        headers=headers,
    )


def _require_shipment(store: GraphStore, ref: str) -> None:
    if not store.read(SHIPMENT_EXISTS, {"ref": ref}):
        raise HTTPException(status_code=404, detail=f"Unknown shipment {ref}.")


def _finding_json(finding: Finding) -> dict:
    return {
        **asdict(finding),
        "check_name": CHECK_NAMES[finding.check],
        "cypher": QUERIES[finding.check],
    }


def _change_details(result: ChangeResult | CorrectionResult) -> dict:
    return {
        "shipment_ref": result.shipment_ref,
        "change_key": result.change_key,
        "message": result.message,
        "noop": result.noop,
        "fields": [
            {"document_type": doc, "field": field, "old": old, "new": new}
            for doc, field, old, new in result.fields
        ],
        "lines": [{"document_type": doc, "no": no} for doc, no in result.lines],
        "findings": [_finding_json(finding) for finding in result.findings],
    }


def _install_store(target: Path, replacement: Path, backup: Path) -> GraphStore:
    with ExitStack() as rollback:
        target.rename(backup)
        rollback.callback(backup.rename, target)
        replacement.rename(target)
        rollback.callback(target.rename, replacement)
        store = GraphStore(str(target))
        rollback.pop_all()
        return store


def _reset_store(app: FastAPI, store_path: Path) -> None:
    target = store_path.parent.resolve() / store_path.name
    if not target.is_dir() or target.resolve() != target:
        raise ValueError("Reset requires a directory store that is not a link.")

    # Stage beside the live store so renames stay on the same filesystem. Keep the old
    # directory until the replacement opens, and open only one writable connection at a time.
    with TemporaryDirectory(prefix=".shipset-reset-", dir=target.parent) as scratch:
        stage = Path(scratch)
        try:
            app.state.store.close()
            replacement = rebuild_store(stage)
            with GraphStore(str(replacement)) as store:
                ingest_fixtures(store, FIXTURES_DIR)
                persist_all_findings(store)
                store.flush()
            app.state.store = _install_store(target, replacement, stage / "previous")
        except Exception:
            app.state.store = GraphStore(str(target))
            raise


def create_app(store_path: str | Path) -> FastAPI:
    """Create the app. One ``GraphStore`` is opened at startup and closed at shutdown."""

    async def serialize_store_requests(request: Request) -> AsyncIterator[None]:
        # Hold the lock across each request, including its reads before a write. Awaiting it
        # here leaves worker threads free for whichever synchronous handler owns it.
        async with request.app.state.store_lock:
            yield

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        warning = engine_version_warning()
        if warning:
            log.warning(warning)
        app.state.store_lock = asyncio.Lock()
        app.state.store = GraphStore(str(store_path))
        try:
            yield
        finally:
            app.state.store.close()

    app = FastAPI(
        title="Shipset",
        version="0.1.0",
        lifespan=lifespan,
        dependencies=[Depends(serialize_store_requests)],
        docs_url=None,
        redoc_url=None,
    )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error_response(exc.status_code, exc.detail, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(400, "Invalid request body or query parameters.")

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception) -> JSONResponse:
        log.error("Shipset request failed", exc_info=exc)
        return _error_response(500, "Shipset could not complete the request.")

    def store_of(request: Request) -> GraphStore:
        return request.app.state.store

    @app.get("/api/health")
    def health(request: Request) -> dict:
        store = store_of(request)
        nodes = store.read(COUNT_NODES)[0]["n"]
        relationships = store.read(COUNT_RELATIONSHIPS)[0]["n"]
        return {
            "status": "ok",
            "engine_version": engine_version(),
            "expected_engine_version": EXPECTED_RELATE,
            "nodes": nodes,
            "relationships": relationships,
        }

    @app.get("/api/shipments")
    def shipments(request: Request) -> list[dict]:
        return store_of(request).read(SHIPMENTS_QUERY, {"open": FINDING_OPEN})

    @app.get("/api/shipments/{ref}/graph")
    def shipment_graph(ref: str, request: Request, history: bool = False) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        return shipment_view(store, ref, history=history)

    @app.get("/api/shipments/{ref}/findings")
    def findings(ref: str, request: Request) -> list[dict]:
        store = store_of(request)
        _require_shipment(store, ref)
        return [_finding_json(finding) for finding in run_checks(store, ref)]

    @app.get("/api/shipments/{ref}/scenario")
    def scenario(ref: str, request: Request) -> dict:
        _require_shipment(store_of(request), ref)
        for path in sorted((FIXTURES_DIR / "changes").glob("*.txt")):
            shipment, _, document_type = path.stem.partition(".")
            if shipment == ref:
                return {"type": document_type, "text": path.read_text(encoding="utf-8-sig")}
        raise HTTPException(status_code=404, detail=f"No scenario change for {ref}.")

    @app.post("/api/shipments/{ref}/changes")
    def changes(
        ref: str,
        request: Request,
        document_type: Annotated[str, Body(alias="type", strict=True)],
        text: Annotated[str, Body(strict=True)],
    ) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        try:
            document, _ = parse_with_warnings(text, ref)
            if document.type != document_type:
                raise ValueError(f"Document has type {document.type}, expected {document_type}.")
            if len({line.no for line in document.lines}) != len(document.lines):
                raise ValueError("Document contains duplicate line numbers.")
            result = receive_change(store, ref, text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            **_change_details(result),
            "document_type": result.document_type,
            "summary": result.summary,
            "new_findings": [_finding_json(finding) for finding in result.new_findings],
        }

    @app.post("/api/shipments/{ref}/corrections")
    def corrections(ref: str, request: Request) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        result = apply_corrections(store, ref)
        return {
            **_change_details(result),
            "skipped": [
                {"document_type": doc, "field": field, "message": message}
                for doc, field, message in result.skipped
            ],
            "resolved": [_finding_json(finding) for finding in result.resolved],
        }

    @app.get("/api/search")
    def search(request: Request, q: str = "") -> list[dict]:
        return [
            {"document": hit["key"].rsplit("/", 1)[0], "field": hit["field"], "raw": hit["raw"]}
            for hit in search_values(store_of(request), q)
            if hit["current"]
        ]

    @app.post("/api/reset")
    def reset(request: Request) -> dict:
        _reset_store(request.app, Path(store_path))
        return {"status": "ok"}

    @app.get("/api/queries")
    def queries() -> dict[str, str]:
        return {
            **QUERIES,
            "shipments": SHIPMENTS_QUERY,
            "graph": SHIPMENT_GRAPH,
            "finding_paths": FINDING_PATHS,
            "search": SEARCH_VALUES,
        }

    @app.api_route(
        "/api/{path:path}",
        methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"],
        include_in_schema=False,
    )
    def unknown_api_route(path: str) -> None:
        raise HTTPException(status_code=404, detail="Unknown API route.")

    # Static page last so it never shadows /api routes.
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return app
