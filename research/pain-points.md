# Pain points: evidence table

Researched 2026-12-04 for the Relate by Neo4j Hackathon (https://relate.devpost.com/).

## How to read this

- Every row was opened through the GitHub API, the HN Algolia API, Discourse JSON or a direct page fetch. For GitHub and forum rows only the opening post was read, not the comment thread.
- Text in double quotes is verbatim. Everything else is a close paraphrase.
- **Reddit could not be opened at all** (the site blocks the crawler), so r/LocalLLaMA, r/RAG and r/neo4j are not represented. Treat Reddit coverage as UNVERIFIED. Hacker News, the Obsidian forum and the Neo4j community forum stand in for it.
- Many 2026 issues on mem0, graphiti and the MCP servers repo read like systematic code audits: precise, but with few reactions. The signal column says so.
- "Relate fit" is judged against what was tested locally on Relate v1.5.0 (see the end of this file) and against https://raw.githubusercontent.com/relatedb/relate/main/docs/limitations.md.

Repo stars for context: mem0 70.0k, LightRAG 41.0k, graphrag 36.8k, graphiti 33.3k, llm-graph-builder 5.3k, nano-graphrag 4.0k.

## Summary: which themes are strong, and do they fit Relate?

| Theme | Evidence strength | Relate fit | Keep? |
|---|---|---|---|
| C. Memory that goes stale, duplicates or contradicts | Strongest: quantified, recent, high engagement | Yes: supersession and contradiction are relationships; transactions make updates atomic | Keep, but about 30 hackathon entries already target it |
| D. Concurrent write conflicts | Most concrete, least solved; low reaction counts | Yes, through `relate serve`: second commit fails with a retryable write-write conflict (tested) | Keep |
| E. Untraceable answers, multi-hop failures | Solid, recurring | Yes: `cursor.graph()` returns the exact nodes and edges of a result (tested) | Keep |
| B. Graph DB needs a server | Clear and timely after Kuzu's archival; modest numbers | Yes: this is Relate's core pitch | Keep as supporting argument, not as the project |
| G. Markdown vaults and typed links | Solid: Obsidian's 823-like request | Yes: markdown-vault store mode (tested) | Keep; already in the ideas vault and has entries |
| A. GraphRAG indexing cost | Well evidenced | Partly: Relate does not extract entities or embed text, so it does not reduce LLM cost by itself | Drop as a headline; use only as motivation for key-free ingestion |
| F. Onboarding (Cypher, schema, visualisation) | Weak: scattered, low engagement | Partly | Drop |

## A. GraphRAG indexing cost, token burn, slow indexing

| Complaint | Who suffers | URL | Date | Signal | Relate fit |
|---|---|---|---|---|---|
| "A number of users have asked how to add new content to an existing index without needing to re-run the entire process." | Anyone with a growing corpus | https://github.com/microsoft/graphrag/issues/741 | 2024-07-26 | 107 reactions, 35 comments | Partly: incremental `MERGE` writes are natural, but extraction cost is outside Relate |
| GraphRAG "does full entity extraction across the entire data set... That is… not linear scaling"; "most of the preprocessing turns out to be useless for questions you'll ask." | RAG builders on internal corpora | https://news.ycombinator.com/item?id=45068902 | 2025-08-29 | HN comment | No |
| Indexing time "increased from 6.5 minutes in v0.3.2 to 33 minutes in v1.2.0". | GraphRAG upgraders | https://github.com/microsoft/graphrag/issues/1733 | 2025-02-24 | 4 comments | No |
| Users asking for LazyGraphRAG code three months after the announcement. | Cost-sensitive GraphRAG users | https://github.com/microsoft/graphrag/issues/1740 | 2025-02-25 | 13 thumbs-up | No |
| 1,000 docs took 7h08m, tuned to 1h45m, "still far slower than my 10-20 min vLLM test". | Local-LLM LightRAG users | https://github.com/HKUDS/LightRAG/issues/2264 | 2025-10-26 | 7 comments, open | No |
| "For ~40 chats (each 150-250 words)... it costs nearly $0.80 with default OpenAI models. In our case we have thousands of chats." | Graphiti agent-memory users | https://github.com/getzep/graphiti/issues/467 | 2025-05-10 | 8 comments | No |
| Entity resolution sends all existing nodes to the LLM; past about 300 episodes the "episode is silently dropped". | Long-running Graphiti deployments | https://github.com/getzep/graphiti/issues/1275 | 2026-02-26 | 2 thumbs-up, open | Partly: resolution by Cypher lookup or full-text index needs no LLM |

Vendor confirmation: "LazyGraphRAG data indexing costs are identical to vector RAG and 0.1% of the costs of full GraphRAG" (https://www.microsoft.com/en-us/research/blog/lazygraphrag-setting-a-new-standard-for-quality-and-cost/, 2024-11-25).

## B. "Graph DB needs a server" friction

| Complaint | Who suffers | URL | Date | Signal | Relate fit |
|---|---|---|---|---|---|
| "Graphiti currently requires an external graph database server... spinning up a database server is excessive overhead"; wants "No server, no Docker, no configuration — just a file path." | Local-first agent and CLI builders | https://github.com/getzep/graphiti/issues/1240 | 2026-02-18 | 3 thumbs-up, 4 comments | Yes |
| "Small fast embedded graph DBs are rare. Any good alternatives?" after Kuzu was abandoned. | Embedded-graph users | https://news.ycombinator.com/item?id=45560036 | 2025-10-12 | 72 points, 66 comments | Yes |
| "The KuzuDB project repo was archived in October, but is still one of the official options for Graphiti". | Graphiti users on the embedded backend | https://github.com/getzep/graphiti/issues/1132 | 2026-01-02 | 9 thumbs-up | Yes |
| Request for a LadybugDB driver, "the MIT-licensed embedded graph database positioned as the successor to KuzuDB". | Same | https://github.com/getzep/graphiti/issues/1509 | 2026-05-25 | 10 thumbs-up | Yes |
| Request for Postgres/pgvector instead of Neo4j or FalkorDB. | Teams avoiding another server | https://github.com/getzep/graphiti/issues/779 | 2025-07-28 | 9 reactions | Yes |
| Aura Free: "We've deleted the content of paused database". | Students and hobbyists | https://community.neo4j.com/t/aura-free-instance-instance01-deleted-after-pause-any-recovery-options-available/79257 | 2026-06-09 | 330 views; duplicate thread | Yes: a local file cannot be paused away |
| Local Docker Neo4j runs but the frontend cannot connect. | Self-hosters of llm-graph-builder | https://github.com/neo4j-labs/llm-graph-builder/issues/1057 | 2025-02-04 | 6 comments; several siblings | Yes |

## C. Agent memory that forgets, goes stale, duplicates or contradicts

| Complaint | Who suffers | URL | Date | Signal | Relate fit |
|---|---|---|---|---|---|
| "What we found after auditing 10,134 mem0 entries: 97.8% were junk": hash duplicates, "668 copies of a single feedback-loop hallucination". | Production Mem0 users | https://github.com/mem0ai/mem0/issues/4573 | 2026-03-27 | 27 comments, 7 thumbs-up | Yes: uniqueness constraints and `MERGE` |
| After v3, add is ADD-only, so "contradictory memories accumulate". | Mem0 OSS users with mutable facts | https://github.com/mem0ai/mem0/issues/4956 | 2026-04-24 | 24 comments, open | Yes: `SUPERSEDES` edges |
| Conflict-resolution issues closed "not planned"; "the LLM receives multiple conflicting 'truths' and gets confused." | Self-hosted Mem0 + Qdrant | https://github.com/mem0ai/mem0/issues/5352 | 2026-06-03 | 56 comments, open | Yes |
| Harness-managed memory "over time it degrades and sneaks in conflicting or outright false information." | Coding-agent users | https://news.ycombinator.com/item?id=49512238 | 2026-08-31 | Comment in a 191-point thread | Yes |
| Archival memory accumulates "Redundant passages" and "Semantic duplicates". | Long-running Letta agents | https://github.com/letta-ai/letta/issues/3116 | 2025-12-22 | 8 comments | Yes |
| Search results are "mixed together with facts that have since been superseded by newer information". | Graphiti MCP users | https://github.com/getzep/graphiti/issues/1645 | 2026-07-13 | 6 comments, open | Yes |
| Deleting a memory leaves orphaned nodes and relationships in the graph store. | Mem0 graph-memory users | https://github.com/mem0ai/mem0/issues/3245 | 2025-07-29 | 2 comments | Yes: `DETACH DELETE` in one transaction |

Also checked: Claude Code "no persistent memory between context compactions" (https://github.com/anthropics/claude-code/issues/34556, 114 comments).

## D. Multi-agent and concurrent write conflicts

| Complaint | Who suffers | URL | Date | Signal | Relate fit |
|---|---|---|---|---|---|
| Eight agents share a knowledge graph via the MCP memory server: "Second write obliterates the first. No error, no warning — data just vanishes." | Multi-agent operators | https://news.ycombinator.com/item?id=47368902 | 2026-03-13 | HN comment | Yes, via `relate serve` |
| "calling tool multiple times can cause the json file to become corrupted". | MCP memory server users | https://github.com/modelcontextprotocol/servers/issues/1819 | 2025-05-17 | Duplicate #2579; hardening issue #4117 has 23 comments | Yes: WAL and transactions |
| Two Claude Code sessions share one directory: "There is no locking... The last writer wins, silently." | Anyone running parallel sessions | https://github.com/anthropics/claude-code/issues/85597 | 2026-08-10 | 2 comments | Yes |
| Concurrent calls create "a permanent duplicate memory". | Mem0 under concurrency | https://github.com/mem0ai/mem0/issues/6515 | 2026-07-22 | Open; twin issue for TypeScript | Yes: uniqueness constraint |
| Concurrent episode processing "silently corrupts data" across graphs: "nothing errors". | Graphiti MCP server + FalkorDB | https://github.com/getzep/graphiti/issues/1676 | 2026-07-23 | 7 comments | Yes |
| "Most agent memory implementations assume a single writer and fall apart the second you have parallel tool calls". | Multi-agent builders | https://news.ycombinator.com/item?id=47312444 | 2026-03-09 | 4 points | Yes, with the limit below |
| "Claude Code's memory system is individual-only". | Engineering teams | https://github.com/anthropics/claude-code/issues/38536 | 2026-03-25 | 15 reactions, 40 comments | Partly: one machine only; Relate is not a multi-tenant server |

Limit to respect: Relate allows one writing process per store. Several writers must go through one `relate serve` process (https://relatedb.ai/docs/guides/operate/two-processes-one-store.md). Write skew is not detected (https://relatedb.ai/docs/concepts/transactions-and-concurrency.md).

## E. Untraceable answers and multi-hop failures

| Complaint | Who suffers | URL | Date | Signal | Relate fit |
|---|---|---|---|---|---|
| "how to return the name source files used to answer a query?... there is no metadata getting stored for filename." | Legal and document QA users | https://github.com/HKUDS/LightRAG/issues/323 | 2024-11-22 | 14 thumbs-up; three duplicates | Yes |
| "Currently, we have only the source document name as metadata for chunks"; wants page numbers. | Same | https://github.com/HKUDS/LightRAG/issues/2142 | 2025-09-24 | 4 reactions, open | Yes |
| DRIFT search source ids are "misnumbered or hallucinated". | GraphRAG users checking citations | https://github.com/microsoft/graphrag/issues/1871 | 2025-04-08 | 2 comments | Yes: ids come from the query result, not the model |
| Batch ingest leaves duplicate edges, "so provenance is wrong on both surviving edges." | Graphiti bulk-ingest users | https://github.com/getzep/graphiti/issues/1872 | 2026-09-10 | Open | Yes |
| Vector RAG failed on "How does the methodology in Paper A contradict the results in Project B?" because chunks "weren't mathematically similar, even though they were logically connected." | Obsidian power users | https://forum.obsidian.md/t/neural-composer-local-graph-rag-made-easy-lightrag-integration/109891 | 2026-01-13 | 7,410 views | Yes |
| Mem0 add returns `[]` for skipped duplicates, "identical to 'the LLM extracted nothing'". | Mem0 SDK users | https://github.com/mem0ai/mem0/issues/7865 | 2026-11-07 | 3 comments, open | Yes |

## F. Onboarding pain (weak theme)

| Complaint | Who suffers | URL | Date | Signal | Relate fit |
|---|---|---|---|---|---|
| Newbie CSV load "taking an absolute age... 590,000 tweets after 12 hours". | Students | https://community.neo4j.com/t/newbie-and-trying-to-load-data-help/74425 | 2025-07-02 | 288 views | Partly (`relate import`) |
| CSV tags don't become separate entities. | Beginners modelling data | https://community.neo4j.com/t/trouble-expressing-comma-listed-tags-as-separate-entities/76850 | 2026-03-22 | 29 posts | No |
| Ingestion path expects fixed property definitions. | Data engineers | https://community.neo4j.com/t/neo4j-being-semi-structured-but-cypher-expecting-structured-definitions/74792 | 2025-07-21 | 12 posts | No |
| New Browser truncates node names; expand cannot be collapsed. | Neo4j Browser users | https://community.neo4j.com/t/new-preview-neo4j-browser-items-that-are-annoying/74729 | 2025-07-16 | 10 posts | No |
| "When should I use GraphRAG instead of traditional vector-based RAG?" | Practitioners | https://stackoverflow.com/questions/80000407/when-should-i-use-graphrag-instead-of-traditional-vector-based-rag | 2026-09-03 | Score 2, 0 answers. Body UNVERIFIED (page fetch blocked) | Partly: a side-by-side demo answers it |

## G. Markdown vaults and coding-agent memory

| Complaint | Who suffers | URL | Date | Signal | Relate fit |
|---|---|---|---|---|---|
| "Add support for link types, link info, link metadata". | Obsidian users | https://forum.obsidian.md/t/add-support-for-link-types-link-info-link-metadata/6994 | 2020, last post 2026-04-01 | 823 likes, 213 posts, 52k views | Yes: frontmatter keys become relationship types |
| "Obsidian links tell you that two notes are related, but not how". | Same | https://forum.obsidian.md/t/typed-graph-typed-signed-links-with-properties-plus-opencypher-queries-over-your-vault/119265 | 2026-10-10 | New plugin, 104 views | Yes, but a plugin already exists |
| "hundreds of unconnected notes... manual 'gardening' never happened." | Long-time vault owners | https://forum.obsidian.md/t/automated-knowledge-graphs-with-cognee/108834 | 2025-12-08 | 3,738 views | Partly |
| "AI sessions are stateless. Each one starts fresh". | People using agents on a vault | https://forum.obsidian.md/t/design-your-vault-for-ai-orientation-not-just-human-navigation/112010 | 2026-03-07 | 5,687 views | Yes: MCP on the vault |
| Project memory "doesn't carry over" between machines. | Claude Code users | https://github.com/anthropics/claude-code/issues/25739 | 2026-02-14 | 52 reactions, 37 comments | Yes: a `.rl` file or vault in git |
| "having the agent continually re-derive decisions/laws/facts/etc from your code is wasteful of tokens and time". | Coding-agent users | https://news.ycombinator.com/item?id=49513521 | 2026-08-31 | Comment in a 191-point thread | Yes |

## When does a graph beat vector RAG? (evaluation sources)

| Source | Finding | URL |
|---|---|---|
| Han et al., "RAG vs. GraphRAG: A Systematic Evaluation and Key Insights" | Plain RAG wins single-hop and detail questions (NQ F1 64.78 vs 63.01). GraphRAG wins multi-hop and temporal ones (MultiHop-RAG temporal 50.60 vs 30.70). Graph construction 135 s vs 5,560 to 7,702 s. | https://arxiv.org/abs/2502.11371 |
| Xiang et al., "When to use Graphs in RAG" (GraphRAG-Bench) | "GraphRAG frequently underperforms vanilla RAG on many real-world tasks." Tokens per query: vanilla RAG 879, MS-GraphRAG global 331,375. Only the first half of the page was read. | https://arxiv.org/abs/2506.05690 |
| Gutiérrez et al., HippoRAG 2 | Graph methods' "performance on more basic factual memory tasks drops considerably below standard RAG." | https://arxiv.org/abs/2502.14802 |
| Zhou et al., unified analysis of graph-based RAG | Methods "have not been systematically and comprehensively compared". Abstract only. | https://arxiv.org/abs/2503.04338 |
| Microsoft Research, LazyGraphRAG | Vendor's own benchmark: 0.1% of full GraphRAG indexing cost. | https://www.microsoft.com/en-us/research/blog/lazygraphrag-setting-a-new-standard-for-quality-and-cost/ |

Consequence for any side-by-side demo: show a multi-hop or "what depends on what" question, not a simple lookup. On simple lookups plain vector search is expected to win.

Dataset licences: HotpotQA CC BY-SA 4.0 (https://hotpotqa.github.io/); MuSiQue CC BY 4.0 (https://github.com/StonyBrookNLP/musique); 2WikiMultihopQA Apache-2.0 (https://github.com/Alab-NII/2wikimultihop); GraphRAG-Bench MIT (https://github.com/GraphRAG-Bench/GraphRAG-Benchmark).

## Local test of Relate v1.5.0 (Windows 11, 2026-12-04)

Run on this machine, not taken from documentation.

| Checked | Result |
|---|---|
| Install via `irm https://relatedb.ai/install.ps1 \| iex` | Works; the installer verifies a release signature and installs to `%LOCALAPPDATA%\Programs\relate` |
| `.rl` file, native directory, markdown vault | All three create, persist and re-query |
| Multi-hop Cypher, vector index, full-text index, `SEARCH` | Work; vector search is an exact scan and Relate does not embed text |
| Python `relate-db` 1.5.0 on Python 3.13 | Works, including `cursor.graph()` |
| `@relate/relate-wasm` 1.5.0 (run in Node) | Works; 7.3 MB `.wasm`; vectors and full-text run |
| `relate serve --http --mcp` | Works; MCP tools are `read_cypher`, `write_cypher`, `get_schema` |
| Two HTTP transactions writing the same node | First commit wins; second returns `write-write conflict` |

What broke:

- The bundled agent skill says the PyPI and npm packages are "pending first publish". Both are live at 1.5.0.
- The skill's Python example `db.execute("BEGIN")` fails with a parse error. Use `conn.autocommit = False` and `conn.commit()`.
- A `.rl` file cannot be opened by a second process even with `--read-only` while a writer holds it (exit 5, `storage locked`).
- `relate info t.rl` fails; the form is `relate info --database t.rl`.
- Telemetry is on by default (`relate telemetry off`).
