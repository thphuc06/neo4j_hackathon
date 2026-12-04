# Ranked ideas

Written 2026-12-04. Budget: one person, about 35 hours over 7 days, day 7 reserved for video, README and submission. Deadline is Dec 11 6:00pm PST (https://relate.devpost.com/details/dates), which is 09:00 on Dec 12 in Vietnam.

## Decisions already made

| Decision | Choice | Reason |
|---|---|---|
| Goal | Top-3 finish; favour the 30-point and 25-point criteria | Creativity is only 10 points (https://relate.devpost.com/rules) |
| LLM in the core | **None.** Answers are assembled from the query result with templates | See "Does the wow need an LLM?" below |
| Stack | Python owns a committed store; a local web page (Cytoscape.js) shows the graph | The browser build cannot open a `.rl` or directory store (https://relatedb.ai/docs/reference/api/wasm.md) |
| Domain | Not agent memory, not code graphs | About 30 entries already target agent memory (https://relate.devpost.com/project-gallery) |
| Prior code | Start from zero in a new repo | Rules §3: new projects only (https://relate.devpost.com/rules) |

## Does the wow need an LLM?

No. The research points the other way.

- The complaints about RAG answers are that sources are "misnumbered or hallucinated" (https://github.com/microsoft/graphrag/issues/1871) and that conflicting facts confuse the model (https://github.com/mem0ai/mem0/issues/5352). An answer built directly from a Cypher result cannot cite a node that was not in the result. That is a stronger claim than "our LLM is usually right".
- Judges must supply their own keys, and any keyed feature must be shown working in the video (https://relate.devpost.com/rules). A key-free core removes the largest reproducibility risk from the 30-point and 15-point criteria.
- Graph methods win on multi-hop questions and lose on simple lookups (https://arxiv.org/abs/2502.11371). The wow is the visible path through the graph, which is deterministic.

Where a model still adds value, without a key in our app: the judge's own coding agent connects to the store over MCP (`relate serve --mcp stdio`) and asks questions in plain language. That shows "agents use connected context" with no key handling on our side. A local embedding model is used only by the idea that compares against vector search.

## Ranking

| Rank | Idea | Creativity /10 | Relate /30 | Function /25 | Useful /20 | Docs /15 | Total | Crowding |
|---|---|---|---|---|---|---|---|---|
| 1 | Shipset: one fact, every document | 7 | 25 | 20 | 17 | 13 | **82** | None found |
| 2 | RelDiff: visual diff for Relate stores | 7 | 22 | 21 | 14 | 13 | **77** | In the ideas vault; no entry seen |
| 3 | HopProof: vector vs graph, side by side | 6 | 24 | 19 | 12 | 13 | **74** | Low |
| 4 | Vault Lint: broken promises in a notes vault | 5 | 22 | 20 | 14 | 13 | **74** | Medium |
| 5 | Lot recall trace for seafood batches | 3 | 23 | 20 | 15 | 13 | **74** | High, so ranked below its score |
| 6 | Two Desks: two writers, one ledger | 5 | 22 | 18 | 13 | 12 | **70** | High |
| 7 | Memory with supersession | 2 | 23 | 19 | 13 | 12 | **69** | Very high |

Scores are my estimates. "Shipset" and the other names are working titles; uniqueness is UNVERIFIED.

---

## 1. Shipset: one fact, every document

**Pitch.** When a booking detail changes, Shipset shows which export documents are now wrong, why, and what each should say. **User:** the documentation clerk at a small exporter who prepares the invoice, packing list, shipping instruction, draft bill of lading and health certificate for each container.

**Pain point.**
- Banks refuse a large share of letter-of-credit document sets at first presentation; published figures range from about 50% (https://bura.brunel.ac.uk/bitstream/2438/15662/1/FulltextThesis.pdf) to 65–80% (https://www.tradefinanceglobal.com/letters-of-credit/presentation-of-documents/). The exact current ICC figure is UNVERIFIED.
- Carriers charge to amend a bill of lading after the verify copy (https://www.maersk.com/support/faqs/when-does-a-shipping-instruction-amendment-charge-apply), and errors on the bill can delay cargo release so that demurrage mounts (https://www.freightwaves.com/news/document-drudgery).
- It is the same structural problem as stale and contradictory agent memory (`pain-points.md`, themes C and E), in a domain with a named user and no competing entry.

**Graph model.**

| Label | Meaning |
|---|---|
| `Shipment` | One container booking |
| `Document` | Booking confirmation, container/seal notice, loading tally, invoice, packing list, shipping instruction, draft B/L, health certificate; `role` is `source` or `issued` |
| `Value` | One stated value: `field`, `raw`, `norm` |
| `Line` | A product line: cartons, net kg, gross kg |
| `Party`, `Product`, `Container` | Shared entities |
| `Rule` | A consistency rule between fields |

| Relationship | Meaning |
|---|---|
| `(Shipment)-[:HAS_DOC]->(Document)` | Document set |
| `(Document)-[:STATES]->(Value)` | What the document says |
| `(Value)-[:DERIVED_FROM]->(Value)` | Where the value was copied from |
| `(Value)-[:SUPERSEDES]->(Value)` | A source value replaced an older one |
| `(Document)-[:HAS_LINE]->(Line)-[:OF]->(Product)` | Line items |
| `(Line)-[:PACKED_IN]->(Container)` | Packing |
| `(Rule)-[:COMPARES]->(Value)` | Rule evidence |

```cypher
// Everything made stale by a changed source value
MATCH (new:Value)-[:SUPERSEDES]->(old:Value)<-[:DERIVED_FROM*1..5]-(v:Value)<-[:STATES]-(d:Document)
WHERE v.norm = old.norm
RETURN d.type AS document, v.field AS field, v.raw AS says, new.raw AS should_say;

// Two documents of one shipment that disagree on the same field
MATCH (s:Shipment {ref: $ref})-[:HAS_DOC]->(a:Document)-[:STATES]->(x:Value),
      (s)-[:HAS_DOC]->(b:Document)-[:STATES]->(y:Value)
WHERE x.field = y.field AND x.norm <> y.norm AND a.type < b.type
RETURN x.field, a.type, x.raw, b.type, y.raw;

// Packing list lines must add up to the invoice total
MATCH (pl:Document {type: 'packing_list'})-[:HAS_LINE]->(l:Line)
WITH pl, sum(l.net_kg) AS packed
MATCH (pl)<-[:HAS_DOC]-(:Shipment)-[:HAS_DOC]->(:Document {type: 'invoice'})-[:STATES]->(t:Value {field: 'net_weight'})
WHERE packed <> toFloat(t.norm)
RETURN packed, t.raw;
```

**Relate mode.** Directory store with the JSON codec, committed at `data/store/`. A directory allows a read-only CLI or MCP session beside the running app, which a `.rl` file does not (tested; see `pain-points.md`). The JSON codec makes every change a readable `git diff` (https://relatedb.ai/docs/guides/agents/diffable-memory.md).

**Relate beyond storage.**
- Variable-length traversal over `DERIVED_FROM` is the product: the stale list is one path query.
- A correction is one transaction: the new `Value`, the `SUPERSEDES` edge and the re-issued document versions commit together or not at all.
- Full-text index over `Value.raw` for "where does this container number appear?"
- MCP: a coding agent asks "is the draft B/L consistent with the shipping instruction?" through `read_cypher`.
- `cursor.graph()` returns the exact nodes and edges of each finding for highlighting.

**Wow demo.** A shipment's documents as a live graph, all green. Paste the container/seal notice with a different seal number: a ripple runs along `DERIVED_FROM` and five documents turn red, each with the path that explains why. Click "apply": one transaction, everything green, and `git diff` shows the change in text. A side panel shows plain text search for the old seal number: it finds the documents but cannot say which one is the authority.

**Data.** Synthetic shipments from a seeded generator: fictional exporter, buyers, vessels and products. No real company data. Document layouts are our own.

**LLM and keys.** None. Optional MCP use with the judge's own agent.

**Build estimate: 34 hours.**

| Day | Work | Hours |
|---|---|---|
| 1 | Schema, constraints, seeded generator for 6 shipments, store committed | 5 |
| 2 | Parsers for the 8 document types (structured text fixtures), `DERIVED_FROM` wiring | 6 |
| 3 | The three checks as Cypher, change transaction, CLI `shipset check` | 5 |
| 4 | Web page: Cytoscape graph, findings list, path highlight | 6 |
| 5 | "Apply change" flow, ripple animation, text-search comparison panel | 5 |
| 6 | MCP walkthrough, tests, fresh-clone run on Windows, README | 4 |
| 7 | Video, submission | 3 |

**Risks.**
- Judges are developers, not shippers. Mitigation: open the video with one sentence on the cost of a wrong bill of lading, and keep field names self-explanatory.
- Parsing real document layouts is a time sink. Mitigation: fixtures are structured text we control.
- Domain knowledge is assumed to be yours; confirm.

**Cut-down MVP (20 hours).** Four document types, the stale-value query and the mismatch query, a static graph page with path highlight, no animation, no comparison panel.

**Score reasoning.**
- Creativity 7: change impact is a known pattern, but nobody applied it to trade documents.
- Relate 25: the main feature is a traversal plus a transaction, and the store is readable in the repo.
- Function 20: deterministic, small surface, finishable.
- Usefulness 17: named user, measurable cost, evidence from outside the developer bubble.
- Docs 13: no keys, two commands.

---

## 2. RelDiff: visual diff for Relate stores

**Pitch.** `reldiff a.rl b.rl` shows what changed between two Relate stores, or two git commits of one store, as a coloured graph. **User:** anyone reviewing what an agent or a script did to a graph, including the Relate team.

**Pain point.** Relate has no diff or time travel; the documented route is `git diff` on JSON (https://relatedb.ai/docs/guides/agents/diffable-memory.md). No surveyed project offers a graph diff (`competitive-gaps.md`, gap 2). "Diff View for Graphs" is in the ideas vault (https://github.com/jexp/relate-ideas) with no entry seen.

**Graph model.** A third store holds the diff: `(:Change {kind: 'added'|'removed'|'modified'})-[:OF]->(:Entity {key, labels})`, `(:Change)-[:TOUCHES]->(:Entity)` for relationship endpoints, `(:Snapshot)-[:CONTAINS]->(:Change)`.

```cypher
MATCH (c:Change {kind: 'removed'})-[:OF]->(e:Entity)<-[:TOUCHES]-(r:Change {kind: 'removed'})
RETURN e.key, count(r) AS relationships_lost ORDER BY relationships_lost DESC LIMIT 10;
```

**Relate mode.** Single `.rl` file for the diff result: one portable file to attach to a review.

**Relate beyond storage.** Loads both inputs read-only with `--load`; the diff is itself a queryable graph; MCP lets an agent ask "what did the last run delete?"

**Wow demo.** Run an agent task, then `reldiff before.rl after.rl --open`: green, red and amber nodes, with a Cypher box over the diff.

**Data.** The example stores shipped by Relate's own example repos, or generated ones.

**LLM and keys.** None.

**Build estimate: 28 hours.** Day 1 identity matching by key property; day 2 diff engine; day 3 diff store and queries; day 4 viewer; day 5 git integration; day 6 README and tests; day 7 video.

**Risks.** Matching nodes without a stable key is ambiguous. "Connected context" is weaker: it is a tool about graphs, not a use case served by one. **MVP:** require a key property per label; CLI summary plus a static page.

**Score reasoning.** Creativity 7 (obvious once seen, unbuilt); Relate 22 (deep use, weaker use case); Function 21 (small); Usefulness 14 (developer tool, narrow audience); Docs 13.

---

## 3. HopProof: vector search vs graph context, side by side

**Pitch.** Ask one question; see what vector search retrieved and what the graph retrieved, with the path that made the difference. **User:** developers deciding whether a graph is worth it.

**Pain point.** "When should I use GraphRAG instead of traditional vector-based RAG?" is an open question (https://stackoverflow.com/questions/80000407/when-should-i-use-graphrag-instead-of-traditional-vector-based-rag, body UNVERIFIED). Papers show graphs win on multi-hop and lose on lookups (https://arxiv.org/abs/2502.11371, https://arxiv.org/abs/2506.05690).

**Graph model.** `(:Passage {text, embedding})-[:MENTIONS]->(:Entity)`, `(:Entity)-[:LINKS_TO]->(:Entity)`, `(:Question)-[:ANSWERED_BY]->(:Passage)` for scoring.

```cypher
MATCH (p:Passage) SEARCH p IN (VECTOR INDEX passage_emb FOR $q LIMIT 3) SCORE AS s
MATCH (p)-[:MENTIONS]->(e:Entity)<-[:MENTIONS]-(p2:Passage)
RETURN p.id, e.name, p2.id, s;
```

**Relate mode.** Single `.rl` file: the whole benchmark slice is one download.

**Relate beyond storage.** Vector index, full-text index and traversal in one query; retrieval recall computed in Cypher.

**Wow demo.** Split screen. Left: three passages from vector search, answer passage missing. Right: the same seeds plus one hop, answer passage highlighted with the bridging entity.

**Data.** 200 questions from 2WikiMultihopQA (Apache-2.0, https://github.com/Alab-NII/2wikimultihop) or MuSiQue (CC BY 4.0, https://github.com/StonyBrookNLP/musique).

**LLM and keys.** No LLM. A small local embedding model downloads once; embeddings are precomputed and committed, so judges need nothing.

**Build estimate: 30 hours.**

**Risks.** It is a benchmark viewer, not a product, so Usefulness is low. Entity linking without an LLM is rough. **MVP:** use the dataset's own supporting-fact links as entities.

**Score reasoning.** Creativity 6; Relate 24 (hybrid retrieval is on the "meaningful use" list); Function 19; Usefulness 12; Docs 13.

---

## 4. Vault Lint: broken promises in a notes vault

**Pitch.** Point it at a markdown vault; it finds notes that contradict, cite a superseded note, or depend on something marked obsolete. **User:** teams keeping decisions and runbooks in markdown.

**Pain point.** Typed links are Obsidian's most-liked request (823 likes, https://forum.obsidian.md/t/add-support-for-link-types-link-info-link-metadata/6994); vault owners report "manual 'gardening' never happened" (https://forum.obsidian.md/t/automated-knowledge-graphs-with-cognee/108834).

**Graph model.** Relate's markdown-vault mapping: folder is the label, note is a node, frontmatter links are typed relationships (https://relatedb.ai/docs/guides/storage/obsidian-vault.md). Types used: `SUPERSEDES`, `DEPENDS_ON`, `CONTRADICTS`, `CITES`.

```cypher
MATCH (n)-[:DEPENDS_ON|CITES*1..4]->(old)<-[:SUPERSEDES]-(newer)
RETURN n.name, old.name, newer.name;
```

**Relate mode.** Markdown directory: the store is the vault, and fixes are visible as file changes.

**Relate beyond storage.** Traversal; writes that edit the notes; MCP on the vault.

**Wow demo.** Run on Relate's own ideas vault or a sample decision log; click a finding, see the chain, press "fix link" and watch the `.md` file change.

**Data.** A synthetic decision-record vault; optionally https://github.com/jexp/relate-ideas (licence UNVERIFIED).

**LLM and keys.** None.

**Build estimate: 26 hours.**

**Risks.** "Obsidian/VFS Native" is in the ideas vault and entries exist (notes_graph, Hive). The first writable open rewrites notes. **MVP:** read-only lint report plus graph page.

**Score reasoning.** Creativity 5; Relate 22; Function 20; Usefulness 14; Docs 13.

---

## 5. Lot recall trace for seafood batches

**Pitch.** Given a contaminated raw-material lot, list every finished carton, container and buyer it reached. **User:** quality managers at a processor.

**Pain point.** Traceability is a regulatory requirement for food exporters (specific regulation citations UNVERIFIED here).

**Graph model.** `(:RawLot)-[:PROCESSED_INTO]->(:Batch)-[:PACKED_AS]->(:Carton)-[:LOADED_IN]->(:Container)-[:SHIPPED_TO]->(:Buyer)`.

```cypher
MATCH p = (:RawLot {id: $lot})-[:PROCESSED_INTO|PACKED_AS|LOADED_IN|SHIPPED_TO*1..6]->(b:Buyer)
RETURN DISTINCT b.name, length(p);
```

**Relate mode.** Single `.rl` file per production season.

**Relate beyond storage.** Traversal in both directions; point-in-time filters on edges.

**Wow demo.** Click a lot; the affected path lights up to three buyers.

**Data.** Synthetic. **LLM:** none. **Build estimate:** 26 hours.

**Risks.** At least five entries already do recall tracing (Same Batch, Recall Drill, Recall Trail, Lotline, Symbio; https://relate.devpost.com/project-gallery). **MVP:** one query, one page.

**Score reasoning.** Creativity 3 (taken); Relate 23; Function 20; Usefulness 15; Docs 13.

---

## 6. Two Desks: two writers, one ledger

**Pitch.** Two agents or two people edit one graph through `relate serve`; conflicts are caught, attributed and shown for a human to resolve. **User:** people running parallel agents.

**Pain point.** "Second write obliterates the first. No error, no warning — data just vanishes." (https://news.ycombinator.com/item?id=47368902); "The last writer wins, silently." (https://github.com/anthropics/claude-code/issues/85597).

**Graph model.** `(:Agent)-[:WROTE]->(:Revision)-[:OF]->(:Fact)`, `(:Revision)-[:CONFLICTS_WITH]->(:Revision)`.

```cypher
MATCH (a:Agent)-[:WROTE]->(r:Revision)-[:CONFLICTS_WITH]->(r2)<-[:WROTE]-(b:Agent)
RETURN a.name, b.name, r.value, r2.value;
```

**Relate mode.** Directory store behind one `relate serve` process (one writer process per store, https://relatedb.ai/docs/guides/operate/two-processes-one-store.md).

**Relate beyond storage.** HTTP transactions with optimistic conflict detection (tested locally: second commit fails with `write-write conflict`).

**Wow demo.** Two terminals race; the page shows the losing write as a red revision with both authors.

**Data.** Synthetic. **LLM:** none (scripted agents). **Build estimate:** 30 hours.

**Risks.** Crowded: BlackBox, Paper Trail, Agent Trail, Witness. Write skew is not detected by Relate. **MVP:** scripted race plus conflict list.

**Score reasoning.** Creativity 5; Relate 22; Function 18; Usefulness 13; Docs 12.

---

## 7. Memory with supersession

**Pitch.** Agent memory where a new fact supersedes the old one, never sits beside it. **User:** agent builders.

**Pain point.** "contradictory memories accumulate" (https://github.com/mem0ai/mem0/issues/4956); a 97.8% junk audit (https://github.com/mem0ai/mem0/issues/4573). This is the best-evidenced pain in the research.

**Graph model.** `(:Fact)-[:SUPERSEDES]->(:Fact)`, `(:Fact)-[:FROM]->(:Episode)`, `(:Fact)-[:ABOUT]->(:Entity)`.

```cypher
MATCH (f:Fact)-[:ABOUT]->(:Entity {name: $who}) WHERE NOT ()-[:SUPERSEDES]->(f) RETURN f.text;
```

**Relate mode.** Single `.rl` file per agent. **Beyond storage:** MCP, transactions, vector search. **LLM:** needed for extraction, so a key or a local model. **Build estimate:** 32 hours.

**Risks.** About 30 entries, including ones named Supersede and Recall. **MVP:** not worth building.

**Score reasoning.** Creativity 2; Relate 23; Function 19; Usefulness 13; Docs 12.

---

## Ideas considered and dropped

| Idea | Why dropped |
|---|---|
| Code graph or blast radius | Crowded; established tools with 30k+ stars (`competitive-gaps.md`) |
| Browser-only knowledge graph in a tab | Cannot open the committed store; fails the persistent-store rule on its own |
| Cheaper GraphRAG indexing | Relate does not extract or embed; not a Relate fit |
| Graph-tool onboarding tutor | Weakest evidence (`pain-points.md`, theme F) |

## Reused code disclosure

All ideas start from an empty repo. The submission lists the open-source libraries used (Relate, Cytoscape.js, a web framework) and states that development was AI-assisted, as the rules require (https://relate.devpost.com/rules).
