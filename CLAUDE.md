# Shipset: rules for coding agents

Shipset is an entry for the Relate by Neo4j Hackathon. Read `docs/SPEC.md` before writing code and find your work package in `docs/PLAN.md`.

## Ground rules

- Edit only the files your work package owns. Report anything you need changed elsewhere.
- Data contracts in `docs/SPEC.md` §7.5 are fixed. Change the SPEC first, with the owner's agreement.
- No LLM, embedding model, API key or network call in the application. The only exception is the optional `shipset/ask.py` (SPEC FR-17): no other module may import it or depend on a key.
- All data is synthetic. Never add a real company name, document or person.
- Do not commit or push unless the owner asks.
- Use the project venv: `.venv\Scripts\python`.
- Done means your package's acceptance boxes pass, plus `pytest -q` and `ruff check .`.

## Relate 1.5.0: verified behaviour

These were run on this machine. Trust them over memory and over the bundled skill where they differ.

- Python package: `pip install relate-db`, `import relate`. `relate.connect(path, read_only=False)`.
- A connection works only on the thread that opened it. Always go through `shipset.store.GraphStore`; never call `relate.connect` elsewhere.
- Transactions: `conn.autocommit = False` … `conn.commit()` / `conn.rollback()`. `conn.execute("BEGIN")` is a parse error.
- `conn.flush()` checkpoints and rewrites `graph.json`. Without it the change lives only in `wal/` until close.
- The store codec is chosen at creation by `RELATE_SNAPSHOT_FORMAT=json`. `GraphStore` sets it.
- One writer process per store. A second writable open fails with exit code 5. Readers use `--read-only` or `--read-only=live`.
- Stop any running `shipset serve` before `shipset build`, and before tests that touch `data/store/`. Tests should use `tmp_path` stores.
- The committed store needs all of `data/store/`, including `.relate.lock`, `.relate.writer`, `.relate/` and `wal/`. Never git-ignore them.
- Every referenced `$param` must be supplied; a missing one fails the statement.
- Vector and full-text search use `SEARCH x IN (FULLTEXT INDEX name FOR $q LIMIT n)`. `LIMIT` is required. Quoted phrase queries fail.
- No APOC, no graph-algorithms library, no `CYPHER 5` prefix.
- Keep every node under 200 outgoing relationships.
- CLI in a pipe: judge success by exit code (`$LASTEXITCODE` in PowerShell), not by the last lines. Pass `--json` for machine output.
- CLI path on this machine: `%LOCALAPPDATA%\Programs\relate\relate.exe`.

Try any Cypher construct not listed here in a scratch store first, and record what you learn in `docs/relate-notes.md`.

## Conventions

- Python 3.9 compatible: `from __future__ import annotations`, no `match`, no `X | Y` at runtime.
- Cypher lives in named module-level constants, with parameters for all values.
- Node identity is the `key` property (format in SPEC §7.3). Use `MERGE` on `key` for shared nodes.
- User-facing sentences come from fixed templates.
- Line length 100; ruff clean; public functions have a one-line docstring.
