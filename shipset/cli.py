"""Command line: generate | build | check | evaluate | serve | diff (SPEC 7.2, 8)."""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import threading
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from shipset.generate import generate_fixtures
from shipset.ingest import ingest_fixtures
from shipset.store import GraphStore, engine_version_warning

REPO_ROOT = Path(__file__).resolve().parent.parent
NOT_IMPLEMENTED_MESSAGE = "not implemented yet (see docs/PLAN.md)"
HOST = "127.0.0.1"  # loopback only (NFR-6)
DEFAULT_PORT = 8000
COUNT_NODES = "MATCH (n) RETURN count(n) AS n"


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


def _not_implemented(args: argparse.Namespace) -> int:
    print(NOT_IMPLEMENTED_MESSAGE, file=sys.stderr)
    return 2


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
    check.set_defaults(func=_not_implemented)
    sub.add_parser("evaluate", help="print the evaluation table").set_defaults(
        func=_not_implemented
    )
    serve = sub.add_parser("serve", help=f"serve the web page on {HOST}")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    serve.set_defaults(func=cmd_serve)
    sub.add_parser("diff", help="readable before/after of graph.json against git").set_defaults(
        func=_not_implemented
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    args = build_parser().parse_args(argv)
    return int(args.func(args))
