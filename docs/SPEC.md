# Shipset: specification

Status: agreed baseline, 2026-12-04. Owner decisions are final unless this file is changed. The phased work breakdown is in [PLAN.md](PLAN.md). Research behind the choice is in [`research/`](../research/).

## 1. Product

**One line.** When one booking detail changes, Shipset shows which export documents are now wrong, why, and what each should say.

**User.** The documentation clerk at a small exporter who prepares the document set for each container: commercial invoice, packing list, shipping instruction, draft bill of lading, health certificate.

**Problem.** The same facts (container number, seal number, weights, consignee, vessel, ports) are repeated across five or more documents. A late change to a source fact is applied to some documents and missed in others. The cost is an amendment fee, a delayed release, or a refused document set.

**Why a graph.** The answer to "what is now wrong?" is a path: from the changed source value, along "was copied from" links, to every document that still states the old value. That path is also the explanation shown to the user.

**Contest fit.** Relate by Neo4j Hackathon, theme "Context, connected" (https://relate.devpost.com/). Deadline Dec 11, 2026 6:00pm PST (09:00 Dec 12, Vietnam).

## 2. Scope

**In scope**

- Ingest a shipment's documents from structured text fixtures into a Relate store.
- Record, for every stated value, where it was copied from.
- Four checks: stale value, conflict between documents, totals that do not add up, invalid container number.
- Apply a source change and the resulting corrections as transactions, keeping history.
- A local web page: live graph, findings list, path highlight, change flow, text-search comparison.
- A command-line interface for build, check, serve and diff.
- Read-only access for a coding agent through Relate's MCP server.

**Out of scope**

- Scanned documents, PDF, OCR, Excel input.
- Any LLM or embedding model in the core application. The one exception is the optional `shipset ask` command (FR-17), which is off unless the user supplies a key and is never required by any other feature.
- Letter-of-credit terms, customs tariff logic, real carrier integrations.
- Multi-user accounts, authentication, deployment to a server.
- Real company data of any kind.

## 3. Verified technical baseline

Everything in this table was run on Windows 11 with Relate 1.5.0 and Python 3.13 on 2026-12-04, unless marked.

| Fact | Consequence for the design |
|---|---|
| `pip install relate-db` gives 1.5.0 with a Windows wheel | Python owns the store |
| A Python connection can only be used on the thread that opened it (`ProgrammingError` otherwise) | All store access goes through one worker thread (`GraphStore`, §7.2) |
| `conn.execute("BEGIN")` is a parse error in Python | Transactions use `conn.autocommit = False`, `conn.commit()`, `conn.rollback()` |
| `RELATE_SNAPSHOT_FORMAT=json` on first create gives a store with one `graph.json` | Store is text and reviewable |
| `graph.json` is written only at checkpoint; `conn.flush()` forces one; `close()` also does | Call `flush()` after every committed change |
| `graph.json` is a single line | Plain `git diff` is unreadable; `shipset diff` pretty-prints (FR-9) |
| A directory store can be opened with `--read-only` and `--read-only=live` while Python holds it for writing; the reader sees committed writes | CLI and MCP can explore beside the running app |
| A second writable open fails with exit code 5 (`storage locked`) | One writer process only: the app |
| A cloned store opens read-only **only if** `.relate.lock`, `.relate.writer`, `.relate/` and `wal/` (with its own markers) are present | Commit the whole store directory; never ignore those files |
| Git line-ending conversion touches store files on Windows | `.gitattributes`: `data/store/** -text` |
| Uniqueness constraints are enforced (`IntegrityError`) | Every node type has a unique `key` |
| `cursor.graph()` returns de-duplicated nodes and relationships of a result, including paths | Path highlight needs no extra bookkeeping |
| Full-text index + `SEARCH ... (FULLTEXT INDEX ...)` works; quoted phrase queries are a syntax error (https://relatedb.ai/docs/guides/cypher/full-text-and-hybrid-search.md) | Text-search panel uses single terms |
| `relate serve --mcp stdio --read-only` answers `tools/list` and `read_cypher` on the store | Agent access with no code of ours |
| Two-hop matches slow sharply when a node has 256+ outgoing relationships (issue #1163, https://github.com/relatedb/relate/issues; not reproduced locally) | No hub nodes: fields are properties, not nodes |
| MCP `write_cypher` with `CREATE ... RETURN` returns empty rows (issue #1134; not reproduced locally) | MCP is read-only in this project |
| No APOC, no graph-algorithms library (https://relatedb.ai/docs/reference/cypher/differences-from-neo4j.md) | Plain Cypher only |

## 4. Technology stack

| Layer | Choice | Version | Licence | Why |
|---|---|---|---|---|
| Graph store | Relate, directory store, JSON codec | 1.5.0 (pinned) | Apache-2.0 | Required by the contest; mode justified in §7.1 |
| Language | Python | 3.9+ (developed on 3.13) | — | `relate-db` minimum |
| Engine binding | `relate-db` | 1.5.0 | Apache-2.0 | In-process, no server |
| Web server | FastAPI + Uvicorn | Python-version-dependent pins in `requirements.txt` | MIT / BSD-3 | Small, typed, testable |
| Graph view | Document cards drawn as HTML with SVG connectors (`web/lineage.js`) | — | — | Each value is a readable row; no graph library; works offline |
| Front end | One HTML page, plain JavaScript modules, no build step | — | — | Nothing for judges to compile |
| Tests | pytest | current | MIT | — |
| Lint/format | ruff | current | MIT | — |
| CLI for judges | `relate` binary | 1.5.0 | Apache-2.0 | Explore the committed store |

Not used, and why: Neo4j NVL (licence restricts it to Neo4j's commercial products, https://neo4j.com/docs/reference/license/nvl/); the browser WASM build (cannot open a directory store, https://relatedb.ai/docs/reference/api/wasm.md); any LLM in the core (see `research/ideas.md`); the optional `ask` command (FR-17) is the only place a model is called.

## 5. References

| Reference | Used for | Status |
|---|---|---|
| Relate docs: https://relatedb.ai/docs/llms-full.txt | Cypher, storage, MCP | Read |
| Relate agent skill, installed at `~/.claude/skills/relate/` | Day-to-day syntax | Read; two stale spots listed in `research/pain-points.md` |
| Judge-authored example repos: `johnymontana/relate-book`, `johnymontana/relate-enola`, `relatedb/relate-mistral`, `rvanbruggen/neo4j-relatedb-beergraph` (listed at https://github.com/topics/relate) | README shape judges expect | Contents UNVERIFIED; read before writing the final README |
| DCSA Bill of Lading and Shipping Instruction standard: https://dcsa.org/standards/bill-of-lading, https://github.com/dcsaorg/DCSA-OpenAPI | Field names and which fields a shipping instruction and a transport document share | Field list to be read in Phase 1; repo licence UNVERIFIED, so names are used as vocabulary only, no files copied |
| UCP 600 sub-article 14(d): data "need not be identical to, but must not conflict with" data in other documents (ICC briefing: https://library.iccwbo.org/content/tfb/BRIEFINGS/20241113_TABriefing_No_12_Read_in_Context.pdf) | Justifies comparing normalised values, not raw strings | Wording confirmed via search result, full rulebook not opened |
| ISO 6346 container number check digit (https://en.wikipedia.org/wiki/ISO_6346) | Check C4 | Algorithm from memory; page not opened. Verify against three known-valid numbers in tests |
| UN/LOCODE port codes (https://unece.org/trade/cefact/unlocode-code-list-country-and-territory) | Realistic port fields | Not opened; a handful of well-known codes only |
| Column-level lineage views in DataHub (https://github.com/datahub-project/datahub) and OpenMetadata (https://github.com/open-metadata/OpenMetadata) | Card-and-row layout of the graph view | Design reference only; no code copied |

## 6. Data

### 6.1 Source and licence

All data is **synthetic**, produced by `shipset/generate.py` from a fixed seed (42). Company names, people, vessels, booking numbers and addresses are invented. Port names and codes are real public reference facts. No real document, template or record from any company is used. Fixtures are released under the repo's MIT licence.

### 6.2 Document types

| `type` | `role` | Carries |
|---|---|---|
| `booking_confirmation` | source | booking no, vessel, voyage, ports, ETD, shipper, consignee, notify party |
| `container_seal_notice` | source | container no, seal no |
| `loading_tally` | source | per product: cartons, net kg, gross kg |
| `sales_contract` | source | buyer, product descriptions, unit prices, incoterm |
| `commercial_invoice` | issued | parties, products, quantities, amounts, weights, container, vessel, ports |
| `packing_list` | issued | lines (cartons, net, gross), totals, container, seal |
| `shipping_instruction` | issued | parties, ports, vessel, container, seal, weights, description |
| `draft_bl` | issued | same as shipping instruction, in the carrier's wording |
| `health_certificate` | issued | consignee, product, net weight, container, seal, vessel |

### 6.3 Fixture format

One UTF-8 text file per document under `fixtures/shipments/<ref>/<type>.txt`. Each looks like a simplified document: a header block of `Label: value` lines and, where relevant, a line-item table with `|` separators. **Different document types deliberately use different labels and formats for the same fact** (for example `Container No.: MSKU 123456-7` and `CNTR/SEAL: MSKU1234567 / SL0098123`; `24,500.00 KGS` and `24500 kg`). That is what makes normalisation and the raw/norm distinction real.

### 6.4 Corpus

| Set | Content | Committed |
|---|---|---|
| `fixtures/shipments/SHP-001` … `SHP-006` | Six shipments, nine documents each | Yes |
| Planted errors | `SHP-003` (one conflict, one totals error), `SHP-005` (one invalid container number, one conflict) | Yes |
| `fixtures/changes/*.txt` | Three replacement source documents (new seal number for SHP-001; new vessel and voyage for SHP-002; changed tally for SHP-004) | Yes |
| `fixtures/expected/*.json` | Ground truth: every planted error and, per change, the exact set of values that must be reported stale | Yes |

The SHP-004 tally change alters cartons. `invoice_amount` is copied from the sales contract, which does not change, so it is not reported stale; re-pricing is out of scope.
| Scale set (200 shipments) | Generated on demand for the performance test | No |

### 6.5 Canonical fields

`booking_no`, `vessel`, `voyage`, `port_of_loading`, `port_of_discharge`, `etd`, `shipper`, `consignee`, `notify_party`, `container_no`, `seal_no`, `total_cartons`, `net_weight_kg`, `gross_weight_kg`, `goods_description`, `incoterm`, `invoice_amount`, `currency`. Names follow DCSA vocabulary where one exists.

### 6.6 Normalisation rules

| Kind | Rule | Example |
|---|---|---|
| Identifier | Uppercase, remove spaces and hyphens | `MSKU 123456-7` → `MSKU1234567` |
| Weight, amount | Remove thousands separators and units, fixed 2 decimals | `24,500.00 KGS` → `24500.00` |
| Integer | Digits only | `1,200 CTNS` → `1200` |
| Date | ISO `YYYY-MM-DD` | `05 DEC 2026` → `2026-12-05` |
| Name, address | Uppercase, collapse whitespace, drop punctuation and common suffix variants (`CO., LTD` = `COMPANY LIMITED`) | — |
| Port | Uppercase name; map known aliases to one UN/LOCODE | `HO CHI MINH CITY` → `VNSGN` |

Two values conflict when their `norm` differ. This follows the "need not be identical, must not conflict" principle (§5).

## 7. Architecture

### 7.1 Store

- **Mode:** directory store, JSON codec, at `data/store/`, committed in full.
- **Why:** a directory store can be read by the CLI or an MCP client while the app writes; a `.rl` file cannot. The JSON codec keeps the committed store as text.
- **One writer:** the Shipset process. Everything else opens read-only.
- **Rebuild:** `python -m shipset build` deletes and recreates the store from fixtures. Output is deterministic (NFR-3).

### 7.2 Components

```
fixtures/ ──► generate.py (writes fixtures, seeded)
fixtures/ ──► parse.py ──► normalize.py ──► ingest.py ──┐
                                   lineage.py ─────────►│
                                                        ▼
                                        store.py (GraphStore, 1 worker thread)
                                                        │
                                              data/store/  (Relate, JSON)
                                                        ▲
              checks.py ── Cypher ──────────────────────┤
              change.py ── transactions ────────────────┤
              search.py ── full-text ───────────────────┤
                                                        │
              api.py (FastAPI) ──► web/ (lineage cards page)
              cli.py  (build | check | serve | diff | generate)

relate serve -d data/store --mcp stdio --read-only   (agent, no code of ours)
```

| Module | Responsibility | Depends on |
|---|---|---|
| `models.py` | Dataclasses in §7.5 | — |
| `store.py` | `GraphStore`: open, schema, `read`, `write_tx`, `graph`, `flush`, `close`; all calls marshalled to one thread | relate |
| `schema.py` | Constraints and indexes as Cypher strings | — |
| `generate.py` | Seeded fixture and ground-truth generator | models |
| `parse.py` | Text fixture → `ParsedDocument` | models |
| `normalize.py` | Raw string + field → norm string | — |
| `lineage.py` | The lineage map (§7.4) | — |
| `ingest.py` | `ParsedDocument` → nodes and relationships | store, normalize, lineage |
| `checks.py` | The four checks → `Finding` list; optional persist | store |
| `change.py` | Apply a source change; apply corrections | store, parse, normalize, lineage |
| `search.py` | Full-text lookup for the comparison panel | store |
| `api.py` | HTTP JSON API | all above |
| `cli.py` | Command line | all above |

### 7.3 Graph model

| Label | Key (`key` property, unique) | Other properties |
|---|---|---|
| `Shipment` | `SHP-001` | `ref` |
| `Document` | `SHP-001/draft_bl` | `type`, `role`, `version`, `title` |
| `Value` | `SHP-001/draft_bl/seal_no@1` | `field`, `raw`, `norm`, `rev`, `current` (boolean) |
| `Line` | `SHP-001/packing_list/line/1@1` | `no`, `rev`, `current` (boolean), `description`, `cartons`, `net_kg`, `gross_kg` (normalised), `net_kg_raw`, `gross_kg_raw` |
| `Product` | `PRD-…` | `name` |
| `Party` | normalised name | `name` |
| `Container` | normalised container no | `number` |
| `Finding` | `SHP-001/C1/draft_bl/seal_no@1` (ref, check, then the `about` value key without the ref) | `check`, `severity`, `message`, `status` (`open` or `resolved`), `expected` |
| `Change` | `CHG-0001` | `at`, `summary`, `actor` |

| Relationship | Meaning |
|---|---|
| `(Shipment)-[:HAS_DOC]->(Document)` | Document set |
| `(Document)-[:STATES]->(Value)` | The document states this value (current and past) |
| `(Value)-[:DERIVED_FROM]->(Value)` | Copied from; always points upstream, towards a source document |
| `(Value)-[:SUPERSEDES]->(Value)` | Newer revision of the same field in the same document |
| `(Line)-[:SUPERSEDES]->(Line)` | Newer revision of the same line (`no`) in the same document |
| `(Document)-[:HAS_LINE]->(Line)` | Line items |
| `(Line)-[:OF]->(Product)` | Product on the line |
| `(Line)-[:PACKED_IN]->(Container)` | Packing |
| `(Document)-[:NAMES {as}]->(Party)` | Shipper, consignee, notify party |
| `(Finding)-[:ABOUT]->(Value)` | What is wrong |
| `(Finding)-[:EVIDENCE]->(Value)` | What it was compared against |
| `(Change)-[:INTRODUCED]->(Value)` | Values created by a change or by its corrections |
| `(Change)-[:INTRODUCED]->(Line)` | Lines created by a change or by its corrections |

Rules:

- `current = true` on exactly one `Value` per document and field, and on exactly one `Line` per document and line `no`. Superseding sets the old one to `false` in the same transaction. `HAS_LINE`, `OF` and `PACKED_IN` are created for every line revision.
- No node may collect 256 or more outgoing relationships (§3). Fields are properties for this reason.
- Indexes: unique constraint on `key` for every label; range index on `Value.field`; full-text index `value_raw` on `Value.raw`.

### 7.4 Lineage map

`lineage.py` holds one table: for each issued `(document type, field)`, the upstream `(document type, field)` it is copied from. Example rows:

| Issued value | Derived from |
|---|---|
| `shipping_instruction.vessel` | `booking_confirmation.vessel` |
| `draft_bl.vessel` | `shipping_instruction.vessel` |
| `packing_list.seal_no` | `container_seal_notice.seal_no` |
| `commercial_invoice.seal_no` | `packing_list.seal_no` |
| `health_certificate.seal_no` | `packing_list.seal_no` |
| `packing_list.net_weight_kg` | `loading_tally` lines (sum) |
| `commercial_invoice.net_weight_kg` | `packing_list.net_weight_kg` |

Chains are two or three hops deep on purpose. Ingest materialises the table as `DERIVED_FROM` relationships between the current values of one shipment. The table must be acyclic; a test enforces it.

### 7.5 Data contracts

These let modules be built in parallel. Do not change them without updating this section.

```python
@dataclass(frozen=True)
class ParsedLine:
    no: int
    description: str
    cartons: int
    net_kg: str  # raw string as written
    gross_kg: str


@dataclass(frozen=True)
class ParsedDocument:
    shipment_ref: str  # "SHP-001"
    type: str  # one of §6.2
    role: str  # "source" | "issued"
    title: str
    fields: dict[str, str]  # canonical field name -> raw value
    lines: tuple[ParsedLine, ...]


@dataclass(frozen=True)
class Finding:
    key: str
    shipment_ref: str
    check: str  # "C1" | "C2" | "C3" | "C4"
    severity: str  # "error" | "warning"
    field: str
    document_type: str
    says: str  # raw value found
    expected: str | None  # raw value it should be, when known
    message: str  # one sentence, built from a template
    about_key: str  # Value.key
    evidence_keys: tuple[str, ...]
    path_node_keys: tuple[str, ...]  # nodes to highlight, in order
    path_edge_ids: tuple[str, ...]  # relationship element ids to highlight
```

`GraphStore` interface:

```python
class GraphStore:
    def __init__(self, path: str, *, read_only: bool = False): ...
    def read(self, cypher: str, params: dict | None = None) -> list[dict]: ...
    def graph(
        self, cypher: str, params: dict | None = None
    ) -> dict: ...  # {"nodes": [...], "edges": [...]}
    def write_tx(
        self, statements: list[tuple[str, dict]]
    ) -> None: ...  # all-or-nothing, then flush
    def apply_schema(self) -> None: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...
    def transaction(
        self, fn: Callable[[Transaction], T]
    ) -> T: ...  # fn(tx) with tx.read / tx.execute, one transaction, then flush
```

Graph JSON shape (API and `GraphStore.graph`):

```json
{"nodes": [{"id": "4:rl-id:n0", "key": "SHP-001/draft_bl", "label": "Document", "props": {}}],
 "edges": [{"id": "5:rl-id:r0", "source": "4:rl-id:n0", "target": "4:rl-id:n4", "type": "STATES", "props": {}}]}
```

### 7.6 Checks

| Id | Name | Definition | Severity |
|---|---|---|---|
| C1 | Stale value | A current value whose `norm` equals a superseded upstream value, reached by `DERIVED_FROM*1..5` | error |
| C2 | Conflict | Two current values of the same field in two documents of one shipment with different `norm`, where no supersession explains it | error |
| C3 | Totals | Sum of line cartons, net or gross on a document differs from its stated total, or from the upstream document's lines | error |
| C4 | Invalid container number | `container_no` fails the ISO 6346 check digit | warning |

Reference Cypher for C1 (tested locally):

```cypher
MATCH p = (new:Value)-[:SUPERSEDES]->(old:Value)<-[:DERIVED_FROM*1..5]-(v:Value {current: true})<-[:STATES]-(d:Document)
WHERE v.norm = old.norm AND d.key STARTS WITH $shipment
RETURN d.type AS document, v.field AS field, v.raw AS says, new.raw AS should_say, p
```

Reporting rules (decided 2026-12-04, after Phase 1 review), so that each planted error gives exactly one finding:

- **C1 wins**: when C1 and C2 or C3 describe the same `about` value, report C1 only.
- **C2** is reported once per wrong value: about the current value whose `norm` differs from the value it is `DERIVED_FROM` (the downstream copy), with the upstream value as evidence. Two source documents that state the same field with different `norm` (for example `shipper` in the booking confirmation and the sales contract) give one finding about the later document in §6.2 order.
- **C3** gives one finding per document and field, about that document's stated total `Value`. Only current lines count; lines are compared with the upstream document's current lines by `no`. `says` is the stated total; `expected` is null, because the check cannot tell whether the total or a line is wrong. The message gives the line sum and, when lines differ from the upstream document's lines, the line numbers.
- **C4** gives one finding per shipment, about the `container_no` value of the `container_seal_notice`. Issued documents that copy the same number are evidence, not separate findings.

### 7.7 Change flow

1. **Receive** a replacement source document (text).
2. **Parse and normalise** it; compare with the current values of that document.
3. **Transaction A (source change):** for each changed field create a new `Value` (`rev + 1`, `current: true`), a `SUPERSEDES` relationship to the old one, set the old one `current: false`, attach to a new `Change` node. Changed line items (matched by `no`) get new `Line` revisions the same way. Commit, flush.
4. **Check:** C1 now lists every downstream value still carrying the old `norm`.
5. **Transaction B (apply corrections):** for each stale value, upstream first, create its new revision with the corrected raw value in that document's own format, `SUPERSEDES` the stale one, `DERIVED_FROM` the new upstream value, bump `Document.version` once per document, mark findings `resolved`. A document whose totals derive from upstream lines (`lineage.AGGREGATE`) also gets new revisions of every line that differs from the upstream document's current line with the same `no`. The new values and lines hang off a second `Change` node (summary "Corrections for CHG-…"). Commit, flush.

Either transaction fails as a whole. A failure leaves the store as it was.

### 7.8 HTTP API

| Method and path | Returns |
|---|---|
| `GET /api/shipments` | List: ref, document count, open finding count |
| `GET /api/shipments/{ref}/graph` | Graph JSON for the shipment (documents, current values, lineage; `?history=1` adds superseded values) |
| `GET /api/shipments/{ref}/findings` | `Finding` list |
| `POST /api/shipments/{ref}/changes` | Body: `{type, text}`. Runs step 1–4. Returns the change summary and new findings |
| `POST /api/shipments/{ref}/corrections` | Runs step 5. Returns resolved findings |
| `GET /api/search?q=` | Full-text hits on `Value.raw`: document, field, raw |
| `POST /api/reset` | Rebuild the store from fixtures (demo reset) |
| `GET /api/queries` | The named Cypher statements the UI runs, for display |
| `GET /api/shipments/{ref}/scenario` | The scenario change document for this shipment from `fixtures/changes/` (`{type, text}`), or 404 when it has none |
| `GET /` | The web page |

Server binds `127.0.0.1` only.

Response shapes (decided 2026-12-04 for Phase 3, so the API and the page can be built in parallel):

- **Finding JSON**: every field of the `Finding` dataclass (tuples as lists) plus `check_name` (`models.CHECK_NAMES`) and `cypher` (the check's statement from `checks.QUERIES`). Findings come from `checks.run_checks`, sorted as it sorts them.
- **Graph JSON** (`/graph`): current values, the `DERIVED_FROM` edges between them, plus every node and edge on the path of an open finding of that shipment (so a C1 path through a superseded value, or a C3 path through lines, can always be highlighted). Every `path_node_keys` entry of an open finding is a node `key` in the response and every `path_edge_ids` entry an edge `id`. `?history=1` adds all superseded values and `SUPERSEDES` edges.
- **Change JSON** (`POST …/changes`): `{shipment_ref, document_type, change_key, summary, message, noop, fields: [{document_type, field, old, new}], lines: [{document_type, no}], new_findings: [Finding], findings: [Finding]}`.
- **Correction JSON** (`POST …/corrections`): `{shipment_ref, change_key, message, noop, fields: [...], lines: [...], skipped: [{document_type, field, message}], resolved: [Finding], findings: [Finding]}`.
- **Errors**: `{error, detail}`; 404 unknown shipment or route, 400 for a document that does not parse, has the wrong type for `type`, or is not a source document of that shipment; 500 otherwise.

### 7.9 Web page

Header: shipment tabs with open-finding counts, engine version, actions. Below it a guidance bar that says in plain language what the current state means and what to do next. Centre: lineage cards. Right: findings list and detail panel.

- Each document is a card in a column by lineage depth (sources on the left). Each value is a row with its field name and raw value; lines sit in a "Lines" section of their card; a superseded value on a finding path shows as a struck-through "previous" row under the current one. Long cards collapse to key rows with "+N more fields"; rows on an open finding are always shown.
- By default one connector per document pair, its width set by the number of copied values. Hovering a row traces its `DERIVED_FROM` chain upstream and downstream row to row; clicking pins it.
- Clicking a finding highlights its `path_node_keys` and `path_edge_ids` and dims the rest; the detail panel shows the sentence, the values, and the Cypher that produced it.
- "Receive change" opens a text box prefilled from `fixtures/changes/`; submitting animates the stale C1 paths outward, one hop at a time.
- "Apply corrections" turns the corrected rows and their lineage green and lists old → new values.
- "Text search" panel: the same question answered by full-text search, shown beside the graph answer.
- Works at 1280×720 for recording. No external network requests and no graph library.

## 8. Functional requirements

| Id | Requirement | Priority |
|---|---|---|
| FR-1 | `python -m shipset generate` writes fixtures and ground truth deterministically from seed 42 | Must |
| FR-2 | `python -m shipset build` creates `data/store/` from fixtures with schema, documents, values, lines and lineage | Must |
| FR-3 | Every issued value has a `DERIVED_FROM` path to a source value, per the lineage map | Must |
| FR-4 | Checks C1–C4 return `Finding`s with the path to highlight | Must (C1–C3), Should (C4) |
| FR-5 | A replacement source document produces a `Change`, superseded values and C1 findings in one transaction | Must |
| FR-6 | Corrections are applied in one transaction and resolve the findings; history is kept | Must |
| FR-7 | The web page shows the shipment graph and highlights the exact path of a selected finding | Must |
| FR-8 | The web page runs the change flow end to end with visible propagation | Must |
| FR-9 | `python -m shipset diff` prints a readable before/after of `data/store/graph.json` against the last git commit | Should |
| FR-10 | Text-search comparison panel | Should |
| FR-11 | `python -m shipset check [--shipment REF] [--json]` prints findings; exit code 1 when any error exists | Must |
| FR-12 | The committed store opens with `relate -d data/store --read-only` on a fresh clone | Must |
| FR-13 | `docs/queries.cypher` holds at least eight named queries judges can paste into the CLI | Must |
| FR-14 | README documents MCP use: `relate serve -d data/store --mcp stdio --read-only` with three example questions | Should |
| FR-15 | Findings are persisted as `Finding` nodes so an agent can query them | Should |
| FR-16 | `POST /api/reset` restores the demo state | Must |
| FR-17 | Optional `python -m shipset ask "<question>"`: natural-language question answered from the store with an LLM, using the `neo4j-graphrag` library against `relate serve`. Prints the generated Cypher, the rows and the answer. Read-only. Needs the user's own key | Could |

### FR-17 constraints

- **Optional extra.** Installed with `pip install -r requirements-ask.txt`; nothing else imports it. Without the extra or without a key, `ask` exits 2 with one line saying what to install and which variable to set. Every other command and the web page work unchanged.
- **Key handling.** Read from an environment variable only; `.env.example` documents the name; `.env` is git-ignored; the key is never logged or written to the store.
- **Provider and model** are stated in the README with where to enter the key, as the contest rules require (https://relate.devpost.com/rules). Provider choice is made in the work package, after the compatibility check.
- **Read-only.** `ask` starts or connects to `relate serve -d data/store --bolt <port> --read-only` on loopback and can never write.
- **Grounded output.** The answer is shown together with the Cypher and the rows it came from. If the generated Cypher fails or returns nothing, say so; do not answer from the model alone.
- **Unverified premise.** That `neo4j-graphrag` runs against `relate serve` unmodified comes from the v1.4.0 release notes (https://github.com/relatedb/relate/releases) and has not been run here. The work package starts with a one-hour compatibility check; if it fails, the fallback is a small text-to-Cypher call over the schema from `get_schema`, or the feature is cut.
- **Video.** If `ask` ships, it must be shown working in the demo video (contest rule for keyed features). If it is not in the video, remove it from the README.

## 9. Non-functional requirements

| Id | Requirement | Measure |
|---|---|---|
| NFR-1 Reproducibility | Fresh clone to first result in two commands, no API key, no network after `pip install` | `scripts/fresh_clone_check.ps1` passes |
| NFR-2 Platform | Windows 11, macOS, Linux; Python 3.9–3.13 | Tests pass on Windows; no OS-specific paths in code |
| NFR-3 Determinism | Two consecutive `build` runs give byte-identical `graph.json` | Test |
| NFR-4 Performance | `build` under 10 s; all checks for one shipment under 100 ms; graph endpoint under 200 ms; checks for the 200-shipment set under 5 s | Test with timers |
| NFR-5 Integrity | A failed change leaves the store unchanged; exactly one current value per document and field at all times | Tests |
| NFR-6 Safety | Server binds loopback only; MCP is read-only; no real data; no secrets in the repo | Review |
| NFR-7 Size | Repo under 20 MB; store under 5 MB | Check |
| NFR-8 Explainability | Every finding carries the Cypher that produced it and the path; no generated text beyond fixed templates | Review |
| NFR-9 Maintainability | `ruff check` clean; modules follow §7.2 boundaries; public functions have docstrings | CI-style script |
| NFR-10 Version pinning | Relate 1.5.0 stated in README and `requirements.txt`; a startup check warns on a different engine version | Test |

## 10. Evaluation

### 10.1 Correctness against ground truth

`fixtures/expected/` is produced by the generator, independently of the checks.

| Metric | Target |
|---|---|
| Planted errors found (recall) | 100% |
| Findings on clean shipments (false positives) | 0 |
| For each scenario change: reported stale set equals expected set exactly | 3 of 3 |
| After corrections: open findings for that shipment | 0 |

`python -m shipset evaluate` prints this table; the test suite asserts it.

### 10.2 Comparison with text search

For each scenario change, run full-text search for the old value. Report: documents found (expected: the same documents), authority identified (expected: no), corrected value proposed (expected: no). This is an honest, narrow claim: search finds where a string is, the graph says which statement is the source and what follows from it. It is shown in the UI and in the README as a small table.

### 10.3 Reproducibility

`scripts/fresh_clone_check.ps1` and `scripts/fresh_clone_check.sh` clone into a temporary folder, install runtime dependencies, query and serve the committed store before building, then install development dependencies, build twice, check findings, evaluate, run pytest and Ruff, and verify a clean checkout.

### 10.4 Rubric self-check (before submission)

| Criterion | Evidence to point at |
|---|---|
| Relate and connected context (30) | C1 path query; transactions; committed store; `docs/queries.cypher`; MCP section |
| Functionality (25) | Evaluation table; change flow in the video |
| Usefulness (20) | README problem statement with cited costs |
| Documentation (15) | Template sections; fresh-clone script; pinned version |
| Creativity (10) | Domain; raw-versus-norm lineage |

## 11. Acceptance criteria for the whole product

1. On a fresh clone on Windows: `pip install -r requirements.txt`, then `python -m shipset serve` opens a page showing six shipments.
2. `relate -d data/store --read-only -c "MATCH (s:Shipment) RETURN count(s) AS n"` returns 6 on that clone without running `build`.
3. `python -m shipset evaluate` reports 100% recall, 0 false positives, 3 of 3 scenarios exact.
4. In the page, selecting SHP-001, receiving the seal-number change and applying corrections takes under 30 seconds and ends with no open findings.
5. `python -m shipset diff` after step 4 shows the old and new seal numbers.
6. `pytest` passes; `ruff check` is clean.
7. The README follows the official template and states mode, reason, model, setup, data location, "no API key", AI assistance and what was built in the contest period.
8. No real company or personal data anywhere in the repo.

## 12. Risks

| Risk | Likelihood | Response |
|---|---|---|
| Parsing nine layouts takes too long | Medium | Fixtures are generated by us; parser and generator share the label table. Cut to six document types if Phase 1 overruns |
| Relate behaves differently from the docs | Medium | §3 was tested; any new construct is tried in a scratch store first; findings go into `docs/relate-notes.md` |
| Judges use a newer Relate | Medium | Pin 1.5.0; startup version warning; ask organizers (see `research/recommendation.md`) |
| Graph view cluttered | Medium | Default view hides superseded values and lines; path highlight dims the rest |
| Domain realism questioned | Low | Field names from DCSA vocabulary; conflict rule from UCP 600 14(d) |
| Time | High | Phases 4 "Should" items are cut first; fallback is RelDiff, decided at end of Phase 1 |
