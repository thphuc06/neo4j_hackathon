"""Serve Shipset with Claude calls recorded to, or replayed from, a cassette file.

Record a real Ask run once, on the machine with the key::

    python scripts/demo_video/serve_replay.py --record output/video/ask-cassette.json

Ask the question in the browser, stop the server, then film it as many times as needed,
with no key and no network::

    python scripts/demo_video/serve_replay.py --replay output/video/ask-cassette.json

Both Ask and document upload (page triage, extraction, evidence Ask) go through the cassette.
Only the Messages API responses are replayed. The agent loop, its tools, the Cypher it runs,
page selection, validation, saving and the graph are the real code on every take. Upload the
same files in the same order as when recording. The cassette holds model output and graph
values, never the API key.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

HOST = "127.0.0.1"
CASSETTE_VERSION = 1
NO_MORE = "The cassette has no response left for this question. Record it again."


class RecordingClient:
    """A real Anthropic client whose responses are appended to a cassette."""

    def __init__(self, inner: Any, path: Path) -> None:
        self._inner = inner
        self._path = path
        self._lock = threading.Lock()
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: Any) -> Any:
        started = time.perf_counter()
        response = self._inner.messages.create(**kwargs)
        entry = {
            "question": _request_key(kwargs),
            "seconds": round(time.perf_counter() - started, 2),
            "response": response.model_dump(mode="json", exclude_none=True),
        }
        with self._lock:
            data = _load(self._path) if self._path.exists() else _empty()
            data["calls"].append(entry)
            self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return response


class ReplayClient:
    """Answers ``messages.create`` from a cassette, in order, per question."""

    def __init__(self, paths: list, pace: float) -> None:
        from anthropic.types import Message

        self._queues: dict[str, list[tuple[float, Any]]] = {}
        calls = [entry for path in paths for entry in _load(Path(path))["calls"]]
        for entry in calls:
            message = Message.model_validate(entry["response"])
            self._queues.setdefault(entry["question"], []).append((entry["seconds"], message))
        self._pace = pace
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: Any) -> Any:
        key = _request_key(kwargs)
        queue = self._queues.get(key, [])
        turn = sum(1 for m in kwargs.get("messages") or [] if m["role"] == "assistant")
        if not queue:
            raise RuntimeError(NO_MORE)
        seconds, message = queue[min(turn, len(queue) - 1)]
        time.sleep(seconds * self._pace)
        return message


class InProcessDriver:
    """A read-only stand-in for the Bolt driver that runs Cypher on the app's own store.

    Used only when the Relate CLI is not installed, so generated Cypher still runs in a
    rehearsal. The Bolt reader is used whenever ``relate`` is on PATH.
    """

    def __init__(self, store: Any) -> None:
        self._store = store

    def execute_query(self, query: str, **_: Any) -> tuple:
        rows = self._store.read(query)
        summary = SimpleNamespace(query_type="r", gql_status_objects=[])
        records = [SimpleNamespace(data=lambda row=row: row) for row in rows]
        return records, summary, list(rows[0]) if rows else []


def _request_key(kwargs: dict) -> str:
    """What ties the calls of one request together: the first user turn.

    An Ask question is keyed on its question line, so the shipment open on the page does not
    matter. Any other call (a page-triage chunk, a document extraction) is keyed on a digest
    of its system prompt and first user turn, attachments included.
    """
    first = next((m for m in kwargs.get("messages") or [] if m.get("role") == "user"), {})
    content = first.get("content")
    if isinstance(content, str):
        asked = [line for line in content.splitlines() if line.startswith("Question:")]
        if asked:
            return asked[-1]
    blob = json.dumps([kwargs.get("system"), content], sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _empty() -> dict:
    return {"version": CASSETTE_VERSION, "calls": []}


def _load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != CASSETTE_VERSION:
        sys.exit(f"{path}: unsupported cassette version")
    return data


def _engine_factory(client: Any) -> Any:
    from shipset import ask

    try:
        ask.relate_executable()
        in_process = False
    except ask.AskError:
        in_process = True

    class ReplayEngine(ask.AskEngine):
        def _fresh_reader(self) -> Any:
            if in_process:
                return SimpleNamespace(driver=InProcessDriver(self.store))
            return super()._fresh_reader()

    def factory(store: Any, store_path: Any) -> Any:
        return ReplayEngine(store, store_path, client=client)

    return factory


def _status(model: str) -> dict:
    return {"available": True, "reason": "ok", "model": model, "provider": "anthropic"}


def main(argv: list | None = None) -> int:
    """Start the app with a recording or replaying Ask client."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record", type=Path, help="cassette to append real responses to")
    mode.add_argument("--replay", type=Path, action="append",
                      help="cassette to answer from; repeat to combine several")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--pace", type=float, default=1.0,
                    help="replay delay as a multiple of the recorded latency")
    ap.add_argument("--copy-store", action="store_true",
                    help="serve a temporary copy of data/store so takes leave it untouched")
    args = ap.parse_args(argv)

    import uvicorn

    from shipset import ask
    from shipset.api import create_app
    from shipset.cli import store_path

    target = store_path()
    if args.copy_store:
        scratch = Path(tempfile.mkdtemp(prefix="shipset-store-")) / "store"
        shutil.copytree(target, scratch)
        target = scratch
    model = ask.configured_model()
    if args.record:
        state = ask.status()
        if not state["available"]:
            sys.exit(f"Ask is unavailable ({state['reason']}); set ANTHROPIC_API_KEY first.")
        args.record.parent.mkdir(parents=True, exist_ok=True)
        client: Any = RecordingClient(ask._build_client(), args.record)
    else:
        client = ReplayClient(args.replay, args.pace)
    from shipset import extract

    extract._build_client = lambda: client
    extract.status = lambda: _status(extract.configured_model())
    app = create_app(
        target, ask_factory=_engine_factory(client), ask_status=lambda: _status(model),
    )
    print(f"serving http://{HOST}:{args.port} ({'record' if args.record else 'replay'})")
    uvicorn.run(app, host=HOST, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
