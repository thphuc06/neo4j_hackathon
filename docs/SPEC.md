# Shipset: specification

Status: agreed baseline, 2026-12-04; Phase 7 ("from findings to action": §2, §7.10–§7.12, FR-17 to FR-27, §10.5) added the same day. Owner decisions are final unless this file is changed. The phased work breakdown is in [PLAN.md](PLAN.md). Research behind the choice is in [`research/`](../research/).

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
- **Phase 7, "from findings to action" (added 2026-12-04):** deterministic insight features that need no key (readiness light, re-issue list, what-if preview, template answers), and two optional keyed features built on them (grounded Ask with citations highlighted on the cards; supplier email → proposed change). Full design in §7.10–§7.13; requirements FR-17 to FR-27.

**Out of scope**

- Scanned documents, PDF, OCR, Excel input.
- Any LLM or embedding model in the core application. The exceptions are the two optional keyed modules `shipset/ask.py` (FR-17, FR-19) and `shipset/extract.py` (FR-24). They are off unless the user supplies a key, are imported lazily only inside the `ask`/`extract` handlers of `api.py` and `cli.py`, and no other feature depends on them. Every deterministic Phase 7 feature (readiness, re-issue list, what-if, template answers) works with no key.
- The model deciding anything. The model only routes a question to a query, phrases an answer from rows it was given, or proposes field values that the user must confirm. Findings, readiness and corrections are always computed by Cypher.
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
| Optional: LLM SDK | `anthropic` | 2.17.0 (`requirements-ask.txt`) | MIT | Strict tool use, structured outputs, `search_result` citations, prompt caching (§7.10) |
| Optional: model | Claude Sonnet 5.5, `claude-sonnet-5-5` (any model via `SHIPSET_ASK_MODEL`, e.g. `claude-haiku-5-5`) | — | — | Plans multi-step questions and calls tools in parallel (verified 2026-12-04: six parallel tool calls in one turn, citations from `search_result` blocks in `tool_result`); $2 / $10 per MTok, cache reads $0.10. Owner's choice, 2026-12-04 |
| Optional: text-to-Cypher | `neo4j-graphrag` `Text2CypherRetriever` | 1.24.0 | Apache-2.0 | Fallback route only, over read-only Bolt (§7.10) |
| Optional: Bolt driver | `neo4j` | 6.4.1 | Apache-2.0 | Connects to `relate serve --bolt --read-only` |

Not used, and why: Neo4j NVL (licence restricts it to Neo4j's commercial products, https://neo4j.com/docs/reference/license/nvl/); the browser WASM build (cannot open a directory store, https://relatedb.ai/docs/reference/api/wasm.md); any LLM in the core (see `research/ideas.md`); embeddings and vector search (the questions are structural, and the store has exact keys; a vector index would add a model download and no accuracy); LangChain `GraphCypherQAChain` (pulls a second framework for what `neo4j-graphrag` already does); APOC-based schema discovery (Relate has no APOC, so the schema is passed explicitly). The optional modules `ask.py` and `extract.py` (FR-17 to FR-27) are the only places a model is called.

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
| ICC Banking Commission, Technical Advisory Briefing No. 3 (27 June 2022) | Pain statistic for the readiness light (FR-21): refusal of documents on first presentation is put at 65–80% globally; "conflicting data between documents" is a listed discrepancy; costs are delayed settlement and extra bank fees | PDF read, pages 1–3. Quote at most one short phrase; cite as a range, not as our measurement |
| CypherGuard: Database-Grounded Correction for Reliable Text-to-Cypher (arXiv 2610.41755, 30 Oct 2026) | Repair loop design (FR-19): validate, run, feed the database's error or empty result back, at most 3 repairs; reverse relationship direction on empty results. Reports 88.50% execution accuracy on CypherBench, +25.08 points over same-backbone zero-shot; ablation: execution loop worth 10.78 points, few-shot 6.60 | Abstract and ablation read |
| Neo4j, "Text2Cypher guide" (https://neo4j.com/blog/genai/text2cypher-guide/) | Router design: parameterised query tools first, text-to-Cypher as fallback; few-shot examples; schema with example values | Read |
| CypherBench (arXiv 2412.18702) | Context: zero-shot text-to-Cypher is unreliable (gpt-4o 60.18%) — the reason templates come first | Abstract only (research agent) |
| LlamaIndex `CypherTemplateRetriever`, LangChain `CypherQueryCorrector`, CyVer | Prior art for template routing, direction correction and Cypher validation | Ideas only; no code copied |
| Neo4j LLM Graph Builder (Apache-2.0) "Retrieval information" panel | UI pattern: show the query and the rows behind an answer | Design reference only |
| Claude API docs: tool use (`strict`), structured outputs (`output_config.format`), search-result citations, prompt caching | §7.10 and §7.12 | Each behaviour run live on 2026-12-04 with `anthropic` 2.17.0 (`research/ask-and-insight.md`) |
| `neo4j-graphrag` 1.24.0 source | `Text2CypherRetriever(driver, llm, neo4j_schema, examples, result_formatter, custom_prompt, neo4j_database)` | Installed and imported |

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
              insights.py ── readiness, re-issue, what-if (rolled-back tx) ┤
              ask_tools.py ── template Cypher ──────────┘
                                                        
              api.py (FastAPI) ──► web/ (lineage cards page, Ask / Re-issue tabs)
              cli.py  (build | check | serve | diff | generate | evaluate | ask)
                 │ lazy import, optional key
                 ├─► ask.py ──► Claude (router, cited answer); fallback: neo4j-graphrag ──► relate serve --bolt --read-only
                 └─► extract.py ──► Claude (structured output) ──► proposals → preview → clerk applies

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
| `insights.py` (Phase 7) | Readiness, re-issue list, what-if preview, replacement document from current values. No model | store, change, generate, checks |
| `ask_tools.py` (Phase 7) | Template catalogue: named read-only Cypher + JSON schema per tool; runs a tool against `GraphStore` and returns rows with node keys. No model | store |
| `ask.py` (optional) | `AskEngine`: agent mode (default, §7.10.2) and router mode (v2: router, text-to-Cypher fallback with repair loop, cited answer); Bolt reader | ask_tools, ask_agent, `anthropic`, `neo4j`, `neo4j-graphrag` |
| `ask_agent.py` (optional, Phase 7 wave 3) | The agent loop of §7.10.2: tool definitions for the agent, tool execution, steps, final cited answer. Imported only by `ask.py`; gets the client, store and reader from it | ask_tools, search, ask (helpers) |
| `extract.py` (optional) | Supplier email → proposed field changes (structured output), validated against the graph | `anthropic`, store (read) |
| `ask_eval.py` (Phase 7) | Ask evaluation over `fixtures/ask_eval.json` | ask_tools, ask |

Import rule: no module imports `ask.py`, `ask_agent.py` or `extract.py` at module level (`ask.py` may import `ask_agent.py`). `api.py` and `cli.py` import them inside the handler that needs them and turn `ImportError` or a missing key into the "unavailable" response (§7.10).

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

Phase 7 interfaces (added 2026-12-04; JSON shapes in §7.10–§7.12):

```python
# store.py: one new keyword, default unchanged
def transaction(self, fn, *, commit: bool = True): ...  # commit=False: always roll back, never flush

# change.py: one new keyword, default unchanged
def receive_change(store, shipment_ref, text, *, actor="clerk", now=None, dry_run=False) -> ChangeResult: ...

# insights.py (no model)
def readiness(store, ref: str | None = None) -> list[dict]: ...          # Readiness JSON per shipment
def reissue_list(store, ref: str) -> dict: ...                            # Re-issue JSON
def preview_change(store, ref: str, text: str) -> dict: ...               # Change JSON + "preview": True
def draft_source_document(store, ref: str, document_type: str, fields: dict[str, str],
                          *, lines: dict[int, dict[str, str]] | None = None) -> str: ...
    # lines: {no: {cartons?, net_kg?, gross_kg?}} replaces measures of existing lines (tally email)

# ask_tools.py (no model)
TOOLS: tuple[Tool, ...]                         # Tool: name, description, input_schema, cypher, answer_template
def tool_definitions(store) -> list[dict]: ...  # Claude tool dicts, strict, enums filled from the store
def run_tool(store, name: str, arguments: dict) -> dict: ...  # Ask JSON with route "template", fixed answer
def suggestions(store, ref: str | None) -> list[dict]: ...    # [{text, tool, arguments}]

# ask.py (optional; imports anthropic, neo4j, neo4j_graphrag at module level)
def status() -> dict: ...                       # {available, reason, model, provider}
def thinking_for(model: str) -> dict | None: ...  # the "thinking off" setting for that model (§7.10.2)
class AskEngine:
    def __init__(self, store, store_path, *, client=None, model=None,
                 mode: str = "agent"): ...       # "agent" (§7.10.2) or "router" (v2); client injectable
    def ask(self, question: str, ref: str | None = None, *, mode: str | None = None,
            on_event=None) -> dict: ...          # Ask JSON; mode None = the engine's; on_event(dict)
                                                 # gets each §7.10.3 event; its errors are ignored
    def restart_reader(self) -> None: ...       # after /api/reset
    def close(self) -> None: ...                # stops relate serve

# ask_agent.py (optional; imported only by ask.py)
def agent_tools(store) -> list[dict]: ...       # template tools + run_cypher + search_text + cannot_answer
def run_agent(*, client, model, store, reader, question, ref, usage, on_event=None) -> dict: ...
    # returns the agent part of Ask JSON: status, steps, rows, node_keys, path_keys, answer, notice?

# extract.py (optional)
def status() -> dict: ...
def extract_change(store, ref: str, text: str, *, client=None, model=None) -> dict: ...  # Extract JSON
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
| `GET /api/shipments/{ref}/graph` | Graph JSON for the shipment (documents, current values, lineage; `?history=1` adds superseded values; `?lines=1` adds the current lines of the source documents, for the "Edit fields" form) |
| `GET /api/shipments/{ref}/findings` | `Finding` list |
| `POST /api/shipments/{ref}/changes` | Body: `{type, text}`. Runs step 1–4. Returns the change summary and new findings |
| `POST /api/shipments/{ref}/corrections` | Runs step 5. Returns resolved findings |
| `GET /api/search?q=` | Full-text hits on `Value.raw`: document, field, raw |
| `POST /api/reset` | Rebuild the store from fixtures (demo reset) |
| `GET /api/queries` | The named Cypher statements the UI runs, for display |
| `GET /api/shipments/{ref}/scenario` | The scenario change document for this shipment from `fixtures/changes/` (`{type, text}`), or 404 when it has none |
| `GET /api/shipments/{ref}/readiness` | Phase 7, no key. One Readiness JSON object (§7.11) for that shipment |
| `GET /api/readiness` | Phase 7, no key. Readiness JSON for every shipment, for the header tabs |
| `GET /api/shipments/{ref}/reissue` | Phase 7, no key. Re-issue JSON (§7.11): per document, the fields to change and a request text |
| `POST /api/shipments/{ref}/changes/preview` | Phase 7, no key. Same body as `POST …/changes`. Runs the change and checks inside a transaction that is always rolled back; returns Change JSON plus `"preview": true`. The store is byte-identical afterwards |
| `POST /api/shipments/{ref}/changes/draft` | Phase 7, no key. Body `{document_type, fields: {field: raw}, lines?: {"<no>": {cartons?, net_kg?, gross_kg?}}}`. Returns `{type, text}`: the replacement source document rendered from the current graph values with the given fields replaced (§7.11) |
| `GET /api/ask/status` | Phase 7. `{available, reason, model, provider}`; `reason` is one of `ok`, `no_extra`, `no_key`, `no_relate_binary` |
| `GET /api/ask/suggestions?ref=` | Phase 7, no key. Up to five suggested questions for the current state, each with the template it routes to (§7.10) |
| `POST /api/ask` | Phase 7. Body `{question, ref?, mode?}` (`mode`: `agent` default, or `router`). Ask JSON (§7.10). 503 with `{error: "ask_unavailable", detail: reason}` when unavailable |
| `POST /api/ask/stream` | Phase 7 wave 3. Same body. `text/event-stream`: one `event: <type>` / `data: <json>` pair per §7.10.3 event as it happens, ending with `answer` (the full Ask JSON) or `error`. Same 400/404/503 rules as `/api/ask`, given before the stream starts |
| `POST /api/tools/{name}` | Phase 7, no key. Runs one template tool with JSON arguments; returns Ask JSON with `route: "template"` and a fixed-template answer. Used by suggestion chips and "Explain" when no key is set |
| `POST /api/extract` | Phase 7, optional key. Body `{ref, text}`. Extract JSON (§7.12). 503 when unavailable; 502 `bad_gateway` when the model call fails or returns output that does not fit the schema |
| `GET /` | The web page |

Server binds `127.0.0.1` only.

Response shapes (decided 2026-12-04 for Phase 3, so the API and the page can be built in parallel):

- **Finding JSON**: every field of the `Finding` dataclass (tuples as lists) plus `check_name` (`models.CHECK_NAMES`) and `cypher` (the check's statement from `checks.QUERIES`). Findings come from `checks.run_checks`, sorted as it sorts them.
- **Graph JSON** (`/graph`): current values, the `DERIVED_FROM` edges between them, plus every node and edge on the path of an open finding of that shipment (so a C1 path through a superseded value, or a C3 path through lines, can always be highlighted). Every `path_node_keys` entry of an open finding is a node `key` in the response and every `path_edge_ids` entry an edge `id`. `?history=1` adds all superseded values and `SUPERSEDES` edges.
- **Change JSON** (`POST …/changes`): `{shipment_ref, document_type, change_key, summary, message, noop, fields: [{document_type, field, old, new}], lines: [{document_type, no}], new_findings: [Finding], findings: [Finding]}`.
- **Correction JSON** (`POST …/corrections`): `{shipment_ref, change_key, message, noop, fields: [...], lines: [...], skipped: [{document_type, field, message}], resolved: [Finding], findings: [Finding]}`.
- **Errors**: `{error, detail}`; 404 unknown shipment or route, 400 for a document that does not parse, has the wrong type for `type`, or is not a source document of that shipment, and for a body or query that fails validation; 502 `bad_gateway` for a failed extraction call; 503 `ask_unavailable`; 500 otherwise.

### 7.9 Web page

Header: shipment tabs with open-finding counts, engine version, actions. Below it a guidance bar that says in plain language what the current state means and what to do next. Centre: lineage cards. Right: findings list and detail panel.

- Each document is a card in a column by lineage depth (sources on the left). Each value is a row with its field name and raw value; lines sit in a "Lines" section of their card; a superseded value on a finding path shows as a struck-through "previous" row under the current one. Long cards collapse to key rows with "+N more fields"; rows on an open finding are always shown.
- By default one connector per document pair, its width set by the number of copied values. Hovering a row traces its `DERIVED_FROM` chain upstream and downstream row to row; clicking pins it.
- **Link chips.** Every traced `DERIVED_FROM` link between two values (hover, pin, or a selected finding) carries a chip that says what the link means, from the values' `raw` and `norm`: `=` copied exactly; `≡ <norm>` the same value written another way (for example `4,600.00 KGS` and `4600 kg` → `≡ 4600.00`; a norm longer than 10 characters shows `≡` alone); `≠` the copy disagrees with its origin. The chip sits in the open space between cards and its tooltip states both raw values. Lines get no chip.
- **Blast radius.** Pinning a value with downstream copies numbers every row it feeds by copy hop (1, 2, 3…) and redraws the links hop by hop. The guidance bar says how far a change would reach: "<Field> in the <document> feeds N values in M documents, K copy steps deep." A value with no copies says where it was copied from.
- **Ripple.** When a change is previewed (amber) or saved (red), a bright comet runs along each link as it is drawn; each stale copy that the ripple reaches is struck through and shows a short "should be <new value>" callout; the guidance bar counts the stale copies reached so far. A stale copy stays struck through, with "Still says X. The source now says Y." as its tooltip, while its finding is shown. `prefers-reduced-motion` turns the comet, callouts and flashes off.
- Clicking a finding highlights its `path_node_keys` and `path_edge_ids` and dims the rest; the detail panel shows the sentence, the values, and the Cypher that produced it.
- "Receive change" opens a text box prefilled from `fixtures/changes/`; submitting animates the stale C1 paths outward, one hop at a time.
- "Apply corrections" turns the corrected rows and their lineage green and lists old → new values.
- "Text search" panel: the same question answered by full-text search, shown beside the graph answer.
- Works at 1280×720 for recording. No external network requests and no graph library.

Phase 7 additions (§7.10–§7.12 define the data behind them):

- **Readiness light** on every shipment tab: green "Ready", amber "Review", red "Not ready", with the open-error count. The guidance bar starts with the readiness sentence. A small "Why it matters" link opens a one-paragraph note with the ICC range (§5) and the caveat that Shipset checks cross-document consistency, not a bank's examination.
- **Right panel tabs:** Findings · Ask · Re-issue.
- **Ask tab:** question box (Enter submits); up to five suggestion chips chosen from the current state; an answer card with the answer text and numbered citation chips after each cited sentence. Hovering a chip lifts that row on the cards; when the answer arrives, every cited row and the lineage between cited rows are highlighted with the existing highlight style and the rest dimmed. Under the answer: an evidence table (the rows), a collapsible Cypher block with a route badge ("Template · trace_value", or "Generated Cypher · 1 repair"), the repair attempts when there were any, and a footer badge "Claude Haiku 5.5 · your key · 1.2 s · 2,340 tokens". "Graph has no rows for this" and "Out of scope" are distinct, calm states with suggestions, never a model guess.
- **Agent trace** (wave 3): the keyed Ask tab uses `/api/ask/stream` and shows the agent's work as it happens, above the answer card. It starts with a "Planning…" line, then the plan sentence. Each model turn is one row of step chips; calls made in the same turn sit side by side under a small "in parallel" label. Each chip shows the tool name and its main arguments (e.g. "readiness · SHP-003"), then the row count and time, with a status colour: ok, empty or error. A `run_cypher` chip opens its Cypher; an error chip shows the database's message, and the next chip shows the repair. Hovering or clicking a chip highlights that step's rows on the cards. The final answer card is the one above; its footer adds "N steps · M tool calls". The prompt asks for plain sentences, but Sonnet 5.5 still writes `**bold**` labels and `- ` bullet lines when it lists several shipments (seen live). The card renders exactly that subset safely: escape first, then `**x**` → bold, lines starting with `- ` → a list, blank lines → paragraphs. Citation chips stay after their span. No other Markdown and no HTML from the model is rendered. With the stream, the first event appears within the first model call.
- **Without a key** the Ask tab says what to set, and chips still work: they call the template tool directly and show the rows and a fixed-template answer, with the same highlight.
- **Explain** button on the finding detail: runs `explain_finding` and shows the cited answer (or the fixed-template answer without a key) in the Ask tab.
- **Re-issue tab:** one block per affected document, with version `vN → vN+1` and its fields `old → new` (struck-through old value, green new value); C3 and C4 items say what to check instead of a value. "Copy re-issue request" copies the fixed-template text to the clipboard. Updates after a change and empties after corrections.
- **Change dialog** gets three modes: "Document" (today's text box), "Email" (paste a supplier email, extract proposed changes; §7.12) and "Edit fields" (a form of the source document's current values). The Email and Edit-fields modes both end in the same editable field list. Every mode has **Preview impact** and **Apply change**.
- **Preview impact** draws the ripple in amber with dashed connectors and a banner "Preview: nothing saved", lists the documents and values that would go stale, and offers "Apply change" or "Discard". Discard restores the previous view with no request to the server.

### 7.10 Ask engine (Phase 7, optional key)

Goal: answer a clerk's question about the graph with an answer whose every claim points at a node on screen. Design rule from the research (§5): **templates first, generated Cypher only as a fallback, the database corrects the generator, the model never answers from memory.**

Two modes share the tools, the reader, the citations and the guards. **Agent mode** (default since wave 3, §7.10.2) lets the model plan: it calls any number of tools, in parallel or one after another, reads their results and decides the next step, then answers with citations. **Router mode** (v2, below) makes one routing decision and runs a fixed pipeline; it stays for the evaluation's comparison (§10.5) and as `mode: "router"`. Code decides only what must hold every time (read-only, grounded, cited, within budget); the model decides how to answer.

```
question ──► Router (Claude, strict tools) ──┬─► template tool ──► ask_tools.run (GraphStore, in-process) ─┐
                                             ├─► text_to_cypher ─► Text2CypherRetriever over read-only Bolt│
                                             │                     validate → EXPLAIN → run → repair ≤ 3 ─┤
                                             └─► cannot_answer ─► fixed "out of scope" + suggestions      │
                                                                                                          ▼
                                    rows (with node keys) ── none? ─► fixed "no rows" sentence, no model call
                                                          └─ some ─► Answer (Claude, search_result blocks,
                                                                     citations) ─► segments + cited keys
```

**Router mode (v2).**

**Router.** One Messages call. Tools: the eleven template tools (§7.10.1), `text_to_cypher {question}` and `cannot_answer {reason}`. Every tool has `"strict": true`, `additionalProperties: false`, all properties `required`, and enums for `ref` (shipment refs read from the store at start), `document_type` (§6.2) and `field` (§6.5), so arguments are grounded by construction. `tool_choice` is `{"type": "auto"}` (forced `{"type": "tool"}` was verified on Haiku 5.5 only; auto works on every model). A reply without a `tool_use` block counts as `cannot_answer`. The system prompt holds the domain glossary (what each document and field is, what "stale", "source", "copy" mean), one line per tool on when to use it, and the current shipment `ref` from the page when given. It carries `cache_control: {"type": "ephemeral"}` and is padded with the glossary to at least 512 tokens (Haiku 5.5 minimum cacheable prefix); the second call reports `usage.cache_read_input_tokens > 0`.

**Template route.** `ask_tools.run(store, name, args)` executes the named parameterised Cypher through `GraphStore.read` in-process. No Bolt server, no Relate binary needed. Each tool returns rows plus `node_keys` (every node a row refers to) and `path_keys` (the lineage to highlight).

**Fallback route.** `neo4j_graphrag.retrievers.Text2CypherRetriever` with:

- `neo4j_schema`: an explicit enhanced schema string (labels, properties, relationship directions with one-line meanings, enums for `Document.type`, `Value.field`, `Finding.check`, `Finding.status`, two example `key`s per label). Relate has no APOC, so default discovery is not used.
- `examples`: question/Cypher pairs taken from `docs/queries.cypher` and the template catalogue.
- `custom_prompt`: read-only rules (§FR-17 constraints) and "return the `key` of every node you return, as `<var>_key`".
- The LLM wrapper validates every generated statement with `validate_cypher` before it reaches the driver (allow-list start: `MATCH`, `OPTIONAL MATCH`, `WITH`, `UNWIND`; forbidden keywords, comments, `;`, backticks and backslashes rejected), then runs `EXPLAIN` on it.
- **Repair loop, at most 3 generation attempts in all, the first and two repairs** (CypherGuard; with the router and the answer this keeps the fallback within NFR-13's five calls): on a syntax or validation error, the error text; on zero rows, a note that relationship direction may be reversed (`DERIVED_FROM` points upstream, `SUPERSEDES` points new → old) and the list of literals in the query that do not exist in the store (shipment refs, document types, fields checked against the enums). The retriever is re-invoked with the question plus that feedback block. Every attempt is returned in `attempts`.
- Runs against one long-lived `relate serve -d <store> --host 127.0.0.1 --bolt <free port> --read-only=live --auth none` started on first use, with `ANTHROPIC_API_KEY` removed from its environment, stopped at server shutdown, and stopped before `/api/reset` replaces the store (an open reader locks its files on Windows); the next fallback question starts a new one. Bare `--read-only` is a snapshot taken at open, so a long-lived reader needs `=live` to see the writer's later commits (§3). Verified over Bolt in 7C: about 66 ms behind a commit, so a fallback question waits up to 2 s for the reader to show the latest commit.

**Answer.** A second Messages call, only when there are rows. The user turn is: one `search_result` block per row (at most 40 blocks in all; `source` = the row's primary node key, the most specific key of a generated row; `title` = "SHP-001 · Draft B/L · seal number (revision 1)", `content` = one text block of `name: value` lines, `citations: {"enabled": true}`), then one block for each other node key a row carries (the source, the value that replaced it with the change that made it, evidence, each step of a copy chain). A key named twice gets one block with the lines of both. A column that has its own block leaves the row's block, but only when that block fits under the limit, so each fact is in one block and the model cites the block that holds it. Then a text block with the question, the route and the Cypher. The system prompt (cached) says: answer in at most five sentences, name every listed item, only from the results, cite every claim, never copy a result's `name: value` lines, say plainly when the results do not answer the question. The response's text blocks carry `citations` of type `search_result_location`; each citation's `source` is a node key. `output_config.format` is not used here (it cannot be combined with citations). Cited text is never sent back to the API.

Every call sends `thinking: {"type": "disabled"}` and `output_config: {"effort": "low"}` (adaptive thinking cost about a thousand output tokens per call in the live check). An answer that pastes two or more result lines is not shown: the fallback route asks once more with a fixed reminder when its five-call budget allows; the template route keeps to its two calls. An answer cut by `max_tokens` is never shown. When no usable answer comes back, the template route keeps its fixed-template answer and the fallback route returns `error`; both add a `notice`.

**Ask JSON** (`POST /api/ask`, `POST /api/tools/{name}`, `shipset ask --json`):

```json
{"question": "...", "ref": "SHP-001", "status": "answered | no_rows | out_of_scope | error",
 "route": "template | text2cypher | refused", "tool": "trace_value", "arguments": {},
 "cypher": "MATCH ...", "params": {}, "rows": [{}], "node_keys": ["..."], "path_keys": ["..."],
 "answer": {"text": "...", "segments": [{"text": "...", "cites": ["SHP-001/draft_bl/seal_no@1"]}]},
 "attempts": [{"cypher": "...", "outcome": "error | empty | ok", "feedback": "..."}],
 "model": "claude-sonnet-5-5", "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
 "elapsed_ms": 0}
```

In agent mode `route` is `"agent"`, `tool` is the tool name when the agent used exactly one distinct tool and `null` otherwise, `cypher`/`params` are those of the last `run_cypher` step (or the only template step) and `null` otherwise, `rows` is every row of every step in order (each step also keeps its own), `node_keys` and `path_keys` are the unions over the steps, and `attempts` lists the `run_cypher` steps as `{cypher, outcome, feedback}`. Agent mode adds `"mode": "agent"` and `steps` (§7.10.2); router mode adds `"mode": "router"` and no `steps`.

`answer.segments` without a key, or for `no_rows` / `out_of_scope`, hold one fixed-template sentence with `cites: []`.

Optional keys after `elapsed_ms`, present only when they apply: `suggestions` (on `no_rows` and `out_of_scope`, the list of `GET /api/ask/suggestions`), `notice` (one sentence on why the fixed answer or an error is shown instead of a model answer) and `preview: true` (a `what_if` answer computed in a rolled-back transaction).

**Suggestions** (`GET /api/ask/suggestions`, no key): chosen by rules from the shipment state. Open C1 findings → "Why is the {document} {field} wrong?" (`explain_finding`) and "What has to be re-issued?" (`reissue_list`); after corrections → "What changed in {ref} today?" (`value_history`); any shipment → "Where does the draft B/L {field} come from?" (`trace_value`), "Which documents copy the seal number?" (`copies_of`), "Is {ref} ready to present?" (`readiness`), "What if the vessel changes?" (`what_if`). Each suggestion carries `{text, tool, arguments}` so it runs without a model.

**Unavailable states.** `GET /api/ask/status` returns `no_extra` (import failed), `no_key` (`ANTHROPIC_API_KEY` unset) or `no_relate_binary` (fallback route only; templates still work). The CLI exits 2 with one line saying what to install or set.

#### 7.10.1 Template catalogue (`ask_tools.py`, no key)

Each tool is a module-level constant: name, one-line description for the router, JSON schema, Cypher constant, row → node-key mapping, fixed-template answer sentence. All are read-only except `what_if`, which runs in a rolled-back transaction (§7.11).

| Tool | Arguments | Answers | Returns |
|---|---|---|---|
| `shipment_overview` | `ref` | What is in this shipment? | documents with version, value count, open findings |
| `open_findings` | `ref`, `check` (enum or `"any"`) | What is wrong? | findings with message, document, field |
| `explain_finding` | `finding_key` | Why is this wrong? | the finding, its `about` and `evidence` values, the upstream path, and the `Change` that superseded the source (at, actor, summary) |
| `trace_value` | `ref`, `document_type`, `field` | Where does this value come from? | upstream chain to the source value, with `path` keys |
| `copies_of` | `ref`, `document_type`, `field` | Which documents copy this value? | downstream current copies with raw values |
| `compare_field` | `ref`, `field` | Do the documents agree on this field? | every document's raw and norm for the field, agreement flag |
| `value_history` | `ref`, `document_type`, `field` | How did this value change? | `SUPERSEDES` chain with each `Change` (at, actor, summary) |
| `reissue_list` | `ref` | What must be re-issued? | §7.11 re-issue rows |
| `readiness` | `ref` (or `"all"`) | Is it ready to present? | §7.11 readiness rows |
| `compare_shipments` | `ref_a`, `ref_b`, `document_type` | How do two shipments differ? | fields whose norm differs |
| `what_if` | `ref`, `document_type`, `field`, `new_raw` | What would go stale if this changed? | preview stale set (§7.11), `preview: true` |

#### 7.10.2 Agent mode (Ask v3, default; `ask_agent.py`)

One tool-use loop with the configured model (default `claude-sonnet-5-5`). The model plans, calls tools, reads the results and decides the next step; code runs the tools and enforces the guards. Verified live on Sonnet 5.5 (`research/ask-and-insight.md` §11): one turn of six parallel tool calls, then a cited answer.

**Tools** (`agent_tools(store)`; every tool `"strict": true`, `additionalProperties: false`, all properties `required`, enums filled from the store as in §7.10.1):

| Tool | Arguments | Runs |
|---|---|---|
| the eleven template tools | as §7.10.1 | `ask_tools.run_tool` in-process |
| `run_cypher` | `cypher`, `purpose` (one line, shown on the step chip) | Agent-written Cypher: `validate_cypher` → `inject_limit` → `EXPLAIN` on the live Bolt reader (UNRECOGNIZED notices are errors) → run with the 20 s timeout. On a problem the tool result is `is_error: true` with the problem text; on zero rows it carries `empty_feedback` (direction hint and unknown literals). The model repairs by calling it again. No `neo4j-graphrag` in this mode |
| `search_text` | `term`, `ref` (enum of refs or `"any"`) | `search.search_values` full-text over `Value.raw` (finds where a string is written) |
| `cannot_answer` | `reason` | Ends the loop with `out_of_scope` |

**System prompt** (static, `cache_control` ephemeral, at least 512 tokens): the glossary; the schema from `schema_from_store` and the examples from `example_texts` (for `run_cypher`); when to use which tool; how to plan ("say in one sentence what you will look up; call independent tools in the same turn; call a tool that needs an earlier result after it; aggregate with Cypher (`count`, `collect`, `sum`) or across tool results"); the answer rules of router mode (cite every claim, at most five sentences unless listing, name every listed item, plain sentences with no Markdown and no `name: value` lines, say plainly what the results do not show); "never answer from memory: if no tool can answer, call `cannot_answer`". The user turn holds the page ref sentence and the question.

**Loop.** `tool_choice: {"type": "auto"}`; `thinking: thinking_for(model)` (Sonnet 5.5: `{"type": "between_tools"}`; Haiku 5.5: `{"type": "disabled"}`; any other model: omitted); `output_config: {"effort": "low"}`; `max_tokens` 4096. Each turn: append the assistant content unchanged (text, thinking and `tool_use` blocks; the transcript is append-only), run every `tool_use` of the turn in order, append one user message with one `tool_result` per call. A tool result with rows is a list of `search_result` blocks built by `build_search_results` for that tool's rows (sources are node keys, citations enabled; at most 20 blocks per result and 60 per question). Empty results and errors are a text block. The loop ends when a turn has no `tool_use` (`end_turn`) or at the budget.

**Budget and guards (code, not the model):** at most 6 model calls and 16 tool calls per question; a tool call over the budget gets an `is_error` result saying the budget is spent; at the model-call budget the run ends with `status: "error"`, the rows so far and a notice. Final text from a turn that made no tool call in the whole run → `out_of_scope` (the model never answers from memory). Every tool call returned no rows → `no_rows` with the fixed sentence and suggestions (the model's text is not shown). `stop_reason: "max_tokens"` → never shown: error with notice. The final text pastes result lines (`copies_result_lines`) → one more turn with the fixed reminder if the budget allows, else error with notice. Every cited `source` must be a key the run returned; others are dropped.

**Steps.** `steps` in Ask JSON, in order: `{n, turn, kind: "plan" | "tool", text?, tool?, arguments?, purpose?, cypher?, status: "ok" | "empty" | "error", rows: [...], row_count, node_keys: [...], path_keys: [...], error?, ms}`. A `plan` step is the model's text before the tool calls of a turn (thinking text is not shown). Steps with the same `turn` ran in parallel.

**Ask JSON `answer`** is the final turn's text blocks mapped with `segments_of` (citations → node keys), exactly as in router mode.

#### 7.10.3 Ask events (`on_event`, `/api/ask/stream`)

Each event is a JSON object with `type`:

| `type` | When | Fields |
|---|---|---|
| `start` | before the first model call | `question`, `ref`, `mode`, `model` |
| `plan` | after a model turn that has text before its tool calls | `turn`, `text` |
| `step_start` | before a tool runs | `n`, `turn`, `tool`, `arguments`, `purpose?` |
| `step_end` | after it | the full step object (§7.10.2) |
| `answer` | at the end | the full Ask JSON |
| `error` | on a failure that produced no Ask JSON | `error`, `detail` |

Router mode emits `start`, one `step_start`/`step_end` for its tool or generated query, then `answer`. Events never carry the key or request text beyond the question.

### 7.11 Insights (Phase 7, no key, `insights.py`)

**Readiness.** Per shipment: `blocked` when any open `error` finding exists, `review` when only `warning`s are open, `ready` otherwise. Readiness JSON: `{ref, status, open_errors, open_warnings, by_check: {C1: n, ...}, documents: [{document_type, open}], sentence, context}`. `sentence` comes from a fixed template ("Not ready: 5 documents still state the old seal number."). `context` is the fixed ICC note (§5): refusals on first presentation are reported at 65–80%, and conflicting data between documents is a common cause. The UI never claims a bank would accept or refuse a set.

**Re-issue list.** From the open findings of one shipment, grouped by document in §6.2 order: `{ref, documents: [{document_type, title, version, next_version, items: [{field, says, should_say, check, finding_key, action}]}], request_text}`. C1 and C2 give `should_say` (the upstream value, rendered in that document's own format, the same text corrections would write); C3 gives `action: "check line totals"` with the line numbers; C4 gives `action: "confirm container number with the carrier"`. `request_text` is a fixed template listing each document and change, for the clerk to paste into their own email. Shipset sends nothing.

**What-if preview.** `insights.preview_change(store, ref, text)` runs exactly the code path of `receive_change` (parse, plan, Transaction A, checks) inside one transaction that is always rolled back, and returns the Change JSON with `preview: true`. Implementation: `GraphStore.transaction(fn, *, commit=True)`; with `commit=False` it rolls back after `fn` returns and does not flush; `change.receive_change(..., dry_run=False)` passes `commit=not dry_run`. Verified on a store copy: the preview reports the five stale seal values and `graph.json` is byte-identical afterwards (`research/ask-and-insight.md`).

**Draft replacement document.** `insights.draft_source_document(store, ref, document_type, fields)` reads the current values and lines of a source document, replaces the given fields, and renders it with `generate.render_document`. Round trip required: `parse(draft)` gives the same fields as the graph plus the replacements. This lets "Edit fields", "Email" and `what_if` produce the same input the existing change flow already accepts.

### 7.12 Email → proposed change (Phase 7, optional key, `extract.py`)

A supplier writes "pls note seal changed to RS47882505, cntr same, sorry for late notice". The clerk pastes it; Shipset proposes the field changes, previews their impact, and applies nothing until the clerk confirms.

- **Call.** One Messages call with `output_config: {"format": {"type": "json_schema", "schema": ...}}` (or `client.messages.parse(..., output_format=Model)`). Schema: `{shipment_ref: enum of refs plus "unknown", document_type: enum of source types, changes: [{field: enum §6.5, new_raw: string, quote: string}], line_changes: [{no: integer, cartons: string, net_kg: string, gross_kg: string, quote: string}], unclear: [string]}`, every object `additionalProperties: false` and fully `required`; unknown text values are `""`, not null.
- **Deterministic validation after the model:** `quote` must occur in the email (whitespace-normalised, case-insensitive), else the item is dropped as "not found in the email"; the field must belong to the document type (`labels.py`); `new_raw` must normalise; an item whose norm equals the current value is shown as "already current". The ref from the page wins over the model's guess and a mismatch is shown.
- **Extract JSON:** `{ref, document_type, proposals: [{field, current_raw, new_raw, quote, status: "proposed | already_current | not_grounded | invalid"}], lines: [...], unclear: [...], model, usage}`.
- **Flow:** proposals fill the editable field list → `POST …/changes/draft` → `POST …/changes/preview` → clerk clicks Apply → existing `POST …/changes`. Without a key the Email mode is disabled with the key note, and "Edit fields" gives the same flow by hand.
- **Fixtures:** `fixtures/emails/*.txt`, synthetic and invented: the SHP-001 seal change in casual wording; the SHP-002 vessel roll-over with the voyage in another line; the SHP-004 tally revision with line figures in prose; one email with nothing actionable; one that mentions a different shipment. Each has an expected result in `fixtures/emails/expected.json`.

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
| FR-17 | Optional `python -m shipset ask "<question>" [--ref REF] [--json] [--store PATH]`: runs the §7.10 engine (`--mode agent|router`, default agent) and prints each step as it happens (agent mode), the route, the Cypher, the rows, the cited answer with `[n]` markers and a key list, the repair attempts and token usage. Read-only. Needs the user's own key | Should |
| FR-18 | `ask_tools.py` template catalogue (§7.10.1): eleven tools, each a named Cypher constant with a strict JSON schema, runnable with no key from the API (`POST /api/tools/{name}`) and listed in `docs/queries.cypher` | Must |
| FR-19 | Ask engine (§7.10): agent mode by default (§7.10.2: the model plans and calls template tools, `run_cypher` and `search_text` in parallel or in sequence, repairs its own Cypher from database feedback, answers with citations, within a code-enforced budget), router mode kept for comparison (strict-tool router, template route, text-to-Cypher fallback with at most three generation attempts); both with `search_result` citations mapped to node keys, explicit `no_rows` and `out_of_scope` states with no model guess, prompt caching, and §7.10.3 events | Should |
| FR-20 | Ask tab in the page (§7.9): question box, state-driven suggestion chips, the streamed agent trace (plan, parallel step chips that highlight their rows), cited answer, highlight of cited rows and the lineage between them, evidence table, Cypher block with route badge, attempts, model and usage badge, unavailable state in which chips still work | Should |
| FR-21 | Readiness light (§7.11) on every shipment tab and in the guidance bar, with the ICC context note; `GET /api/readiness` and `…/readiness` | Should |
| FR-22 | Re-issue list (§7.11): Re-issue tab with per-document `old → new`, version bump and a "Copy re-issue request" button; `GET …/reissue` | Should |
| FR-23 | What-if preview (§7.11): "Preview impact" on every change mode shows the stale set as an amber dashed ripple, writes nothing, and can be applied or discarded; `POST …/changes/preview`; the store is byte-identical after a preview | Should |
| FR-24 | Email → proposed change (§7.12) with deterministic grounding checks, an editable proposal list and preview before apply; "Edit fields" mode gives the same flow without a key; `POST /api/extract`, `POST …/changes/draft` | Should (Edit fields), Could (Email) |
| FR-25 | "Explain" on a finding: runs `explain_finding`; cited answer with a key, fixed-template answer without | Should |
| FR-26 | Ask evaluation (§10.5): `fixtures/ask_eval.json`, `python -m shipset evaluate --ask [--live]`, fake-model tests in `pytest`, recorded live result | Should |
| FR-27 | `docs/mcp.md` and `docs/queries.cypher` list the template queries so an agent over MCP can ask the same questions with no Shipset code | Should |

### FR-17 to FR-27 constraints

- **Optional extra.** The keyed parts are installed with `pip install -r requirements-ask.txt` (Python 3.10+). `ask.py` and `extract.py` are imported only inside the handlers that use them. Without the extra or without a key: the CLI exits 2 with one line saying what to install and which variable to set; the API returns 503 `ask_unavailable`; the page shows the unavailable state. Every other command, the deterministic Phase 7 features and the page work unchanged on Python 3.9.
- **Key handling.** `ANTHROPIC_API_KEY` from the environment only; `.env.example` documents the name; `.env` is git-ignored; the key is never logged, returned by the API, written to the store, or passed to the Relate child process.
- **Provider and model** are stated in the README with where to enter the key, as the contest rules require (https://relate.devpost.com/rules): Anthropic, `claude-sonnet-5-5`, overridable with `SHIPSET_ASK_MODEL`.
- **Read-only.** Templates run through `GraphStore.read`; `what_if` through a rolled-back transaction; generated Cypher through a validator, `EXPLAIN` and a `--read-only` Bolt server on loopback. Nothing a model produces is executed against the writable connection.
- **Grounded output.** Every answer is shown with its Cypher and rows. No rows → no model call. Out of scope → a fixed sentence. Every sentence of a model answer must carry at least one citation; a sentence without one is shown greyed with "not cited".
- **Human in the loop.** `extract` only proposes. A change is written only by the clerk's Apply click through the existing change endpoint.
- **Premise verified.** `neo4j-graphrag` 1.24.0 ran against `relate serve --bolt --read-only` on 2026-12-04 (live answers recorded in the README). Schema discovery through APOC does not work on Relate, so the schema is passed explicitly.
- **Video.** Keyed features must be shown working in the demo video (contest rule). Any keyed feature not in the video is removed from the README before submission.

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
| NFR-11 Ask safety | Zero writes from ask, tools, preview and extract; key never in logs, responses or the store | Test: `graph.json` byte-identical after the full ask evaluation and after 3 previews; log scan for the key |
| NFR-12 Ask latency | Template tool without a model under 200 ms; preview under 500 ms. Keyed, Sonnet 5.5 (owner's choice; the 4 s target of wave 2 was for Haiku): first stream event at once, first `plan` or `step_start` under 6 s, single-tool answer under 12 s median, multi-step answer under 25 s median | Timers in `evaluate --ask` |
| NFR-13 Ask cost | Agent mode: at most 6 model calls and 16 tool calls per question. Router mode: at most 2 model calls on the template route and 5 on the fallback route. Usage shown per answer; the whole live evaluation of both modes under US$3 | `evaluate --ask --live` report |
| NFR-14 No key, no regression | With no extra installed, the full test suite, the page and every deterministic Phase 7 feature pass on Python 3.9 | Fresh-clone script |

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
| Relate and connected context (30) | C1 path query; transactions; committed store; `docs/queries.cypher`; MCP section; what-if by transaction rollback; Ask over `relate serve` Bolt; citations that are graph node keys |
| Functionality (25) | Evaluation table; change flow in the video; ask evaluation table |
| Usefulness (20) | README problem statement with cited costs; readiness light with the ICC range; re-issue request text; email → change |
| Documentation (15) | Template sections; fresh-clone script; pinned version; ask evaluation method |
| Creativity (10) | Domain; raw-versus-norm lineage; answers that light up their own evidence on the cards; preview of a change before it exists |

### 10.5 Ask evaluation (Phase 7)

`fixtures/ask_eval.json` holds at least 30 questions written against the fixture store (with the SHP-001 scenario change applied first where `state: "changed"`), each `{id, question, ref, state: "pristine" | "changed", kind: "template" | "fallback" | "multi_step" | "out_of_scope" | "no_rows", expect: {tool?, arguments?, tools_all?: [...], keys_any?: [...], keys_all?: [...], answer_has?: [...]}}`. At least 12 template, 6 fallback (questions no template covers, such as "Which shipments use vessel X?" or "How many line items does SHP-004's packing list have?"), 6 multi-step (need two or more tools or an aggregation across shipments, such as "Which shipments are blocked, and what has to be re-issued for each?", "Which documents copy the seal number, and which of them are stale?", "Do SHP-002 and SHP-006 use the same vessel, and is either blocked?"), 4 out of scope ("What is the freight rate?", "Write me a poem"), 2 that must return no rows.

Both modes run on the same set. For router mode a `multi_step` item counts as answered when its expected keys are in the rows.

| Metric | Definition | Target |
|---|---|---|
| Route accuracy | Template questions: the expected tool with the expected arguments is called (router: chosen; agent: among the steps) | ≥ 95% |
| Execution accuracy | Rows contain the expected node keys (`keys_all`, or one of `keys_any`) | ≥ 95% template, ≥ 80% fallback, ≥ 80% multi-step (agent), ≥ 90% overall (agent) |
| Plan quality (agent) | `tools_all` all called; tool calls and model calls per question; share of turns with parallel calls | Reported; multi-step median ≤ 3 model calls |
| Citation coverage | Answer sentences with at least one citation; every cited key appears in the rows | 100% / 100% |
| Answer grounding | Every identifier and number in the answer text appears in the rows | ≥ 95% |
| Refusal | Out-of-scope questions get `out_of_scope`; no-rows questions get `no_rows`, with no model answer | 100% |
| Writes | `graph.json` byte-identical before and after | 0 writes |
| Cost and latency | Total tokens, cost, median latency per route | Reported |

**Baseline:** router mode (v2) on the same set and model; the table shows router and agent side by side per kind. The v1 baseline is the qualitative record in `research/ask-and-insight.md` §7. **Runs:** `evaluate --ask` uses a scripted fake model (deterministic, in `pytest`; the script plays each item's expected tool calls); `evaluate --ask --live [--mode agent|router|both]` uses the real key, is run by the owner or the reviewer, and its table goes into `research/ask-and-insight.md` and the README.

## 11. Acceptance criteria for the whole product

1. On a fresh clone on Windows: `pip install -r requirements.txt`, then `python -m shipset serve` opens a page showing six shipments.
2. `relate -d data/store --read-only -c "MATCH (s:Shipment) RETURN count(s) AS n"` returns 6 on that clone without running `build`.
3. `python -m shipset evaluate` reports 100% recall, 0 false positives, 3 of 3 scenarios exact.
4. In the page, selecting SHP-001, receiving the seal-number change and applying corrections takes under 30 seconds and ends with no open findings.
5. `python -m shipset diff` after step 4 shows the old and new seal numbers.
6. `pytest` passes; `ruff check` is clean.
7. The README follows the official template and states mode, reason, model, setup, data location, "no API key", AI assistance and what was built in the contest period.
8. No real company or personal data anywhere in the repo.
9. With no key: the readiness lights show SHP-003 and SHP-005 red and the rest green; Preview impact on the SHP-001 scenario shows five stale values in amber and leaves `graph.json` unchanged; the Re-issue tab after the real change lists five documents and copies a request text; a suggestion chip answers with highlighted rows.
10. With a key: "Why is the draft B/L seal number wrong?" after the SHP-001 change returns a cited answer in under 12 s whose citations light up the stale row and its source on the cards; "Which shipments are blocked, and what has to be re-issued for each?" shows parallel step chips in the agent trace and a cited answer naming SHP-001, SHP-003 and SHP-005 with their documents.
11. With a key: pasting `fixtures/emails/SHP-001.seal.txt` proposes `seal_no → RS47882505` with its quote; preview, then apply, ends in the same state as the Document mode.
12. `python -m shipset evaluate --ask --live` meets the §10.5 targets and is recorded.

## 12. Risks

| Risk | Likelihood | Response |
|---|---|---|
| Parsing nine layouts takes too long | Medium | Fixtures are generated by us; parser and generator share the label table. Cut to six document types if Phase 1 overruns |
| Relate behaves differently from the docs | Medium | §3 was tested; any new construct is tried in a scratch store first; findings go into `docs/relate-notes.md` |
| Judges use a newer Relate | Medium | Pin 1.5.0; startup version warning; ask organizers (see `research/recommendation.md`) |
| Graph view cluttered | Medium | Default view hides superseded values and lines; path highlight dims the rest |
| Domain realism questioned | Low | Field names from DCSA vocabulary; conflict rule from UCP 600 14(d) |
| Time | High | Phases 4 "Should" items are cut first; fallback is RelDiff, decided at end of Phase 1 |
| Phase 7 overruns the Dec 11 submission | Medium | Waves (PLAN Phase 7) land deterministic features first, each wave is shippable; keyed parts last. Nothing is dropped from the spec: an unfinished item is hidden behind its unavailable state and listed as "in progress" in the README, never shipped broken |
| Judges have no key | High | Every deterministic feature is the default path; chips work without a key; the video shows the keyed parts |
| Model routes to the wrong tool | Medium | Enums and strict schemas; route accuracy measured (§10.5); evidence and Cypher always shown |
| Generated Cypher writes or loops | Low | Validator, `EXPLAIN`, `--read-only` Bolt, LIMIT injected when missing, 3-repair cap, 20 s timeout |
| API behaviour differs from the docs | Medium | Every API behaviour in §7.10–§7.12 was run live (`research/ask-and-insight.md`); a WP re-runs the probe first |
| `relate serve` child left running on Windows | Medium | Started once, stopped in the FastAPI lifespan handler and by `atexit`; free port chosen at start |
| Dry-run leaks a write | Low | Always-rollback path tested with a byte comparison of `graph.json`; no flush on that path |
| Demo latency or network failure during recording | Medium | Record keyed shots separately; deterministic chips cover the same story without a network |
