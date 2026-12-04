# Shipset: rules for coding agents

Shipset is an entry for the Relate by Neo4j Hackathon. Read `docs/SPEC.md` before writing code and find your work package in `docs/PLAN.md`.

## Ground rules

- Edit only the files your work package owns. Report anything you need changed elsewhere.
- Data contracts in `docs/SPEC.md` §7.5 are fixed. Change the SPEC first, with the owner's agreement.
- No LLM, embedding model, API key or network call in the application. The only exceptions are the optional `shipset/ask.py`, `shipset/ask_agent.py` and `shipset/extract.py` (SPEC FR-17 to FR-27). `ask.py` and `extract.py` may be imported only inside the `ask`/`extract` handlers of `api.py` and `cli.py` (and by `ask_eval.py` inside its live path); `ask_agent.py` only by `ask.py`; no other module imports them, and the app, the tests and every deterministic Phase 7 feature (`insights.py`, `ask_tools.py`) work with no key and no extra installed.
- Phase 7 (SPEC §7.10–§7.12, PLAN Phase 7): read `research/ask-and-insight.md` first. Do not shrink or replace a feature; report blockers with evidence.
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

- `EXPLAIN <query>` works and returns no rows: use it as the pre-flight check for generated Cypher.
- Pattern predicates in `WHERE` work: `WHERE NOT (s)-[:DERIVED_FROM]->()`.
- A transaction whose function raises is rolled back with no flush; `graph.json` stays byte-identical. This is the basis of the what-if preview.
- A CLI reader opened after a commit sees it, with the Python writer still open. Bare `--read-only` is a snapshot taken at open; a long-lived reader (the Ask Bolt server) must use `--read-only=live` to see later commits.
- `neo4j-graphrag` 1.24.0 works over `relate serve --bolt --read-only` only with an explicit schema (no APOC).

Try any Cypher construct not listed here in a scratch store first, and record what you learn in `docs/relate-notes.md`.

## Claude API: verified behaviour (anthropic 2.17.0, `claude-haiku-5-5` and `claude-sonnet-5-5`, 2026-12-04)

- `search_result` content blocks with `citations: {"enabled": true}` come back as text blocks whose citations have `type == "search_result_location"` and `.source` equal to the `source` we sent. Send graph node keys as `source`.
- Citations cannot be combined with `output_config.format` (400). Never send cited text back in a user turn.
- Strict tools: `"strict": true` with `additionalProperties: false` and full `required`; use `tool_choice` auto. Forced choice is model-dependent.
- Effort: `output_config={"effort": "low"}`. Prompt caching needs a static prefix of at least 512 tokens on Haiku 5.5.
- Default model is `claude-sonnet-5-5` (owner's choice, 2026-12-04). On Sonnet 5.5: `thinking: {"type": "disabled"}` and forced `tool_choice` return 400; send `{"type": "between_tools"}` (thinking off) and `tool_choice` auto. Use `ask.thinking_for(model)`; never hard-code a thinking setting.
- `search_result` blocks inside `tool_result` content are cited in the final answer like top-level ones (Sonnet 5.5, verified). Parallel tool calls arrive as several `tool_use` blocks in one turn; answer each with a `tool_result` in one user message. Append assistant turns unchanged (thinking blocks included); never edit earlier turns.
- Tests never call the real API: inject a fake client. Live runs use the owner's `ANTHROPIC_API_KEY` from the environment and never print it.

## Conventions

- Python 3.9 compatible: `from __future__ import annotations`, no `match`, no `X | Y` at runtime.
- Cypher lives in named module-level constants, with parameters for all values.
- Node identity is the `key` property (format in SPEC §7.3). Use `MERGE` on `key` for shared nodes.
- User-facing sentences come from fixed templates.
- Line length 100; ruff clean; public functions have a one-line docstring.
