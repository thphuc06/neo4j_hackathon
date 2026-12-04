"""Command line: generate | build | check | evaluate | serve | diff (SPEC 7.2, 8)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import stat
import sys
import threading
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from shipset.checks import persist_findings, run_checks
from shipset.diff import DiffError, render_store_diff
from shipset.evaluate import format_table, render_text, run_evaluation
from shipset.generate import generate_fixtures
from shipset.ingest import ingest_fixtures
from shipset.models import SEVERITY_ERROR
from shipset.store import GraphStore, engine_version_warning

REPO_ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"  # loopback only (NFR-6)
DEFAULT_PORT = 8000
COUNT_NODES = "MATCH (n) RETURN count(n) AS n"
READ_SHIPMENT_KEYS = "MATCH (s:Shipment) RETURN s.key AS key ORDER BY key"


def store_path(root: Path = REPO_ROOT) -> Path:
    """The committed store location under ``root``: ``<root>/data/store``."""
    return root / "data" / "store"


def _rmtree_writable(func, path, _exc) -> None:  # type: ignore[no-untyped-def]
    """Retry a failed delete after clearing the read-only bit (Windows)."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _remove_tree(path: Path) -> None:
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_rmtree_writable)
    else:
        shutil.rmtree(path, onerror=_rmtree_writable)


def rebuild_store(root: Path = REPO_ROOT, target: Path | None = None) -> Path:
    """Delete and recreate ``<root>/data/store``, apply the schema, return the store path.

    Refuses to delete anything that is not exactly ``data/store`` under ``root`` (and refuses
    symlinks and junctions), raising ``ValueError``.
    """
    expected = (root.resolve() / "data" / "store").resolve()
    target = store_path(root) if target is None else Path(target)
    if target.is_symlink() or os.path.realpath(target) != str(expected):
        raise ValueError(f"refusing to delete {target}: only {expected} may be rebuilt")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"refusing to delete {target}: not a directory")
        _remove_tree(target)
    store = GraphStore(str(target))
    try:
        store.apply_schema()
    finally:
        store.close()
    return target


def fixtures_path(root: Path = REPO_ROOT) -> Path:
    """The fixture folder under ``root``: ``<root>/fixtures``."""
    return root / "fixtures"


def shipment_refs(store: GraphStore) -> list[str]:
    """Every shipment ref in the store, sorted."""
    return [row["key"] for row in store.read(READ_SHIPMENT_KEYS)]


def persist_all_findings(store: GraphStore) -> None:
    """Run the checks for each shipment and store them as ``Finding`` nodes (FR-15)."""
    for ref in shipment_refs(store):
        persist_findings(store, run_checks(store, ref), ref)


def cmd_build(args: argparse.Namespace) -> int:
    """Recreate ``data/store`` and ingest ``fixtures/shipments`` (FR-2); never regenerates."""
    root = REPO_ROOT
    fixtures = fixtures_path(root)
    shipments = fixtures / "shipments"
    if not shipments.is_dir() or not any(p.is_dir() for p in shipments.iterdir()):
        print(
            f"error: no fixtures in {shipments}; run `python -m shipset generate` first",
            file=sys.stderr,
        )
        return 1
    started = time.perf_counter()
    try:
        target = rebuild_store(root)
        store = GraphStore(str(target))
        try:
            count = ingest_fixtures(store, fixtures)
            persist_all_findings(store)
            store.flush()
            nodes = store.read(COUNT_NODES)[0]["n"]
        finally:
            store.close()
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    seconds = time.perf_counter() - started
    where = target.relative_to(root).as_posix()
    print(f"built {where}: {count} shipments, {nodes} nodes in {seconds:.2f} s")
    return 0


CHECK_HEADERS = ("shipment", "check", "severity", "document", "field", "message")
NO_STORE_MESSAGE = "error: {where} not found; run `python -m shipset build` first"
UNKNOWN_SHIPMENT_MESSAGE = "error: no shipment {ref} in {where}"
NO_FINDINGS_MESSAGE = "{scope}: no findings"


def _open_committed_store_read_only(root: Path) -> GraphStore | None:
    """``data/store`` opened read-only, or ``None`` (with a message) when it is missing."""
    target = store_path(root)
    if not target.is_dir():
        print(NO_STORE_MESSAGE.format(where=target.relative_to(root).as_posix()), file=sys.stderr)
        return None
    return GraphStore(str(target), read_only=True)


def cmd_check(args: argparse.Namespace) -> int:
    """Print the findings of C1 to C4; exit 1 when any has severity error (FR-11)."""
    root = REPO_ROOT
    store = _open_committed_store_read_only(root)
    if store is None:
        return 2
    try:
        ref = args.shipment
        if ref is not None and ref not in shipment_refs(store):
            where = store_path(root).relative_to(root).as_posix()
            print(UNKNOWN_SHIPMENT_MESSAGE.format(ref=ref, where=where), file=sys.stderr)
            return 2
        findings = run_checks(store, ref)
    finally:
        store.close()
    if args.json:
        print(json.dumps([dataclasses.asdict(f) for f in findings], indent=2, sort_keys=True))
    elif findings:
        rows = [
            (f.shipment_ref, f.check, f.severity, f.document_type, f.field, f.message)
            for f in findings
        ]
        print(format_table(CHECK_HEADERS, rows))
    else:
        print(NO_FINDINGS_MESSAGE.format(scope=ref or "all shipments"))
    return 1 if any(f.severity == SEVERITY_ERROR for f in findings) else 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    """Print SPEC 10.1 and 10.2 from a temporary copy of ``data/store``; exit 1 on a miss."""
    root = REPO_ROOT
    target = store_path(root)
    if not target.is_dir():
        print(NO_STORE_MESSAGE.format(where=target.relative_to(root).as_posix()), file=sys.stderr)
        return 2
    report = run_evaluation(target, fixtures_path(root))
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render_text(report))
    return 0 if report["passed"] else 1


def cmd_generate(args: argparse.Namespace) -> int:
    """Write fixtures and ground truth from seed 42 into ``fixtures/`` (FR-1)."""
    paths = generate_fixtures(fixtures_path(REPO_ROOT))
    print(f"wrote {len(paths)} files to fixtures")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    """Run the API and web page with uvicorn on 127.0.0.1."""
    import uvicorn

    from shipset.api import create_app

    target = store_path()
    if not target.is_dir():
        print(f"error: {target} not found; run `python -m shipset build` first", file=sys.stderr)
        return 1
    warning = engine_version_warning()
    if warning:
        print(f"warning: {warning}", file=sys.stderr)
    url = f"http://{HOST}:{args.port}"
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    print(f"serving {url} (Ctrl+C to stop)")
    uvicorn.run(create_app(target), host=HOST, port=args.port, log_level="info")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    """Show a unified diff of the working graph snapshot against Git HEAD (FR-9)."""
    try:
        print(render_store_diff(REPO_ROOT))
    except DiffError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    """Ask a question using the optional Claude and GraphRAG dependencies."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("error: install requirements-ask.txt and set ANTHROPIC_API_KEY", file=sys.stderr)
        return 2
    try:
        import anthropic  # noqa: F401
        import neo4j  # noqa: F401
        import neo4j_graphrag  # noqa: F401
    except ImportError:
        print("error: install requirements-ask.txt and set ANTHROPIC_API_KEY", file=sys.stderr)
        return 2
    from shipset.ask import AskError, ask

    try:
        result = ask(args.question, store_path(REPO_ROOT))
    except AskError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("error: ask failed; no answer was produced", file=sys.stderr)
        return 1
    print(f"Cypher:\n{result.cypher}\nRows:\n{json.dumps(result.rows, indent=2, default=str)}")
    print(f"Answer:\n{result.answer}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the argparse parser with all subcommands."""
    parser = argparse.ArgumentParser(
        prog="shipset",
        description="Show which export documents are wrong when one booking detail changes.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate", help="write fixtures and ground truth (seed 42)").set_defaults(
        func=cmd_generate
    )
    sub.add_parser("build", help="delete and recreate data/store from fixtures").set_defaults(
        func=cmd_build
    )
    check = sub.add_parser("check", help="print findings; exit 1 when any error exists")
    check.add_argument("--shipment", metavar="REF")
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=cmd_check)
    evaluate = sub.add_parser("evaluate", help="print the evaluation tables (SPEC 10.1, 10.2)")
    evaluate.add_argument("--json", action="store_true")
    evaluate.set_defaults(func=cmd_evaluate)
    serve = sub.add_parser("serve", help=f"serve the web page on {HOST}")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    serve.set_defaults(func=cmd_serve)
    sub.add_parser("diff", help="compare graph.json with the last Git commit").set_defaults(
        func=cmd_diff
    )
    ask_parser = sub.add_parser("ask", help="ask Claude a read-only question (optional extra)")
    ask_parser.add_argument("question")
    ask_parser.set_defaults(func=cmd_ask)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    args = build_parser().parse_args(argv)
    return int(args.func(args))
