# Relate behaviour we verified or got bitten by

Engine: Relate 1.5.0 (`relate-db` 1.5.0 on Python 3.13, Windows 11). Append new findings at the
bottom with the date. Facts already in SPEC section 3 are not repeated here unless a detail was
added.

## 2026-12-04 Phase 0 (scaffold)

Everything stated in the Phase 0 brief matched what we saw. Details worth keeping:

- `relate.connect(path)` creates the directory. Before the first checkpoint it contains only
  `.relate.lock`, `.relate.writer` and `wal/`. `.relate/`, `graph.json` and `manifest.json`
  appear after the first `flush()` (or `close()`). `manifest.json` holds `"codec": "json"`.
- `conn.execute(...)` returns a cursor. `cursor.fetchall()` rows are `relate.record.Record`;
  `dict(row)` works. Node and relationship values inside a row are `relate._native.Node` /
  `Relationship` objects, not dicts; `GraphStore.read` converts them to plain dicts.
- `cursor.graph()` works whether or not rows were fetched first. For a query that matches
  nothing it returns empty `nodes` and `relationships`.
- `HAS_DOC` and similar relationships only appear in `cursor.graph()` when the relationship is
  bound to a variable and returned (`RETURN s, h, d`), not when only its end nodes are returned.
- Violating a uniqueness constraint inside `autocommit = False` raises `relate.exceptions.IntegrityError`
  (`ConstraintValidationFailed`) at the `execute` call, and `conn.rollback()` then discards the
  earlier statements of that transaction.
- Using a connection from another thread raises `ProgrammingError`.
- A second writable open of the same directory raises `OperationalError: storage locked`
  (the CLI reports exit code 5).
- Opening the same store with `read_only=True` from the same process while the writer is open
  works and sees committed data; a write through it raises `OperationalError`
  (`WriteOnReadOnlyAccessDatabase`).
- Each unique constraint also creates an owned RANGE index of the same name, so
  `SHOW INDEXES` lists more entries than the explicit indexes we create.
- `CREATE ... IF NOT EXISTS` for constraints, RANGE and FULLTEXT indexes is idempotent.
- `CREATE FULLTEXT INDEX value_raw IF NOT EXISTS FOR (v:Value) ON EACH [v.raw]` works, and
  `CALL db.index.fulltext.queryNodes('value_raw', 'MSKU') YIELD node RETURN node.key` returns hits.
- Two `build` runs on an empty (schema only) store produce byte-identical `graph.json`.

## 2026-12-04 Phase 1 (ingest and build)

Tried in a scratch store before use; all behaved as in Neo4j:

- `CREATE` then `MATCH` of the same node in a later statement of one `autocommit = False`
  transaction.
- `UNWIND $list AS m` over a list of maps, with `m.key` in `CREATE` and `MATCH`.
- `MERGE ... ON CREATE SET` and `ON MATCH SET`. A `MERGE` repeated for the same key inside one
  `UNWIND` creates one node.
- A relationship property named `as` (`{as: n.as}`, `r.as`) works without backticks.
- `WHERE NOT EXISTS { MATCH (v)-[:DERIVED_FROM*1..3]->(:Value)<-[:STATES]-(:Document {role: 'source'}) }`
  and `WHERE NOT (v)-[:DERIVED_FROM*1..3]->(:Value)`.
- `COUNT { (d)-[:STATES]->() }`, `*0..3`, `length(p)`, `[n IN nodes(p) | n.key]`,
  `sum(CASE WHEN ...)`, `WITH ... WHERE` as a HAVING, `count(DISTINCT)`, `collect(DISTINCT)`,
  `toFloat`, `toInteger`, `round(x*100)/100`, `labels(n)[0]`, `split(s, '/')[0]`,
  `ORDER BY` on an alias.

Details worth keeping:

- `collect()` without `ORDER BY` returned rows in reverse creation order in one probe. Never rely
  on its order; sort first.
- `relate -c` prints one JSON object per row without `--json`, and
  `{"data": [...], "timings": ...}` with it.
- A full rebuild from the same fixtures is byte-identical in every file of the store, not only
  `graph.json`. The WAL segment name follows the commit count (`wal/00000002.log` became
  `wal/00000008.log` once six shipment transactions were added), so stage deletions and
  additions under `wal/` together (`git add -A data/store`).
- A local `git clone` of the repo opens `data/store` with `--read-only` and answers queries,
  without running `build` (FR-12).

## 2026-12-04 Phase 2 (before checks and change engine)

- Inside an open transaction (`autocommit = False`), reads on the same connection see the
  transaction's own uncommitted writes: plain `MATCH`, a `SET` value, a new relationship in a
  variable-length pattern, and `cursor.graph()`. `rollback()` then discards all of them. So a
  change can read, decide and write in one transaction.

## 2026-12-04 Phase 2 (checks and change engine)

Tried in a scratch store before use; all behaved as in Neo4j:

- `elementId(r)`, also in `WHERE elementId(r) IN $ids`.
- `[r IN relationships(p) | elementId(r)]` and `[n IN nodes(p) | n.key]` on a path that changes
  direction (`(new)-[:SUPERSEDES*1..5]->(old)<-[:DERIVED_FROM*1..5]-(v)`); nodes come back in
  pattern order.
- `UNION ALL`; `collect({key: l.key, ...})` map literals after `WITH ... ORDER BY`;
  `t.field IN $fields`; `$ref IS NULL OR s.key = $ref`; `DETACH DELETE`; `properties(f)`,
  `keys(f)`; `ORDER BY k DESC LIMIT 1`; `SET d.version = d.version + 1`.
- `SET f.x = null` (from an `UNWIND` map) removes the property.
- One statement mixing `MATCH`, `UNWIND $rows`, `SET`, `MERGE ... ON CREATE SET` and a `CREATE`
  with several patterns works inside one transaction.

Details worth keeping:

- An `OPTIONAL MATCH p = ...` that finds nothing gives `null` for a list comprehension over
  `nodes(p)`, not `[]`.
- `GraphStore.transaction(fn)` (WP 2B) runs read-decide-write in one transaction on the worker
  thread. Calling `store.read` or `store.write_tx` from inside `fn` would deadlock the single
  worker, so it raises `RuntimeError` instead.
- `[:SUPERSEDES*0..5]` (zero-length lower bound) works and binds the start node itself, so
  `(u)<-[:SUPERSEDES*0..5]-(uc {current: true})` finds the current head of a revision chain.
- Full-text (`value_raw`): `SEARCH` must follow a `MATCH (v:Value)`; a bare
  `SEARCH v IN (...)` is a parse error. `LIMIT $limit` and `SCORE AS score` work. The analyzer
  lowercases and splits on non-alphanumerics, with no stemming: `16,300.00 KGS` is the terms
  `16`, `300`, `00`, `kgs`, so `16300` does not find it; `ZPAU 043137-7` is `zpau`, `043137`,
  `7`. Unquoted `JADE HERON` means `JADE OR HERON`; `AND`/`OR` in capitals, `JAD*` and
  `INDIGO~` work; a quoted multi-term phrase fails ("a literal term the analyzer reads as
  several is a phrase, which is not supported").

## 2026-12-04 Phase 3 (API and graph projection)

- `cursor.graph()` retains graph entities from both `UNION ALL` branches. The API uses this to
  return both exact finding relationships and the `STATES|HAS_LINE` memberships of evidence
  nodes, including C3 line items.
- A parameterized `WHERE` on `OPTIONAL MATCH`, such as `WHERE $history OR v.current = $current`,
  restricts the optional matches while keeping their parent rows. The graph query uses this for
  the history toggle.

## 2026-12-04 Phase 4 (MCP and scale probe)

- A stdio session negotiated MCP `2025-03-26` and advertised `get_schema` and `read_cypher`
  when started with `--read-only`. The `read_cypher` response contains a JSON text block with
  `rows` and write counters. Closing stdin stopped the server and all eight store files kept
  their SHA-256 hashes. Bare `--read-only` opens a frozen snapshot, as reported by `serve --help`.
- The regular CLI took 64.26 s to build a temporary 200-shipment store. On a separate clean
  probe, schema creation and ingestion took 21.02 s, then findings persistence and the final
  flush took 38.97 s. The build checkpoints each shipment transaction. Checks on the benchmark
  store took 77.7 ms for one shipment and 2.39 s for all 200.

## 2026-12-04 Phase 4 (optional Bolt and GraphRAG probe)

- A loopback Bolt server started with `--read-only --auth none` negotiated Bolt 5.4 with the
  Neo4j Python driver 6.4.1. A read query counted six shipments and its `EXPLAIN` reported read
  mode. A `CREATE` sent in write mode failed with `WriteOnReadOnlyAccessDatabase`.
- `neo4j-graphrag` 1.24.0 `Text2CypherRetriever` failed automatic schema discovery with
  `ProcedureNotFound: apoc.meta.data`. Passing `neo4j_schema` built from Relate's
  `db.schema.nodeTypeProperties()` let it execute a fixture query from a fake model. The
  retriever rejected a generated `CREATE` during read-mode preflight. All eight files of the
  temporary store retained their SHA-256 hashes. Both optional libraries require Python 3.10+.
- Live Claude Haiku 5.5 checks returned six shipments, the nine distinct document types for
  SHP-001, and the two open findings for SHP-003. The final findings query used `ABOUT` for
  the affected value; joining `EVIDENCE` as well can multiply a finding's rows. All eight
  production store file hashes matched before and after the live checks.

## 2026-12-04 Phase 5 verification

- Fresh-clone checks passed on Windows CPython 3.9.25, 3.10.20, 3.11.15, 3.12.13 and 3.13.13 against temporary candidate `8d21ad`; its only difference from accepted local commit `6b2c5f6` was a trailing blank line. Git Bash on Windows passed with 3.13. The public GitHub revision `21a8669` passed a full fresh-clone run. Linux and macOS have not been physically verified.
- WP5B evaluation returned 4 of 4 errors, zero false positives, three exact stale sets, and zero open findings after each correction. Full pytest and Ruff passed; pytest emitted a Starlette deprecation warning. The evaluation operates on a temporary copy.

## 2026-12-04 Phase 7 probe (copy of the committed store)

- `EXPLAIN MATCH (v:Value) RETURN count(v) AS n` runs through `GraphStore.read` and returns
  zero rows. Phase 7 uses it as the pre-flight check for generated Cypher.
- Variable-length paths in both directions, `[n IN nodes(p) | n.key]`, pattern predicates in
  `WHERE` (`WHERE NOT (s)-[:DERIVED_FROM]->()`), `OPTIONAL MATCH ... WHERE ... STARTS WITH`,
  `collect(DISTINCT ...)` and a two-`MATCH` join on `field: va.field` all worked. The exact
  statements are in `research/ask-and-insight.md` §3.
- Dry run: a function passed to `GraphStore.transaction` that raises after `receive_change`'s
  work is rolled back with no flush. The preview returned the five stale SHP-001 seal values;
  afterwards the open findings and the current seal were unchanged and `graph.json` was
  byte-identical. A real change afterwards behaved normally.
- After that real change, with the Python writer still open, `relate -d <copy> --read-only`
  and `--read-only=live` opened afterwards both returned the new seal. A reader opened before
  a commit needs `=live` to see it (see the Phase 3 note on snapshots); Phase 7 confirms this
  over Bolt in WP 7C.
- WP 7A: a rolled-back transaction leaves every readable file in the store directory
  byte-identical, including the `wal/*.log` segment. Relationship element ids are allocated
  even inside a rolled-back transaction and are not reused, so a preview's edge ids do not
  exist in the real store: highlight previews by node key. On Windows the `.relate.lock` files
  cannot be opened for reading while the store is open (`PermissionError`).

## 2026-12-04 WP 7C and 7E (Ask v2 over Bolt)

- `relate serve --bolt --read-only=live --auth none` follows the Python writer's commits; a
  read straight after a commit saw it about 66 ms later. `AskEngine` therefore waits (at most
  2 s) until the reader's counts match the store's before a fallback query.
- `EXPLAIN` over Bolt returns notifications with `raw_classification == "UNRECOGNIZED"` for an
  unknown label, property or relationship type. They feed the repair prompt.
- `neo4j-graphrag` `Text2CypherRetriever` calls `CALL dbms.components()` at construction; Relate
  answers it. Its `custom_prompt` is passed through `str.format`, so a template must hold no
  literal `{` or `}`.
- A per-query timeout goes through `neo4j.Query(text, timeout=seconds)`; the driver's
  `execute_query` has no timeout argument of its own.
- On Windows an open `--read-only=live` reader keeps store files locked, so `/api/reset` stops
  the reader (`AskEngine.restart_reader()`) before it replaces `data/store`.
- One `relate serve` child per engine; `close()` and process exit stop it (checked with
  `tasklist` after a live run).

## 2026-12-06 Link decisions (two-channel resolution)

- `MERGE (c:Container {key: K, number: N, valid_check: true})` on a node that already exists with
  only `key` and `number` creates a second node with the same key. Always `MERGE` on `key` alone
  and `SET` the rest (found by `research/experiments/decision_graph_demo.py`).
- `WHERE NOT (d)<-[:SUPERSEDES]-()` selects the current decision of each chain; `OPTIONAL MATCH
  (newer:Decision)-[:SUPERSEDES]->(d) RETURN newer.key` gives the same answer per row and is what
  `shipset.resolution` reads.
- `MERGE (d)-[r:SUPPORTED_BY]->(w) SET r.role = ...` keeps one edge per pair on reload;
  loading the public case twice leaves 16 decisions, not 32.
