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
| 5 | Hardening and documentation | Dec 10 (done Dec 4) | 4 |
| 7 | From findings to action: insights, Ask v2, what-if, email → change | Dec 5–9 | 24 |
| 6 | Video and submission | Dec 10–11 | 3 |

Phases 0–5 finished on Dec 4, so Phase 7 was added before the video. Phase 6 stays last and records whatever Phase 7 shipped.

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

## Phase 7: from findings to action

Goal: the clerk does not only see what is wrong. They see whether the set is **ready to present**, **preview** a change before it exists, get the **re-issue list** ready to paste, turn a messy **supplier email** into a checked change, and **ask** the graph in plain language with an answer whose citations light up the evidence on the cards. SPEC §2, §7.9–§7.12, FR-17 to FR-27, NFR-11 to NFR-14, §10.5, §11 items 9–12.

**Why this is the wow (keep it in mind while building):**

1. *Answers that point.* Every model sentence carries citations whose `source` is a graph node key, so the answer highlights its own evidence on the cards. Few text-to-Cypher demos can show that.
2. *Time travel by transaction.* What-if runs the real change engine inside a Relate transaction and rolls it back: an exact preview, not a simulation, and `graph.json` stays byte-identical.
3. *The database corrects the model.* Generated Cypher is validated, `EXPLAIN`ed and repaired from the database's own error or empty result, at most three times (CypherGuard).
4. *No key, still useful.* Readiness, re-issue, what-if, suggestion chips and "Edit fields" are deterministic. The model only adds language on top.
5. *An agent that shows its work* (wave 3, owner's decision Dec 4). Sonnet 5.5 plans, calls graph tools in parallel or in sequence, repairs its own Cypher from the database's feedback, and the page streams each step as a chip that lights up its rows. Code holds only the guarantees: read-only, cited, grounded, within budget.

**Scope rule (owner, Dec 4): no feature in this phase is cut or shrunk.** If time runs short, the order of waves decides what lands first; anything unfinished at Gate 7 stays behind its unavailable state, is not claimed in the README, and is listed as remaining work. Do not replace a feature with a smaller one without the owner's agreement.

**Read before any Phase 7 package:** SPEC §7.5 (Phase 7 interfaces), §7.10–§7.12; [`research/ask-and-insight.md`](../research/ask-and-insight.md) (verified API shapes, verified Cypher, probe results, sources); `docs/relate-notes.md`; CLAUDE.md.

### Packages

| WP | Owns | Depends on | Wave |
|---|---|---|---|
| 7A Insights core | `shipset/insights.py`, `tests/test_insights.py`; the `commit` keyword in `shipset/store.py` and the `dry_run` keyword in `shipset/change.py`, with their tests in `tests/test_store.py`, `tests/test_change.py` | — | 1 |
| 7B Template catalogue | `shipset/ask_tools.py`, `tests/test_ask_tools.py`, the "Templates" section of `docs/queries.cypher` | 7A for `readiness`, `reissue_list`, `what_if` only | 1 |
| 7G Email extraction | `shipset/extract.py`, `tests/test_extract.py`, `fixtures/emails/` | — | 1 |
| 7C Ask engine v2 | `shipset/ask.py`, the `ask` section of `shipset/cli.py`, `tests/test_ask.py`, `requirements-ask.txt`, `.env.example` | 7B | 2 |
| 7E API | `shipset/api.py`, `tests/test_api.py` | 7A, 7B; 7C and 7G through the SPEC §7.5 interfaces (fakes in tests) | 2 |
| 7F Web | `web/` (new `web/ask.js`, `web/reissue.js`, `web/preview.js`; edits to `app.js`, `lineage.js`, `ripple.js`, `index.html`, `style.css`) | JSON shapes in SPEC; real endpoints from 7E for the final check | 2 (build against SPEC), 3 (verify against 7E) |
| 7I Ask agent engine | `shipset/ask_agent.py` (new), `shipset/ask.py`, `shipset/extract.py` (model default and thinking only), the `ask` section of `shipset/cli.py`, `tests/test_ask_agent.py` (new), `tests/test_ask.py`, `tests/test_extract.py`, `.env.example`, `requirements-ask.txt` | 7C, 7B | 3 |
| 7J Agent trace: API stream and web | `shipset/api.py`, `tests/test_api.py`, `web/ask.js`, `web/style.css`, `web/index.html` | SPEC §7.10.2–§7.10.3 shapes (fake engine in tests); 7I for the final browser check | 3 |
| 7D Ask evaluation | `fixtures/ask_eval.json`, `shipset/ask_eval.py`, `tests/test_ask_eval.py`, the `evaluate` section of `shipset/cli.py` | 7B, 7I | 4 |
| 7H Docs and video script | `README.md`, `docs/mcp.md`, `research/recommendation.md` (video script, checklist), `docs/screenshots/` | all | 5 |

Waves: 1 and 2 done Dec 4; 3 = Dec 5–6 (7I and 7J in parallel); 4 = Dec 7; 5 and Gate 7 = Dec 8–9. Packages in one wave own disjoint files and run in parallel. `cli.py` has owners in different waves (7C wave 2, 7I wave 3 for `ask`, 7D wave 4 for `evaluate`), never at the same time. Wave 3+ packages are implemented by Codex from the briefs in `briefs/` (not committed) and reviewed by Claude.

### 7A Insights core

1. `GraphStore.transaction(fn, *, commit=True)`: with `commit=False`, run `fn`, then roll back and skip the flush, also when `fn` succeeds. Default behaviour unchanged.
2. `receive_change(..., dry_run=False)`: passes `commit=not dry_run`. Nothing else in the change flow changes.
3. `insights.preview_change`, `readiness`, `reissue_list`, `draft_source_document` per SPEC §7.11. `should_say` for C1/C2 uses the same document-format rendering as corrections (`checks._render(doc_type, field, norm)`; make it public as `render_value` in `checks.py` only if 7A owns that change, otherwise call it as is and report). Readiness and re-issue sentences come from fixed templates.

Acceptance:
- [x] Preview of each of the three scenario changes returns the same stale set as the real change (compare with `fixtures/expected/changes.json`), with `preview: true`
- [x] After 3 previews, every file under the store directory is byte-identical (hash before and after), and the next real change still gets `CHG-0001`
- [x] Readiness on the pristine store: SHP-003 and SHP-005 `blocked`, others `ready`; after the SHP-001 change, SHP-001 `blocked` with `by_check.C1 == 5`; after corrections, `ready`
- [x] Re-issue list after the SHP-001 change: five documents, each with `seal_no` old → new in that document's format; empty after corrections; C3 and C4 items on SHP-003/SHP-005 carry an `action`
- [x] `parse(draft_source_document(...))` equals the graph's current fields plus the replacements, for all four source document types
- [x] No model import anywhere in 7A files; Python 3.9 compatible

### 7B Template catalogue

The eleven tools of SPEC §7.10.1. Start from the verified Cypher in `research/ask-and-insight.md` §3. Each tool: module-level Cypher constant, `input_schema` with `additionalProperties: false`, every property `required`, enums for `ref`, `document_type`, `field`, `check` filled from the store by `tool_definitions(store)`; `"strict": true` on each definition. `run_tool` validates arguments against the enums before running, returns Ask JSON (`route: "template"`, `cypher`, `params`, `rows`, `node_keys`, `path_keys`, fixed-template `answer`). `readiness`, `reissue_list` and `what_if` call `insights` (last step, after 7A). `suggestions(store, ref)` per SPEC §7.10.

Acceptance:
- [x] Each tool has a test on the fixture store with the exact expected rows (for example `copies_of(SHP-001, container_seal_notice, seal_no)` returns the five issued documents; `trace_value(SHP-001, draft_bl, seal_no)` ends at the seal notice with a four-node path: draft B/L, shipping instruction, packing list, seal notice)
- [x] `explain_finding` after the SHP-001 change names the `Change` (`at`, `actor`, `summary`) that superseded the source
- [x] Every `node_keys` and `path_keys` entry is a key present in `GET …/graph?history=1` for that shipment, so the page can highlight it
- [x] Bad arguments (unknown ref, field not on that document) return an `error` status with a fixed sentence, not an exception
- [x] Every tool definition passes a schema check: `type: object`, `additionalProperties: false`, `required` equals the property names
- [x] The tool Cypher statements appear in `docs/queries.cypher` under "Templates" and run with `relate -d data/store --read-only` (with literals substituted)
- [x] No model import; each tool under 200 ms on the fixture store

### 7G Email extraction

`extract_change` per SPEC §7.12, with the schema as a Pydantic model or JSON schema and `output_config.format`. Write five synthetic emails and `fixtures/emails/expected.json`. Invented names only; no real company, person or address. Check that `generate` and `tests/test_generate.py` do not delete or enumerate `fixtures/emails/`; report if they do.

Acceptance:
- [x] Fake-client tests: proposals for each fixture email match `expected.json`, including a dropped "not found in the email" item and an "already current" item
- [x] Quote grounding, field-belongs-to-document, normalisation and ref-mismatch checks are deterministic and tested without a model
- [x] `status()` reports `no_extra` / `no_key` correctly; nothing imports `extract.py` at module level
- [x] One live run (owner's key) on all five emails recorded in `research/ask-and-insight.md` §9 (5 of 5 correct); key never printed

### 7C Ask engine v2

Rewrite `ask.py` to SPEC §7.10. Keep `validate_cypher` and `local_bolt` (make the server long-lived inside `AskEngine`). Remove the hardcoded special cases in `answer_rows`. Router with strict tools from `ask_tools.tool_definitions`; template route in-process; fallback `Text2CypherRetriever` with the explicit enhanced schema, examples from the catalogue and `docs/queries.cypher`, the validating LLM wrapper, `EXPLAIN`, and the repair loop (≤ 3; error text, direction hint on empty rows, unknown literals). Answer call with `search_result` blocks and citations; map citations to `segments[].cites`. Prompt caching on the static system prompt. CLI prints route, Cypher, rows, the answer with `[n]` markers and a numbered key list, attempts and usage; `--json` prints Ask JSON.

Acceptance:
- [x] Fake-client tests cover: template route; fallback route with one repair after an error; repair after empty rows with the direction hint; three failed repairs → `error` status with all attempts; `cannot_answer` → `out_of_scope` with no answer call; empty rows → `no_rows` with no answer call; citations mapped to node keys
- [x] A fake model that returns `CREATE`, `CALL`, `;`, a comment or `LOAD CSV` never reaches the driver
- [x] `pytest -q` green with the extra absent (tests skip or use fakes)
- [x] Live (owner's key): the five §11 item 10 style questions answered with citations; second call shows `cache_read_input_tokens > 0`; results recorded (`research/ask-and-insight.md` §10: six questions plus a repeat, cache read on every call)
- [x] `relate serve` child stops on `close()` and at process exit (test with a real reader; `tasklist` shows none left after the live run)

Gap carried to 7D and Gate 7: warm keyed template answers took 2.6–8.8 s against NFR-12's 4 s median; most of it is answer-call output.

### 7E API

The Phase 7 endpoints of SPEC §7.8. One `AskEngine` per app, created lazily on first `/api/ask`, closed in the lifespan shutdown, `restart_reader()` after `/api/reset`. `ask.py` and `extract.py` imported inside handlers only; `ImportError` or missing key → 503 `ask_unavailable` with the reason.

Acceptance:
- [x] Each endpoint has a test with the exact JSON shape of the SPEC
- [x] `POST …/changes/preview` leaves the store byte-identical (hash check in the test)
- [x] `/api/ask/status` reports each reason; `/api/ask` and `/api/extract` return 503 without the extra or key; with an injected fake engine they return Ask / Extract JSON
- [x] `/api/tools/{name}` works with no key; unknown tool → 404
- [x] The key never appears in any response or log line (test sets a dummy key and scans)

Added in wave 2 and written into the SPEC: `graph?lines=1` for the "Edit fields" form, 502 `bad_gateway` for a failed extraction call, one object from the per-shipment readiness endpoint, and the reader stopped before `/api/reset` replaces the store (Windows file locks).

### 7F Web

SPEC §7.9 Phase 7 additions. Keep the current look (lineage cards, guidance bar). Reuse the existing highlight for citations (`path_node_keys`/`path_edge_ids` style) and the ripple for preview (amber, dashed, banner). No external requests, no new library.

Acceptance:
- [x] Readiness dots on all six tabs; guidance bar sentence; "Why it matters" note
- [x] Ask tab: chips run without a key and highlight rows; with a key, the cited answer, citation chips that lift their row on hover, evidence table, Cypher block with route badge, attempts, usage badge; `no_rows`, `out_of_scope`, unavailable and error states each look deliberate
- [x] Explain button on a finding fills the Ask tab
- [x] Re-issue tab lists the five SHP-001 documents after the change, copies the request text, and empties after corrections
- [x] Change dialog: Document / Email / Edit fields; Preview impact shows the amber ripple and banner; Discard restores the view; Apply runs the real change
- [x] Checked in the browser at 1280×720 on the real server: all flows, no console errors, no request leaves 127.0.0.1 (two store copies, one without a key and one with the owner's key)
- [x] `tests/test_api.py` static-file test updated if new files are served

Answer card: a "not cited" tag marks only a whole sentence with no citation; a cited span and its connecting words count as one sentence.

### 7I Ask agent engine

SPEC §7.10.2 and §7.10.3. New `ask_agent.py` with `agent_tools(store)` and `run_agent(...)`; `AskEngine(..., mode="agent")` default, `mode="router"` runs the existing v2 path unchanged; `ask(question, ref, *, on_event=None)` emits events in both modes. `thinking_for(model)`; default model `claude-sonnet-5-5` in `ask.py` and `extract.py`, both using `thinking_for`. Reuse, do not copy: `validate_cypher`, `inject_limit`, `_unrecognized`, `empty_feedback`, `schema_from_store`, `example_texts`, `build_search_results`, `segments_of`, `copies_result_lines`, `_Usage`, `_create`, the `Reader`, `search.search_values`, `ask_tools.run_tool`/`tool_definitions`. CLI: `--mode agent|router`, prints steps as events arrive.

Acceptance:
- [x] Fake-client tests: one-tool question in 2 model calls; a turn with several parallel `tool_use` blocks gets one user message with one `tool_result` each, in order; a dependent second turn; `run_cypher` error → `is_error` result → repaired call; `run_cypher` with zero rows carries the direction hint; `cannot_answer` → `out_of_scope`; a final answer with no tool call in the run → `out_of_scope`; all tools empty → `no_rows` with suggestions and the model's text not shown; budget of 6 model calls and 16 tool calls enforced; `max_tokens` → not shown; pasted result lines → one reminder turn; citations of unknown sources dropped
- [x] `tool_result` content is `search_result` blocks whose `source` values are node keys; assistant content is appended unchanged (a thinking block from the fake survives into the next request)
- [x] Events: the exact §7.10.3 sequence for a two-turn run, and for router mode
- [x] `thinking_for`: Sonnet 5.5 `between_tools`, Haiku 5.5 `disabled`, other models omitted; no request carries `tool_choice` other than auto
- [x] Router mode: every existing `tests/test_ask.py` test still passes with `mode="router"`
- [x] A fake `run_cypher` with `CREATE`, `CALL`, `;`, a comment or `LOAD CSV` never reaches the driver
- [x] No test calls the real API; `pytest -q` green with the extra absent; ruff clean
- [x] Live (reviewer): the §11 item 10 questions on Sonnet 5.5, results in `research/ask-and-insight.md` (2026-12-04, §12: six agent questions and the router baseline, plus email extraction 5/5 on Sonnet 5.5)

### 7J Agent trace: API stream and web

SPEC §7.8 (`POST /api/ask/stream`, `mode` in the body), §7.9 "Agent trace", §7.10.3. The API runs `engine.ask(..., on_event=...)` on a worker thread and streams Server-Sent Events; validation errors and 503 come before the stream starts. The page reads the stream with `fetch` and a `ReadableStream` reader (EventSource cannot POST), renders the plan and step chips live, groups chips by `turn`, highlights a step's `node_keys` and `path_keys` on hover and click with the existing highlight, then renders the answer card as today. Without a key nothing changes.

Acceptance:
- [x] API tests with a fake engine that emits events: content type `text/event-stream`, events in order, ends with `answer`; an engine exception mid-stream ends with an `error` event carrying no key or traceback; 400/404/503 before the stream; `mode` validated (`agent` or `router`)
- [x] The key never appears in the stream (dummy key scan)
- [x] `/api/ask` still returns plain Ask JSON (with `steps` when the engine gives them)
- [x] Web: plan line, parallel chips grouped under "in parallel", status colours, `run_cypher` chip opens its Cypher, error chip shows the message, chip hover/click highlights its rows, footer "N steps · M tool calls"; a stream that fails mid-way shows a calm error state; no console errors
- [x] Checked in the browser at 1280×720 (reviewer, with 7I and the owner's key): the multi-step question of SPEC §11 item 10 shows parallel chips and a cited answer (2026-12-04, owner's key, real engine on a store copy: two turns, two parallel `reissue_list` chips, cited answer with paragraphs; a `run_cypher` chip opened its Cypher and highlighted its rows; an error chip and an empty chip on the seal question; no console errors, no request off 127.0.0.1. The browser pane only captures part of a 1280×720 page, so the look was checked at the pane's own size.)

### 7K Lineage effects (owner's request, 2026-12-04)

SPEC §7.9 "Link chips", "Blast radius" and "Ripple". Web only: `web/lineage.js`, `web/ripple.js`, `web/app.js` (guidance sentences), new `web/graph-fx.css` loaded by `lineage.js`. No API change; the graph JSON already carries `raw` and `norm`.

Acceptance:
- [x] Hovering a value shows `=`, `≡ <norm>` or `≠` chips on its traced links, clear of the cards (SHP-001 net weight: `≡ 4600.00` across `4600.00`, `4,600.00 KGS`, `4600 kg`)
- [x] Pinning the seal number of the container and seal notice numbers its five copies 1, 2, 2, 2, 3, redraws hop by hop, and the guidance bar reads "feeds 5 values in 5 documents, 3 copy steps deep"
- [x] Preview and Apply of the SHP-001 seal change: comets along the links, "should be RS47882505" callouts, the stale count rising to 5, stale values struck through; no console errors (checked in the browser at 1024×768; 1280×720 is left to the 7J browser check)

### 7D Ask evaluation

`fixtures/ask_eval.json` (at least 30 items per SPEC §10.5, including 6 multi-step), `ask_eval.run(store, *, engine)`, `python -m shipset evaluate --ask [--live] [--mode agent|router|both]`. The fake-model mode scripts each item's expected tool calls (agent: the turns of `tool_use` blocks and a cited final answer; router: the router's choice) so the pipeline, not the model, is tested in `pytest`. The live mode prints the §10.5 table per mode and kind, with cost and latency.

Acceptance:
- [ ] `evaluate --ask` (fake, both modes) passes in `pytest`
- [ ] Router (v2) and agent (v3) recorded live on the same set and model in `research/ask-and-insight.md`
- [ ] Agent mode meets SPEC §10.5 targets, or the gap is reported with the failing items; `graph.json` byte-identical after the run

### 7H Docs and video script

README: Phase 7 features, the ask evaluation table, "LLM and API keys" updated (both keyed features, model, where to set the key, what is sent to Anthropic), screenshots of readiness, Ask with highlight, preview and Re-issue. `docs/mcp.md`: the template questions an agent can ask over MCP. Video script in `research/recommendation.md` updated (draft already there). A keyed feature not in the video is removed from the README.

The [current demo walkthrough](../README.md#try-the-demo-without-an-api-key) starts on one graph with all six shipments. The SHP-001 shortcut opens the seal preview immediately. The 1280×720 screenshots cover the overview, shipment-first Ask evidence, preview, re-issue, and the corrected graph. The [recording script](../research/recommendation.md#demo-video-script-155-target) includes separate takes for keyed Ask and Email.

**Gate 7**

- [ ] All Phase 7 acceptance boxes ticked, or the item is behind its unavailable state and listed as remaining work (no silent cuts)
- [ ] Independent review of the Phase 7 diff (a reviewer that did not write it) against SPEC §7.10–§7.12 and NFR-11 to NFR-14; findings fixed
- [ ] Browser run at 1280×720 of SPEC §11 items 4 and 9–11
- [ ] `evaluate --ask --live` table recorded (item 12)
- [ ] Fresh-clone script passes without the extra (NFR-14); `pytest -q`, `ruff check .`, `evaluate` green
- [ ] Store reset to the pristine demo state; no key, `.env` or real data in the repo

---

## Phase 8: documents from any issuer (added 2026-12-07)

Input contract, normalisation layer, contracts and packages 8A–8E: [document-generalization.md](document-generalization.md).
Order: 8A ∥ 8C, then 8B, then 8D, then 8E.

## Phase 6: video and submission

Owner: you. Script and checklist are in `research/recommendation.md`.

- [x] The public GitHub repo has topics `relate`, `relate-neo4j-hackathon`, and `relatedb`
- [ ] Record at 1280×720 following the script (updated for Phase 7 in 7H); under 2:00; upload unlisted but viewable without login; every keyed feature claimed in the README appears in it
- [ ] Devpost form: mode Directory; Relate capabilities used; third-party and AI tools
- [ ] Submit by the evening of Dec 11; reopen the repo link and video in a private window to confirm

---

## Briefing template for an implementation subagent

```
Implement work package <id> of Shipset in C:\neo4j.
Read first: docs/SPEC.md (sections <…>), docs/PLAN.md (your package), CLAUDE.md.
You own only: <files>. Do not edit anything else; report if you need a change elsewhere.
Contracts you must not change: SPEC §7.5.
Phase 7 only: also read research/ask-and-insight.md (verified API shapes and Cypher; re-run its
probe if your result differs). Build the feature as specified; do not shrink or replace it. If
something cannot be done as written, stop and report with evidence.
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
| FR-17 | 4F, 7C |
| FR-18, FR-27 | 7B, 7H |
| FR-19 | 7C |
| FR-20, FR-25 | 7E, 7F |
| FR-21, FR-22, FR-23 | 7A, 7E, 7F |
| FR-24 | 7G, 7A (draft), 7E, 7F |
| FR-26 | 7D |
| NFR-11 to NFR-14 | 7A, 7C, 7E, Gate 7 |
| NFR-1, NFR-2 | 5A |
| NFR-3, NFR-7 | 1D |
| NFR-4 | 2A, 3A, 4E |
| NFR-5 | 2B |
| NFR-6, NFR-8, NFR-9 | 5C |
| NFR-10 | 0.1, 5B |
