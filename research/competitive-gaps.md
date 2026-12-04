# Competitive gaps

Researched 2026-12-04. Features come from each project's README (and the docs page linked in the row) as read that day. Stars and last push come from the GitHub API. "—" means the README does not mention it, which is not proof of absence.

## The short version

Relate already ships the engine-level features people ask for: a single-file store, Cypher 25, vector and full-text indexes, a browser build and an MCP server (https://github.com/relatedb/relate). [Grafeo](https://github.com/GrafeoDB/grafeo) covers similar ground. So the gap we can own is **above the engine**: what a small project builds on top of it.

## Relate vs the projects named in the brief

| | Relate | TrustGraph | Semantica | GrafitoDB | nano-graphrag | Memgraph |
|---|---|---|---|---|---|---|
| What it is | Embedded graph DB from Neo4j Labs | Ontology hypergraph runtime for agents | Graph-native semantic layer | SQLite-backed Cypher GraphRAG engine | Small hackable GraphRAG | In-memory graph DB server |
| Install | One binary, `pip`, `npm` | Docker/K8s; needs Pulsar or RabbitMQ, Cassandra, Qdrant, S3 | `pip`; Docker for production | `pip` | `pip`; OpenAI key by default | Docker, deb, rpm, Helm |
| Storage | `.rl` file, directory, markdown folder, memory | Server | SQLite/Oxigraph embedded or external DB | SQLite file or memory | JSON + nano-vectordb + networkx files | In-memory server |
| Query language | Cypher 25 | SPARQL 1.1, GraphQL | SPARQL, Datalog | Cypher | None (Python API) | Cypher |
| Runs in a browser tab | Yes (WASM + OPFS) | No | UI needs local server | — | — | — |
| Graph visualisation | Jupyter only | — | Yes (Sigma.js) | Export helpers only | GraphML example | Memgraph Lab |
| Shows what answered | — | Yes, per fact (PROV-O) | Per fact (PROV-O) | Partial (citations) | Partial | — |
| Human-readable or diffable store | Markdown folder; JSON codec | Turtle export | Text exports | Markdown bundles | — | — |
| Portable single file | Yes | `.tgx` bundles | — | `.db` file | — | — |
| MCP server | Yes (3 tools) | Yes | Yes | Yes (read-only default) | — | Yes |
| Time travel or diff | None; `relate clone` only | Versioning, no diff | Snapshots, no diff | Bundle diff only | — | — |
| Concurrent writers | One writer process; conflicts detected through `relate serve` | — | — | One writer (SQLite lock) | — | Yes (ACID server) |
| Licence | Apache-2.0 | Apache-2.0 | MIT | Apache-2.0 | MIT | BSL |
| Stars | 724 | 3,492 | 14,949 | 7 | 4,016 | 4,685 |

Sources: https://github.com/relatedb/relate, https://github.com/trustgraph-ai/trustgraph, https://github.com/semantica-agi/semantica, https://github.com/jpmanson/GrafitoDB, https://github.com/gusye1234/nano-graphrag, https://github.com/memgraph/memgraph. The Relate column is also checked against the local test in `pain-points.md`.

## Other projects checked

| Project | One line | Relevant limit |
|---|---|---|
| [microsoft/graphrag](https://github.com/microsoft/graphrag) (36.8k stars) | LLM indexing pipeline; README says "largely in maintenance mode" | Needs an LLM key; Parquet output; no built-in visualisation |
| [graphrag-rs](https://github.com/automataIA/graphrag-rs) | Rust GraphRAG library | Browser integration is experimental |
| [EnggTalha/graphrag](https://github.com/EnggTalha/graphrag) | pgvector + Neo4j RAG app | Needs Docker Compose with two servers |
| [mem0](https://github.com/mem0ai/mem0) (70k) | Memory layer for agents | LLM required; graph dashboard is on the paid platform. Open-source graph support UNVERIFIED |
| [Graphiti](https://github.com/getzep/graphiti) (33k) | Temporal knowledge graph | OpenAI key by default; no visualisation; lists embedded Relate as a backend |
| [Letta](https://github.com/letta-ai/letta) | Stateful agents with memory blocks | Not a graph; Postgres |
| [MCP memory server](https://github.com/modelcontextprotocol/servers/tree/main/src/memory) | Reference knowledge-graph memory | One JSONL file, no query language, no traversal, no history |
| [LightRAG](https://github.com/HKUDS/LightRAG) (41k) | Lightweight graph RAG | LLM and embedding key required; citations but not the subgraph |
| [graphify](https://github.com/Graphify-Labs/graphify) (157k), [code-review-graph](https://github.com/tirth8205/code-review-graph) (33k), [gortex](https://github.com/zzet/gortex), [ripwire](https://github.com/redhat-et/ripwire) | Code graphs for coding agents | Crowded and established; no Cypher (export only) |
| [Kwipu](https://github.com/benmaster82/Kwipu), [engraph](https://github.com/devwhodevs/engraph) | Markdown/Obsidian vault RAG | Kwipu needs Ollama and a local bridge; engraph has no Windows build |
| [VeritasGraph](https://github.com/bibinprathap/VeritasGraph) | On-prem GraphRAG | Closest to answer-level provenance ("reasoning path") |
| [Kuzu](https://github.com/kuzudb/kuzu) | Embedded Cypher DB | Archived 2025-10-10 ([The Register](https://www.theregister.com/2025/10/14/kuzudb_abandoned/)) |
| [FalkorDBLite](https://github.com/FalkorDB/falkordblite) | Embedded FalkorDB | Spawns a Redis subprocess; no Windows |
| [CozoDB](https://github.com/cozodb/cozo) | Datalog graph DB with WASM | No Cypher; last push 2024 |
| [Grafeo](https://github.com/GrafeoDB/grafeo) | Rust embedded graph DB, many query languages | The nearest engine-level rival to Relate |

## Gaps nobody covers well

1. **Answer-level provenance shown as a subgraph.** Provenance exists per fact (TrustGraph, Graphiti, VeritasGraph, Kwipu). No README describes highlighting the exact nodes and edges that produced one answer.
2. **Graph diff.** "What changed between two states" is absent everywhere except GrafitoDB's markdown-bundle diff. Relate has no versioning; its documented route is a JSON-codec directory plus `git diff` (https://relatedb.ai/docs/guides/agents/diffable-memory.md).
3. **Change impact outside code.** "What must change if this fact changes" is well served for source code (graphify, code-review-graph) and barely anywhere else.
4. **Multi-writer with attribution.** Everyone uses a coarse lock. Nobody records which agent or person wrote what and surfaces the conflict to a human.
5. **Zero-key ingestion of documents.** GraphRAG, nano-graphrag, LightRAG and Graphiti expect an LLM key. Key-free graph building exists only for code and wikilinks.
6. **A store a non-developer can read.** JSONL is readable but not queryable; SQLite and Parquet are queryable but opaque. Relate's markdown folder and JSON codec bridge the two, with no review layer on top.
7. **Browser-native GraphRAG.** Engines run in WASM; pipelines do not. This gap is real but hard to use here: the browser build cannot open a `.rl` or directory store (https://relatedb.ai/docs/reference/api/wasm.md), and the contest requires a persistent store judges can inspect.

## What is already taken in the hackathon

As of 2026-12-04 there are 170 gallery submissions (https://relate.devpost.com/project-gallery) and 223 repos with the hackathon topic (https://github.com/topics/relate-neo4j-hackathon).

| Theme | Crowding | Examples |
|---|---|---|
| Agent memory (stale, contradictory, shared) | Very high, about 30 | GraphMemo, Recall, CrossCheck, Supersede, memory-pr |
| Agent traces, provenance, security | High | TraceGraph, BlackBox, Paper Trail, TaintGraph |
| Code graph, blast radius | High | BlastRadius, Ripple, PR Impact Map, Cascade |
| Decisions and "precedent" | Medium | Precedent, whygraph, decisis |
| Dependencies and attack paths | Medium | Patient Zero, Pinhole, CyberGraph |
| Recall and supply trace | Medium | Same Batch, Recall Drill, Lotline |
| Compliance, legal, finance | Medium | Crosswalk, ClauseCascade, DutyPath, Trailmark |
| Trade-document consistency for a shipment | None found | — |

The ideas vault (https://github.com/jexp/relate-ideas) lists about 190 ideas. The most obvious ones, each already built by several entrants: Graph-Native Agent Memory, Code Graph, Agent Trace Warehouse, Agent Handoff Object, Dependency Radar, Decision Journal, Supply Chain, Data Lineage, Obsidian/VFS Native. "Diff View for Graphs" is in the vault but no gallery entry was seen for it.

## The gap we can own

Combine gaps 1, 2, 3 and 6 in a domain that is not code and not agent memory: **when one fact changes, show exactly which connected records are now wrong, why, and what the corrected set looks like**, with the store readable in git. Relate fits because the answer is a traversal, the update must be atomic, and the store can sit in the repo as text.

## Browser graph libraries

| Library | Licence | Fit |
|---|---|---|
| [Cytoscape.js](https://github.com/cytoscape/cytoscape.js) | MIT | Fastest to wire: nodes and edges map one-to-one onto Cypher results. Recommended |
| [vis-network](https://github.com/visjs/vis-network) | Apache-2.0 | Equally quick; less styling control |
| [Sigma.js](https://github.com/jacomyal/sigma.js) | MIT | Best for thousands of nodes; more setup |
| [d3-force](https://github.com/d3/d3-force) | ISC | Layout only; slowest to wire |
| [Neo4j NVL](https://neo4j.com/docs/nvl/current/base-library/) | Proprietary | Avoid: the [licence](https://neo4j.com/docs/reference/license/nvl/) restricts use to Neo4j's commercial database products |

The element shapes for the first four are from memory, not re-read; licences are from the GitHub API.
