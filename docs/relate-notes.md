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
