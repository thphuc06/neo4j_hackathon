# Shipset: phased plan

Baseline 2026-12-04. Requirements, contracts and architecture are in [SPEC.md](SPEC.md); this file says who builds what, in which order, and how each piece is accepted.

## How to use this plan

- A **phase** ends at a gate. Do not start the next phase until the gate passes.
- A phase contains **work packages** (WP). Packages in the same phase own different files and can be given to different subagents at the same time.
- Each package lists the files it owns. An agent edits only those files. If it needs a change elsewhere, it reports back.
- Contracts between packages are the dataclasses and interfaces in SPEC §7.5. Change the SPEC first, then the code.
- Every package ends with its verify commands passing, run from the repo root with the project venv.
- Anything learned about Relate that is not in SPEC §3 goes into `docs/relate-notes.md`.

Common verify commands:

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check .
```

## Timeline

| Phase | Content | Day (Vietnam) | Hours |
|---|---|---|---|
| 0 | Scaffold | Dec 4 | 2 |
| 1 | Data and graph | Dec 5–6 | 10 |
| 2 | Checks and change engine | Dec 7 | 6 |
| 3 | API and web page | Dec 8–9 | 9 |
| 4 | Demo features | Dec 9–10 | 5 |
| 5 | Hardening and documentation | Dec 10 | 4 |
| 6 | Video and submission | Dec 11 | 3 |

Deadline: 09:00 Dec 12 Vietnam time (https://relate.devpost.com/details/dates). Submit by the evening of Dec 11.

---

## Phase 0: scaffold

One package, in progress.

| WP | Owns | Deliverable |
|---|---|---|
| 0.1 | Whole repo except `research/`, `docs/SPEC.md`, `docs/PLAN.md`, `CLAUDE.md` | Packaging, `models.py`, `schema.py`, working `GraphStore`, stub modules, CLI with `build` and `serve`, API skeleton, web skeleton with vendored Cytoscape, tests, fresh-clone script |

**Gate 0**

- [x] `pytest -q` green, `ruff check .` clean
- [x] `python -m shipset build` runs twice in a row and creates `data/store/`
- [x] `relate -d data/store --read-only --json -c "SHOW CONSTRAINTS"` lists the constraints
- [x] Server starts; `GET /api/health` answers; page loads with an empty state
- [x] Nothing under `data/store/` is git-ignored

Gate 0 reverified on Dec 4. The empty-state browser check used a temporary schema-only store.

---

## Phase 1: data and graph

Goal: six shipments in the store, every issued value linked to its source.

| WP | Owns | Depends on | Parallel with |
|---|---|---|---|
| 1A Generator | `shipset/generate.py`, `shipset/labels.py`, `fixtures/**`, `tests/test_generate.py` | models | 1B, 1C |
| 1B Normaliser and lineage | `shipset/normalize.py`, `shipset/lineage.py`, `tests/test_normalize.py`, `tests/test_lineage.py` | models | 1A, 1C |
| 1C Parser | `shipset/parse.py`, `tests/test_parse.py`, `tests/data/parse/**` | models, `labels.py` contract below | 1A, 1B |
| 1D Ingest and build | `shipset/ingest.py`, `shipset/cli.py` (`build`, `generate`), `tests/test_ingest.py`, `docs/queries.cypher` | 1A, 1B, 1C done | — |

**Shared contract for 1A and 1C: `shipset/labels.py`.** One table mapping `(document type, canonical field)` to the label text and value format used in that document's layout, plus the line-table column headers. The generator renders with it; the parser reads with it. 1A owns the file. To let 1C start at once, the orchestrator writes the first version of this table before launching both (ten minutes), and 1C builds against hand-written samples in `tests/data/parse/`.

### WP 1A: generator

- Produce `fixtures/shipments/SHP-001…006/<type>.txt` for the nine document types (SPEC §6.2–6.4), seed 42, fully deterministic.
- Each document type uses its own labels and value formats for the same fact (SPEC §6.3).
- Container numbers satisfy ISO 6346 except the planted invalid one.
- Plant the errors and write the three change documents listed in SPEC §6.4.
- Write `fixtures/expected/errors.json` and `fixtures/expected/changes.json`: for each planted error the shipment, check id, document type and field; for each change the exact list of `(document type, field)` that must be reported stale. Compute these from the generator's own model and the lineage table, not by running the checks.
- `generate_fixtures(out_dir, seed=42)` and `generate_scale_set(out_dir, shipments=200)`; in-memory model `build_shipments(seed=42, count=6)`; `labels.render_value(fmt, norm)` writes a norm in a document's own format.

Acceptance:
- [x] Two runs give byte-identical output
- [x] 6 × 9 = 54 documents, 3 change files, 2 expected files
- [x] No real company name: every organisation name comes from an invented list in the module
- [x] At least four fields appear in different raw formats across document types within one shipment while normalising equal

### WP 1B: normaliser and lineage

- `normalize(field, raw) -> str` per SPEC §6.6; `field_kind(field)`; `iso6346_check_digit(first10)`.
- `iso6346_valid(number) -> bool`; verify against three known-valid and three invalid numbers.
- `LINEAGE: dict[(doc_type, field), (doc_type, field)]` per SPEC §7.4 covering every issued field; `upstream_of`, `downstream_of`, `source_of` (follow to the source document).
- Aggregated lineage for totals (`packing_list.net_weight_kg` from tally lines) is marked with a flag, not a special case in callers.

Acceptance:
- [x] Table-driven tests: at least 30 normalisation cases, including each row of SPEC §6.6
- [x] Lineage is acyclic, every chain ends at a `source` document, maximum depth 3
- [x] Every `(issued type, field)` that the generator emits has a lineage entry (test reads `labels.py`)

### WP 1C: parser

- `parse_document(text, shipment_ref) -> ParsedDocument` (warnings via `parse_with_warnings`); detects the type from the title line; reads labelled fields and the line table using `labels.py`.
- Combined fields are split (`CNTR/SEAL: X / Y` gives two fields).
- Unknown labels are kept in a `warnings` list, never dropped silently; missing required fields raise `ParseError` naming the field.

Acceptance:
- [x] One hand-written sample per document type parses to the expected `ParsedDocument`
- [x] After 1A lands: all 54 generated documents parse with zero warnings
- [x] Round trip: generator model → text → parse → normalise equals the generator model's normalised values

### WP 1D: ingest and build

- `ingest_shipment(store, docs: list[ParsedDocument])`: one transaction per shipment creating `Shipment`, `Document`, `Value`, `Line`, `Product`, `Party`, `Container` and all relationships (SPEC §7.3), then `DERIVED_FROM` from the lineage table.
- Use `MERGE` on `key` for shared nodes; parameters for all values.
- `build`: regenerate nothing, read `fixtures/shipments/`, recreate the store, apply schema, ingest, flush.
- Fill `docs/queries.cypher` with eight named, commented queries (document set of a shipment; where a value came from; who else states this container number; lineage depth per field; values per document; line totals; shared parties across shipments; current versus superseded counts).

Acceptance:
- [x] `relate -d data/store --read-only -c "MATCH (s:Shipment) RETURN count(s) AS n"` returns 6
- [x] Every issued current `Value` has a `DERIVED_FROM*1..3` path to a value of a `source` document (query returns zero exceptions)
- [x] Exactly one `current: true` value per document and field
- [x] No node has 200 or more outgoing relationships
- [x] Two consecutive builds give byte-identical `data/store/graph.json` (NFR-3)
- [x] `build` finishes in under 10 s
- [x] All eight queries in `docs/queries.cypher` run through the `relate` CLI

**Gate 1 (also the fallback decision):** all 1D boxes ticked by the end of Dec 6. If parsing or lineage is still unstable for more than three document types, stop and switch to RelDiff (`research/ideas.md`), reusing the scaffold.

Gate 1 passed on Dec 4 (all nine document types parse with zero warnings; no fallback). Build: 6 shipments, 572 nodes, 324 `DERIVED_FROM`, 0.2 s; a fresh clone opens the store read-only.

---

## Phase 2: checks and change engine

| WP | Owns | Depends on | Parallel with |
|---|---|---|---|
| 2.0 Line versioning | `shipset/ingest.py`, `tests/test_ingest.py`, `docs/queries.cypher`, `shipset/generate.py`, `tests/test_generate.py`, `fixtures/expected/**`, `data/store/` | Gate 1 | — |
| 2A Checks | `shipset/checks.py`, `tests/test_checks.py` | 2.0 | 2B |
| 2B Change engine | `shipset/change.py`, `tests/test_change.py` | 2.0 | 2A |
| 2C Evaluate and CLI | `shipset/evaluate.py`, `shipset/cli.py` (`check`, `evaluate`), `tests/test_evaluate.py`, `tests/test_cli.py` | 2A, 2B | — |

### WP 2.0: line versioning

Owner decision of Dec 4: `Line` nodes are versioned like `Value` nodes (SPEC §7.3, §7.7), because the SHP-004 change edits a tally line.

- Ingest: Line key `…/line/<no>@1`, properties `no`, `rev` 1, `current` true.
- Ground truth: `changes.json` gains `changed_lines` and `stale_lines` per change, computed from the generator model and `lineage.AGGREGATE`.

Acceptance:
- [x] Exactly one current `Line` per document and line `no` (integrity query in `docs/queries.cypher`)
- [x] `changes.json` lists, for SHP-004, the changed tally line and the packing-list line that becomes stale
- [x] Committed store rebuilt and equal to a fresh build

### WP 2A: checks

- `run_checks(store, shipment_ref=None) -> list[Finding]` implementing C1–C4 (SPEC §7.6), each as one named Cypher statement exported in `QUERIES: dict[str, str]`.
- Fill `path_node_keys` and `path_edge_ids` from the query's path; build `message` from a fixed template per check.
- De-duplicate: C1 wins over C2 for the same value.
- `persist_findings(store, findings)`: replace the shipment's open `Finding` nodes in one transaction (FR-15).

Acceptance:
- [x] Planted errors in SHP-003 and SHP-005 are all found with the right check id, document and field
- [x] SHP-001, 002, 004, 006 give zero findings
- [x] Every finding's path starts or ends at its `about_key` and contains only existing nodes
- [x] All checks for one shipment run in under 100 ms

### WP 2B: change engine

- `receive_change(store, shipment_ref, text) -> ChangeResult`: SPEC §7.7 steps 1–3, one transaction.
- `apply_corrections(store, shipment_ref) -> CorrectionResult`: step 5, one transaction; the corrected raw value is rendered in the target document's own format via `labels.py`.
- A change with no differing field is a no-op and says so.
- `rollback` on any error; store unchanged.

Acceptance:
- [x] The three scenario changes each produce exactly the stale set in `fixtures/expected/changes.json` (via 2A's C1, or a local copy of the C1 query if 2A is not merged yet)
- [x] After `apply_corrections`, zero open findings and exactly one current value per document and field, and one current line per document and line `no`
- [x] SHP-004: after corrections the packing list's current lines equal the tally's current lines (normalised), and the replaced lines remain reachable by `SUPERSEDES`
- [x] Superseded values remain, reachable by `SUPERSEDES`
- [x] Fault injection: a statement that fails mid-transaction leaves `graph.json` byte-identical
- [x] Applying the same change twice changes nothing the second time

### WP 2C: evaluate and CLI

- `python -m shipset check [--shipment REF] [--json]`: table or JSON; exit code 1 if any error-severity finding.
- `python -m shipset evaluate`: runs on a temporary copy of the store; prints the table of SPEC §10.1 and §10.2; exit code 1 if any target is missed.
- `build` also runs the checks and persists the findings (FR-15), so the committed store holds the planted findings for an agent to query.

Acceptance:
- [x] `evaluate` prints recall 100%, false positives 0, scenarios 3 of 3
- [x] `evaluate` leaves `data/store/` untouched (hash before and after)

**Gate 2:** `python -m shipset evaluate` passes. `data/store/` rebuilt and clean.

Gate 2 passed on Dec 4: recall 4 of 4, 0 false positives, 3 of 3 scenarios exact, 0 open findings after corrections. The committed store holds the 4 planted findings. Corrections only touch values and lines made stale by a received change; a conflict below a corrected value stays reported as C2.

---

## Phase 3: API and web page

| WP | Owns | Depends on | Parallel with |
|---|---|---|---|
| 3A API | `shipset/api.py`, `shipset/views.py`, `tests/test_api.py` | Gate 2 | 3B (against the API contract in SPEC §7.8) |
| 3B Web page | `web/**` | SPEC §7.8, §7.9 | 3A |

### WP 3A: API

- All endpoints of SPEC §7.8. `views.py` holds the Cypher that shapes a shipment graph: documents, current values, lineage; `?history=1` adds superseded values and `SUPERSEDES`.
- One `GraphStore` for the process; no other writer.
- `POST /api/reset` rebuilds from fixtures in place and reopens the store.
- Errors are JSON `{error, detail}` with a sensible status code.

Acceptance:
- [x] Contract tests for every endpoint with FastAPI's test client on a temp store
- [x] Full flow test: reset → change → findings → corrections → zero findings
- [x] `GET /api/shipments/{ref}/graph` under 200 ms
- [x] While the server runs, `relate -d data/store --read-only=live` sees a change after it is applied

### WP 3B: web page

- Layout and behaviour of SPEC §7.9, plain JavaScript modules. (Built with vendored Cytoscape; replaced on Dec 4 by the lineage-cards view, see the note after Gate 5.)
- Document nodes as compound parents of their value nodes; lineage edges with arrows towards the source.
- Finding click: highlight path, dim the rest, detail panel with message, values and the Cypher text.
- Change dialog prefilled from the scenario file; corrections button; reset button.
- State after each action is re-fetched from the API, never assumed.

Acceptance:
- [x] Loads with no console errors and no external requests
- [x] SHP-003 shows its planted findings; clicking each highlights a connected path
- [x] SHP-001 change flow works end to end by mouse only
- [x] Readable at 1280×720; graph of one shipment fits without scrolling

**Gate 3:** SPEC §11 criteria 1, 3 and 4 pass by hand in a browser.

Gate 3 passed on Dec 4. Playwright Edge opened six shipments in a clean Windows clone after a
runtime-only install and completed the SHP-001 flow by mouse in 0.48 s with no open findings.
The independent review also confirmed that a line-only SHP-004 change can be corrected in the
page. The live CLI read saw the new seal while the server was running. Six graph requests with
five open C1 findings took at most 45.2 ms. All 745 tests passed, Ruff was clean, evaluation met
every SPEC §10.1 target, and two builds matched the committed store byte for byte.

---

## Phase 4: demo features

Independent packages; cut from the bottom if time is short.

| WP | Owns | Priority | Acceptance |
|---|---|---|---|
| 4A Propagation animation | `web/ripple.js`, hook in `web/app.js` | Must for the video | After a change, highlight advances one hop at a time from the source value to each stale value; total under 4 s |
| 4B Text-search panel | `shipset/search.py`, endpoint in `api.py`, `web/search.js`, `tests/test_search.py` | Should | For each scenario, panel lists the documents containing the old value beside the graph answer; README table filled from `evaluate` |
| 4C `shipset diff` | `shipset/diff.py`, `cli.py` (`diff`), `tests/test_diff.py` | Should | After the SHP-001 flow, output shows old and new seal number as removed and added lines; works without any git configuration |
| 4D MCP guide | `docs/mcp.md`, README section | Should | Commands tested: `relate serve -d data/store --mcp stdio --read-only`; a `.mcp.json` example; three questions with the Cypher an agent would run; verified with one real agent session |
| 4E Scale test | `tests/test_scale.py` (marked slow) | Could | 200 shipments: build and all checks under the NFR-4 limits |

| 4F `shipset ask` (optional, needs a key) | `shipset/ask.py`, `cli.py` (`ask`), `requirements-ask.txt`, `.env.example`, `tests/test_ask.py`, README section | Could; start only when 4A–4D are done or cut | See below |

### WP 4F: `shipset ask`

Requirement and constraints: SPEC FR-17. Budget 4 hours; stop and cut at 5.

1. **Compatibility check (1 hour, decides go or no-go).** In a scratch folder: `relate serve -d <copy of store> --bolt 7687 --read-only --auth none`, connect with the `neo4j` Python driver, run one query, then run `neo4j-graphrag`'s text-to-Cypher retriever against it. Record the result in `docs/relate-notes.md`. If the driver or the library fails against Relate, use the fallback in FR-17 or cut the package.
2. **Implement** `ask(question) -> AskResult(cypher, rows, answer)`: schema from the store, question to Cypher, run read-only, answer from the rows only.
3. **CLI** `python -m shipset ask "..."` prints Cypher, rows, then the answer.

Acceptance:
- [x] Without the extra installed or without a key: exit code 2 and a one-line hint; `pytest -q` still green with the extra absent
- [x] With a key: three README questions return a correct answer with the Cypher shown (for example "Which documents of SHP-003 disagree on net weight?")
- [x] A question the graph cannot answer returns "no rows", not an invented answer (fake-model scratch-store test)
- [x] Tests use a fake model; no test calls a real API
- [x] The key appears in no log, no file in the repo and not in `data/store/`
- [x] README states provider, model and where to enter the key; `.env.example` present; `.env` git-ignored
- [ ] Demonstrated in the video, or removed from the README

**Gate 4:** 4A done; each other package either done or explicitly cut and removed from the README.

Gate 4 review on Dec 4: 4A–4D passed. The propagation and search views are captured in
[ripple](screenshots/ripple.png) and [text search](screenshots/text-search.png). The optional
4E scale test is cut: the 200-shipment build took 64.26 s, exceeding the 10 s limit; checks
took 2.385 s for all 200 (limit 5 s) and 77.7 ms for one shipment (limit 100 ms). This is
not a pass for 4E. The strict test candidate is archived outside the repository for reuse.

4F implementation and keyed acceptance passed: the three README questions returned six
shipments, all nine SHP-001 document types, and the two open SHP-003 findings, with Cypher
and rows shown. The eight store file hashes stayed unchanged during live checks. The
compatibility probe succeeded with the Neo4j 6.4.1 driver and Bolt 5.4, and with GraphRAG
1.24.0 when given an explicit schema; default schema discovery requires `apoc.meta.data`,
which Relate does not provide. Details are in [Relate notes](relate-notes.md). The owner-made
video demonstration remains unchecked and is scheduled for Phase 6; Gate 4's implementation
review is complete, with that submission condition still pending.

---

## Phase 5: hardening and documentation

| WP | Owns | Deliverable |
|---|---|---|
| 5A Fresh clone | `scripts/fresh_clone_check.ps1`, `scripts/fresh_clone_check.sh` | Full run of SPEC §10.3 on a clean folder; fix whatever it finds |
| 5B README and docs | `README.md`, `docs/queries.cypher`, `docs/relate-notes.md` | Official template complete; evaluation table; screenshots; "no API key"; pinned version; contest-period statement; AI-assistance disclosure; third-party list |
| 5C Review | whole repo, read-only then fixes | Independent review against SPEC §8, §9, §11; search for real names or secrets; licence files present |

**Gate 5 (release candidate):** every item of SPEC §11 ticked; `git status` clean after a full run of the fresh-clone script; store rebuilt to the pristine demo state and committed.

Gate 5 reviewed on Windows against `95fce53`; the subsequent Gate 5 commit records this evidence
and changes documentation only. SPEC §11 evidence:

1. A clean local clone with runtime-only dependencies served the page with six shipments.
2. The Relate 1.5.0 CLI counted six shipments in that clone before a build.
3. Evaluation found 4 of 4 planted errors, zero false positives and all three exact stale sets.
4. The SHP-001 mouse-only change and correction took 2.51 seconds and left zero findings.
5. The CLI diff on that same changed clone showed the old and new seal values.
6. Independent verification passed 765 tests and Ruff; one Starlette TestClient deprecation warning remains.
7. The README documents the required template topics, setup, store, key requirements and disclosures.
8. Shipped documents and fixture data are synthetic; research retains attributed public citations.
   A scan of 254 unique non-environment historical blobs found no matches for the reviewed secret patterns.

The public Gate 4 clone passed a full fresh-clone run; the local 5A candidate passed on Windows
Python 3.9–3.13 and Git Bash. Linux and macOS were not physically verified. The standard build
took 0.28 and 0.29 seconds in two runs; all eight store files matched the committed pristine store.
The optional 4E scale package was cut; the separate 200-shipment probe recorded checks under five
seconds. A fresh public clone of `d6ffe82` passed runtime-only pre-build query and serve,
two deterministic builds, check, evaluation, pytest and Ruff, with a clean checkout afterwards.

**Post-Gate 5 UI change (Dec 4).** The Cytoscape view was replaced by lineage cards (SPEC §7.9):
documents as cards with readable value rows in columns by lineage depth, connectors per document
pair, row-to-row traces on hover, and a plain-language guidance bar. Cytoscape is no longer
vendored. Checked in Edge at 1280×720 against the real server: all six shipments load; both
SHP-003 findings highlight their paths, including C3 lines; the SHP-001, SHP-002 and SHP-004
change and correction flows end with zero open findings; no console errors and no request
leaves 127.0.0.1; Reset demo leaves `data/store/` unchanged. pytest, Ruff and evaluation pass.
README screenshots were retaken from the new page.

---

## Phase 6: video and submission

Owner: you. Script and checklist are in `research/recommendation.md`.

- [ ] Owner: add topics `relate`, `relate-neo4j-hackathon`, `relatedb`
- [ ] Record at 1280×720 following the script; under 2:00; upload unlisted but viewable without login
- [ ] Devpost form: mode Directory; Relate capabilities used; third-party and AI tools
- [ ] Submit by the evening of Dec 11; reopen the repo link and video in a private window to confirm

---

## Briefing template for an implementation subagent

```
Implement work package <id> of Shipset in C:\neo4j.
Read first: docs/SPEC.md (sections <…>), docs/PLAN.md (your package), CLAUDE.md.
You own only: <files>. Do not edit anything else; report if you need a change elsewhere.
Contracts you must not change: SPEC §7.5.
Done means: every acceptance box of your package passes, plus
  .venv\Scripts\python -m pytest -q   and   .venv\Scripts\python -m ruff check .
Do not commit or push.
Report: what you built, commands run with results, deviations from the SPEC,
anything you could not verify, and any Relate behaviour worth adding to docs/relate-notes.md.
```

## Traceability

| Requirement | Package |
|---|---|
| FR-1 | 1A |
| FR-2, FR-3, FR-12, FR-13 | 1D |
| FR-4, FR-15 | 2A |
| FR-5, FR-6 | 2B |
| FR-11 | 2C |
| FR-7, FR-16 | 3A, 3B |
| FR-8 | 3B, 4A |
| FR-9 | 4C |
| FR-10 | 4B |
| FR-14 | 4D |
| FR-17 | 4F |
| NFR-1, NFR-2 | 5A |
| NFR-3, NFR-7 | 1D |
| NFR-4 | 2A, 3A, 4E |
| NFR-5 | 2B |
| NFR-6, NFR-8, NFR-9 | 5C |
| NFR-10 | 0.1, 5B |
