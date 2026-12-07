"""HTTP JSON API and static web page (SPEC 7.8, 7.9)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack, asynccontextmanager
from dataclasses import asdict
from http import HTTPStatus
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Optional

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from shipset import ask_tools, evidence, insights
from shipset.change import ChangeResult, CorrectionResult, apply_corrections, receive_change
from shipset.checks import QUERIES, run_checks
from shipset.cli import COUNT_NODES, fixtures_path, persist_all_findings, rebuild_store
from shipset.ingest import ingest_fixtures
from shipset.models import CHECK_NAMES, FINDING_OPEN, Finding
from shipset.parse import parse_with_warnings
from shipset.search import SEARCH_VALUES, search_documents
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
WORKSPACE_GRAPH = "MATCH (n) OPTIONAL MATCH (n)-[r]->(target) RETURN n, r, target"

#: Phase 7 (SPEC 7.8, 7.10): the question length limit and the provider named in status JSON.
MAX_QUESTION_CHARS = 500
PROVIDER = "anthropic"
REASON_NO_EXTRA = "no_extra"
STATUS_KEYS = ("available", "reason", "model", "provider")
ASK_UNAVAILABLE = "ask_unavailable"
BAD_QUESTION = "The question must be between 1 and {limit} characters."
BAD_ASK_MODE = "Ask mode must be agent or router."
ASK_STREAM_FAILED = "Ask could not complete the request ({kind})."
UNKNOWN_TOOL = "Unknown tool {name}."


class _AskRequest(BaseModel):
    question: str = Field(strict=True)
    ref: Optional[str] = Field(default=None, strict=True)
    mode: Optional[str] = Field(default=None, strict=True)


class _SealReview(BaseModel):
    container_no: str = Field(strict=True, min_length=1, max_length=40)
    seal_no: str = Field(strict=True, min_length=1, max_length=100)
    seal_party: str = Field(default="unknown", strict=True, max_length=20)
    seal_label: Optional[str] = Field(default=None, strict=True, max_length=100)
    source_document: Optional[str] = Field(default=None, strict=True, max_length=100)
    page: int = Field(strict=True, ge=1, le=500)
    evidence: str = Field(strict=True, min_length=1, max_length=500)


class _ReferenceReview(BaseModel):
    kind: str = Field(strict=True, max_length=30)
    value: str = Field(strict=True, min_length=1, max_length=80)


class _DocumentReview(BaseModel):
    bill_of_lading: Optional[str] = Field(default=None, strict=True, max_length=60)
    references: list[_ReferenceReview] = Field(default_factory=list, max_length=20)
    case_key: Optional[str] = Field(default=None, strict=True, max_length=180)
    document_type: str = Field(strict=True, max_length=40)
    name: str = Field(strict=True, min_length=1, max_length=255)
    source_sha256: str = Field(strict=True, pattern=r"^[0-9a-f]{64}$")
    observations: list[_SealReview] = Field(min_length=1, max_length=100)


class _EvidenceQuestion(BaseModel):
    question: str = Field(strict=True, min_length=1, max_length=500)
    case_key: Optional[str] = Field(default=None, strict=True, max_length=180)


class _WeightObservationReview(BaseModel):
    container_id: str = Field(strict=True, min_length=1, max_length=40)
    basis: str = Field(strict=True, max_length=40)
    raw_amount: str = Field(strict=True, min_length=1, max_length=40)
    unit: str = Field(strict=True, min_length=1, max_length=20)
    page: int = Field(strict=True, ge=1, le=500)
    evidence: str = Field(strict=True, min_length=1, max_length=500)
    scope: str = Field(default="container", strict=True, max_length=30)


class _WeightDocumentReview(BaseModel):
    case_id: Optional[str] = Field(default=None, strict=True, max_length=60)
    case_key: Optional[str] = Field(default=None, strict=True, max_length=180)
    document_type: Optional[str] = Field(default=None, strict=True, max_length=40)
    references: list[_ReferenceReview] = Field(default_factory=list, max_length=20)
    vessel: Optional[str] = Field(default=None, strict=True, max_length=100)
    bay: Optional[str] = Field(default=None, strict=True, max_length=20)
    name: str = Field(strict=True, min_length=1, max_length=255)
    source_sha256: str = Field(strict=True, pattern=r"^[0-9a-f]{64}$")
    observations: list[_WeightObservationReview] = Field(min_length=1, max_length=100)


class _LinkReview(BaseModel):
    case_key: str = Field(strict=True, min_length=1, max_length=180)
    plan_key: str = Field(strict=True, min_length=1, max_length=300)
    action: str = Field(strict=True, pattern=r"^(confirm|reject)$")
    container_no: Optional[str] = Field(default=None, strict=True, max_length=20)
    note: str = Field(default="", strict=True, max_length=300)


class _LinkAdjudication(BaseModel):
    case_key: str = Field(strict=True, min_length=1, max_length=180)
    plan_key: str = Field(strict=True, min_length=1, max_length=300)


_AskCall = tuple[Any, str, Optional[str], Optional[str]]


async def _ask_events(request: Request, call: _AskCall) -> AsyncIterator[str]:
    engine, text, ref, mode = call
    loop = asyncio.get_running_loop()
    events: asyncio.Queue[dict] = asyncio.Queue()
    stopped = threading.Event()
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    encoded_key = json.dumps(key, ensure_ascii=False)[1:-1]

    def enqueue(event: dict) -> None:
        if not stopped.is_set():
            try:
                loop.call_soon_threadsafe(events.put_nowait, event)
            except RuntimeError:  # the server loop closed while the worker was finishing
                pass

    def work() -> None:
        terminal = None

        def on_event(event: dict) -> None:
            nonlocal terminal
            if terminal is not None:
                return
            if event["type"] in ("answer", "error"):
                terminal = event
            else:
                enqueue(event)

        try:
            result = engine.ask(text, ref, mode=mode, on_event=on_event)
        except Exception as exc:
            # The engine may already have emitted an error. Only this safe terminal frame goes out.
            enqueue({
                "type": "error", "error": "ask_failed",
                "detail": ASK_STREAM_FAILED.format(kind=type(exc).__name__),
            })
        else:
            enqueue(terminal if terminal is not None else {"type": "answer", **result})

    threading.Thread(target=work, name="shipset-ask-stream", daemon=True).start()
    try:
        while True:
            try:
                event = await asyncio.wait_for(events.get(), timeout=0.25)
            except asyncio.TimeoutError:
                if await request.is_disconnected():
                    return
                continue
            kind = event["type"]
            data = json.dumps(event, ensure_ascii=False, default=str)
            if key:
                data = data.replace(encoded_key, "[redacted]")
            yield f"event: {kind}\ndata: {data}\n\n"
            if kind in ("answer", "error"):
                return
    finally:
        stopped.set()


class AskUnavailable(Exception):
    """The optional keyed feature cannot run; ``reason`` is the status reason (SPEC 7.10)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _LiveStore:
    """Hands every attribute to the app's current store, so a store replaced by a reset is seen.

    The ask engine is built once per app; ``/api/reset`` swaps ``app.state.store`` for a new
    object, and this keeps the engine reading the new one.
    """

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def __getattr__(self, name: str) -> Any:
        return getattr(self._app.state.store, name)


def _unavailable_status(reason: str = REASON_NO_EXTRA) -> dict:
    return {"available": False, "reason": reason, "model": None, "provider": PROVIDER}


def _plain_status(state: Any) -> dict:
    """Only the four documented keys of a status dict, so nothing else can reach a response."""
    state = state if isinstance(state, dict) else {}
    out = {key: state.get(key) for key in STATUS_KEYS}
    out["available"] = bool(out["available"])
    return out


def _default_ask_status() -> dict:
    try:
        from shipset import ask
    except Exception:  # extra not installed, or too old a Python for it
        return _unavailable_status()
    return ask.status()


def _default_ask_factory(store: Any, store_path: Any) -> Any:
    try:
        from shipset import ask
    except Exception:
        raise AskUnavailable(REASON_NO_EXTRA) from None
    return ask.AskEngine(store, store_path)


def _default_extract_status() -> dict:
    try:
        from shipset import extract
    except Exception:
        return _unavailable_status()
    return extract.status()


def _default_extract(store: Any, ref: str, text: str) -> dict:
    try:
        from shipset import extract
    except Exception:
        raise AskUnavailable(REASON_NO_EXTRA) from None
    return extract.extract_change(store, ref, text)


def _extract_failure(exc: Exception) -> Exception | None:
    """Map an ``extract`` module error to an API error, or ``None`` if it is not one of those."""
    try:
        from shipset import extract
    except Exception:
        return None
    if isinstance(exc, extract.ExtractUnavailable):
        return AskUnavailable(exc.reason)
    if isinstance(exc, extract.ExtractError):
        return HTTPException(status_code=502, detail=str(exc))
    return None


def _error_response(status: int, detail: str, headers=None) -> JSONResponse:
    return JSONResponse(
        {"error": HTTPStatus(status).name.lower(), "detail": detail},
        status_code=status,
        headers=headers,
    )


def _require_shipment(store: GraphStore, ref: str) -> None:
    if not store.read(SHIPMENT_EXISTS, {"ref": ref}):
        raise HTTPException(status_code=404, detail=f"Unknown shipment {ref}.")


def _parse_checked(ref: str, document_type: str, text: str) -> None:
    """The input checks of a change: parseable, the stated type, no duplicate line numbers."""
    document, _ = parse_with_warnings(text, ref)
    if document.type != document_type:
        raise ValueError(f"Document has type {document.type}, expected {document_type}.")
    if len({line.no for line in document.lines}) != len(document.lines):
        raise ValueError("Document contains duplicate line numbers.")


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


_PACKET_PAGES_TOO_LARGE = (
    "The pages that list containers exceed the upload size limit. Upload those pages as "
    "separate, smaller files."
)


def create_app(
    store_path: str | Path,
    *,
    ask_factory: Optional[Callable[[Any, Any], Any]] = None,
    ask_status: Optional[Callable[[], dict]] = None,
    extract: Optional[Callable[[Any, str, str], dict]] = None,
    extract_status: Optional[Callable[[], dict]] = None,
    adjudicate: Optional[Callable[[Any, str, str], dict]] = None,
) -> FastAPI:
    """Create the app. One ``GraphStore`` is opened at startup and closed at shutdown.

    The keyword hooks are for tests. By default the optional ``shipset.ask`` and
    ``shipset.extract`` modules are imported inside the handlers that need them (SPEC 7.2). An
    injected ``ask_factory(store, store_path)`` or ``extract(store, ref, text)`` without its
    status hook counts as available, as does an injected ``adjudicate(store, case, cell)``.
    """
    ask_factory_fn = ask_factory or _default_ask_factory
    ask_status_fn = ask_status or (None if ask_factory else _default_ask_status)
    extract_fn = extract or _default_extract
    extract_status_fn = extract_status or (None if extract else _default_extract_status)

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
        app.state.ask_lock = threading.Lock()
        app.state.ask_engine = None
        app.state.evidence_store = None
        app.state.store = GraphStore(str(store_path))
        try:
            yield
        finally:
            try:
                _drop_engine(app)
            finally:
                try:
                    if app.state.evidence_store is not None:
                        app.state.evidence_store.close()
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

    @app.exception_handler(AskUnavailable)
    async def unavailable_error(request: Request, exc: AskUnavailable) -> JSONResponse:
        return JSONResponse({"error": ASK_UNAVAILABLE, "detail": exc.reason}, status_code=503)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(400, "Invalid request body or query parameters.")

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception) -> JSONResponse:
        log.error("Shipset request failed", exc_info=exc)
        return _error_response(500, "Shipset could not complete the request.")

    def store_of(request: Request) -> GraphStore:
        return request.app.state.store

    def evidence_store_of(request: Request) -> GraphStore:
        state = request.app.state
        if state.evidence_store is None:
            demo_path = Path(store_path)
            store = GraphStore(str(demo_path.with_name(f"{demo_path.name}-evidence")))
            try:
                evidence.load_public_case(store)
            except BaseException:
                store.close()
                raise
            state.evidence_store = store
        return state.evidence_store

    def _drop_engine(app: FastAPI) -> None:
        """Close and forget the ask engine; a later ``/api/ask`` builds a new one."""
        with app.state.ask_lock:
            engine, app.state.ask_engine = app.state.ask_engine, None
        if engine is not None:
            engine.close()

    def engine_of(request: Request) -> Any:
        """The app's one ask engine, built on first use under a lock."""
        app = request.app
        with app.state.ask_lock:
            if app.state.ask_engine is None:
                app.state.ask_engine = ask_factory_fn(_LiveStore(app), store_path)
            return app.state.ask_engine

    def require_available(status_fn: Optional[Callable[[], dict]]) -> None:
        if status_fn is None:
            return
        state = _plain_status(status_fn())
        if not state["available"]:
            raise AskUnavailable(state["reason"] or REASON_NO_EXTRA)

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
    def shipment_graph(
        ref: str, request: Request, history: bool = False, lines: bool = False
    ) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        return shipment_view(store, ref, history=history, lines=lines)

    @app.get("/api/graph")
    def workspace_graph(request: Request) -> dict:
        """Return the complete workspace graph, including historical and shared nodes."""
        return store_of(request).graph(WORKSPACE_GRAPH)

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
            _parse_checked(ref, document_type, text)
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
    def search(
        request: Request, q: str = "", shipment: Optional[str] = None, field: Optional[str] = None
    ) -> list[dict]:
        return search_documents(store_of(request), q, shipment=shipment, field=field)

    @app.post("/api/reset")
    def reset(request: Request) -> dict:
        with request.app.state.ask_lock:
            engine = request.app.state.ask_engine
        if engine is not None:
            # Stop the Bolt reader BEFORE the store directory is replaced: on Windows an open
            # reader locks the store files. It restarts lazily on the next fallback query, and
            # the engine reads through _LiveStore, so it already follows the new store.
            try:
                engine.restart_reader()
            except Exception:
                log.warning("Ask reader did not stop before reset; the engine is rebuilt")
                try:
                    _drop_engine(request.app)
                except Exception:
                    log.warning("Ask engine did not close cleanly")
        _reset_store(request.app, Path(store_path))
        return {"status": "ok"}

    # --- Phase 7 (SPEC 7.8) ---------------------------------------------------------------

    @app.get("/api/readiness")
    def readiness_all(request: Request) -> list[dict]:
        return insights.readiness(store_of(request))

    @app.get("/api/shipments/{ref}/readiness")
    def shipment_readiness(ref: str, request: Request) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        return insights.readiness(store, ref)[0]

    @app.get("/api/shipments/{ref}/reissue")
    def shipment_reissue(ref: str, request: Request) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        return insights.reissue_list(store, ref)

    @app.post("/api/shipments/{ref}/changes/preview")
    def changes_preview(
        ref: str,
        request: Request,
        document_type: Annotated[str, Body(alias="type", strict=True)],
        text: Annotated[str, Body(strict=True)],
    ) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        try:
            _parse_checked(ref, document_type, text)
            return insights.preview_change(store, ref, text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/shipments/{ref}/changes/draft")
    def changes_draft(
        ref: str,
        request: Request,
        document_type: Annotated[str, Body(strict=True)],
        fields: Annotated[dict, Body()],
        lines: Annotated[Optional[dict], Body()] = None,
    ) -> dict:
        store = store_of(request)
        _require_shipment(store, ref)
        try:
            text = insights.draft_source_document(store, ref, document_type, fields, lines=lines)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"type": document_type, "text": text}

    @app.get("/api/ask/status")
    def ask_status_endpoint() -> dict:
        if ask_status_fn is None:
            return {"available": True, "reason": "ok", "model": None, "provider": PROVIDER}
        return _plain_status(ask_status_fn())

    @app.get("/api/ask/suggestions")
    def ask_suggestions(request: Request, ref: Optional[str] = None) -> list[dict]:
        store = store_of(request)
        if ref:
            _require_shipment(store, ref)
        return ask_tools.suggestions(store, ref or None)

    def prepare_ask(request: Request, body: _AskRequest) -> _AskCall:
        text = body.question.strip()
        if not text or len(body.question) > MAX_QUESTION_CHARS:
            raise HTTPException(
                status_code=400, detail=BAD_QUESTION.format(limit=MAX_QUESTION_CHARS)
            )
        if "mode" in body.model_fields_set and body.mode not in ("agent", "router"):
            raise HTTPException(status_code=400, detail=BAD_ASK_MODE)
        require_available(ask_status_fn)
        if body.ref:
            _require_shipment(store_of(request), body.ref)
        return engine_of(request), text, body.ref or None, body.mode

    ask_call = Depends(prepare_ask)

    @app.post("/api/ask")
    def ask_endpoint(call: _AskCall = ask_call) -> dict:
        """Return the complete Ask JSON."""
        engine, text, ref, mode = call
        try:
            return engine.ask(text, ref, mode=mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/ask/stream")
    def ask_stream(request: Request, call: _AskCall = ask_call) -> StreamingResponse:
        """Stream Ask events and the terminal result as server-sent events."""
        return StreamingResponse(
            _ask_events(request, call),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/tools/{name}")
    def run_template_tool(name: str, request: Request, arguments: Annotated[dict, Body()]) -> dict:
        if name not in {tool.name for tool in ask_tools.TOOLS}:
            raise HTTPException(status_code=404, detail=UNKNOWN_TOOL.format(name=name))
        return ask_tools.run_tool(store_of(request), name, arguments)

    @app.post("/api/extract")
    def extract_endpoint(
        request: Request,
        ref: Annotated[str, Body(strict=True)],
        text: Annotated[str, Body(strict=True)],
    ) -> dict:
        require_available(extract_status_fn)
        store = store_of(request)
        _require_shipment(store, ref)
        try:
            return extract_fn(store, ref, text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            failure = _extract_failure(exc)
            if failure is None:
                raise
            raise failure from None

    @app.get("/api/evidence/status")
    def evidence_status() -> dict:
        return _plain_status(_default_extract_status())

    @app.get("/api/evidence/cases")
    def evidence_cases(request: Request) -> list[dict]:
        return evidence.list_cases(evidence_store_of(request))

    @app.post("/api/evidence/ask")
    def evidence_question(body: _EvidenceQuestion, request: Request) -> dict:
        from shipset.evidence_ask import answer_evidence

        require_available(_default_extract_status)
        question = body.question.strip()
        if not question:
            raise HTTPException(400, "Enter a question about the evidence graph.")
        try:
            return answer_evidence(evidence_store_of(request), question, body.case_key)
        except Exception as exc:
            failure = _extract_failure(exc)
            if failure is None:
                raise
            raise failure from None

    @app.get("/api/evidence/cases/{key:path}")
    def evidence_case(key: str, request: Request) -> dict:
        result = evidence.case_detail(evidence_store_of(request), key)
        if result is None:
            raise HTTPException(404, "Evidence case not found.")
        return result

    @app.post("/api/evidence/cases")
    def evidence_review(review: _DocumentReview, request: Request) -> dict:
        store = evidence_store_of(request)
        try:
            saved = evidence.save_document(store, review.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {**evidence.case_detail(store, saved["case_key"]), "linked_by": saved["linked_by"]}

    @app.post("/api/evidence/weights")
    def weight_review(review: _WeightDocumentReview, request: Request) -> dict:
        from shipset.weight_evidence import save_weight_document

        store = evidence_store_of(request)
        try:
            saved = save_weight_document(store, review.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        detail = evidence.case_detail(store, saved["case_key"])
        if saved["linked_by"] is None:
            return detail
        return {**detail, "linked_by": saved["linked_by"]}

    @app.post("/api/evidence/links/review")
    def link_review(body: _LinkReview, request: Request) -> dict:
        from shipset import resolution

        store = evidence_store_of(request)
        try:
            decision = resolution.review_cell(store, body.case_key, body.plan_key,
                                              action=body.action, container_no=body.container_no,
                                              note=body.note)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"decision": decision, "detail": evidence.case_detail(store, body.case_key)}

    @app.post("/api/evidence/links/adjudicate")
    def link_adjudicate(body: _LinkAdjudication, request: Request) -> dict:
        store = evidence_store_of(request)
        if adjudicate is None:
            require_available(_default_extract_status)
            from shipset.resolution_adjudicate import adjudicate as run
        else:
            run = adjudicate
        try:
            decision = run(store, body.case_key, body.plan_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            failure = _extract_failure(exc)
            if failure is None:
                raise
            raise failure from None
        return {"decision": decision, "detail": evidence.case_detail(store, body.case_key)}

    @app.post("/api/evidence/extract")
    async def evidence_extract(request: Request, basis: Optional[str] = None) -> dict:
        from shipset import document_extract, page_triage

        require_available(_default_extract_status)
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if media_type not in document_extract.SUPPORTED_MEDIA_TYPES:
            raise HTTPException(415, "Upload a JPEG, PNG or PDF document.")
        if basis is not None:
            from shipset.weight_extract import WEIGHT_BASES, extract_weight_document

            if basis not in WEIGHT_BASES:
                raise HTTPException(400, "Select a supported weight basis.")
        # A PDF over the direct limit is accepted only if page triage takes it (over 8 pages).
        limit = document_extract.MAX_PACKET_BYTES
        if media_type != "application/pdf":
            limit = document_extract.MAX_IMAGE_UPLOAD_BYTES
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                raise HTTPException(413, "The document exceeds the upload size limit.")
            data.extend(chunk)

        def read(content: bytes) -> dict:
            if basis is None:
                return document_extract.extract_document(content, media_type)
            return extract_weight_document(content, media_type, document_basis=basis)

        try:
            triage = None
            if media_type == "application/pdf":
                triage = await run_in_threadpool(page_triage.triage_pdf, bytes(data))
            if triage is None:
                if len(data) > document_extract.MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "The document exceeds the upload size limit.")
                result = await run_in_threadpool(read, bytes(data))
            elif not triage["pages"]:
                result = page_triage.empty_result(
                    triage["triage"]["pages_total"],
                    **({} if basis is None else {
                        "model": None, "detected_basis": None, "basis_evidence": None,
                        "basis_warning": None}))
            elif len(triage["data"]) > document_extract.MAX_UPLOAD_BYTES:
                raise HTTPException(413, _PACKET_PAGES_TOO_LARGE)
            else:
                result = page_triage.restore_pages(
                    await run_in_threadpool(read, triage["data"]), triage["pages"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            failure = _extract_failure(exc)
            if failure is None:
                raise
            raise failure from None
        return {**result, "source_sha256": hashlib.sha256(data).hexdigest(),
                "triage": None if triage is None else triage["triage"]}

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
