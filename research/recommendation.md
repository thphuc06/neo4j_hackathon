# Recommendation

Written 2026-12-04. Build **Shipset** (working title). Fallback: **RelDiff**. Both are described in full in `ideas.md`.

## Why Shipset, against the rubric

| Criterion | Points | Why Shipset scores |
|---|---|---|
| Relate and connected context | 30 | The main feature is a path query: follow `DERIVED_FROM` from a changed value to every document that still carries the old one. Judges can open the committed store with one CLI command and run the same query. |
| Functionality and completeness | 25 | Deterministic, no model, no key. Three checks and one change flow; small enough to finish and test in six days. |
| Usefulness | 20 | Named user (export documentation clerk) and a cost that can be cited: amendment fees and release delays (https://www.maersk.com/support/faqs/when-does-a-shipping-instruction-amendment-charge-apply, https://www.freightwaves.com/news/document-drudgery), and document sets refused at first presentation (https://www.tradefinanceglobal.com/letters-of-credit/presentation-of-documents/). |
| Documentation and reproducibility | 15 | `pip install`, one command to run, store in the repo as JSON text. |
| Creativity | 10 | No trade-document entry among 170 submissions (https://relate.devpost.com/project-gallery); the crowded themes are agent memory and code graphs. |

It also answers the three best-evidenced pains in `pain-points.md` (stale facts, contradictions, untraceable answers) without competing head-on with the 30 agent-memory entries.

**No LLM in the core.** Every finding is a query result, so it cannot cite something that is not in the graph. Plain-language questions come through the judge's own agent over MCP.

**Fallback: RelDiff.** Switch if, by the end of day 2, the document parsers are not producing a clean graph for at least four document types. RelDiff reuses the viewer and needs no domain data.

## What is assumed and needs your confirmation

- That export documentation is a domain you know first-hand. The idea depends on realistic fields and rules.
- That no real company data, templates or earlier code are reused. Everything is synthetic and new.

## Architecture

```
fixtures/*.txt          synthetic source and issued documents (seeded generator)
      |
      v
shipset/ingest.py       parse -> Document, Value, Line nodes; DERIVED_FROM edges
      |
      v
data/store/             Relate directory store, JSON codec, committed   <-- judges inspect this
      ^         ^
      |         |
shipset/checks.py       Cypher: stale values, mismatches, totals
shipset/change.py       one transaction: new Value + SUPERSEDES + re-issue
      |
      v
shipset/web.py          small local server: /graph, /findings, /apply
      |
      v
web/index.html          Cytoscape.js graph, findings list, path highlight

relate serve --database data/store --mcp stdio --read-only    <-- optional: coding agent
```

| Part | Choice | Reason |
|---|---|---|
| Store | Directory, JSON codec, `data/store/` | Readers beside the writer; readable `git diff` (https://relatedb.ai/docs/guides/storage/choose-a-store-layout.md) |
| Engine access | Python `relate-db` 1.5.0, one connection on one thread | Connections are thread-bound (https://relatedb.ai/docs/reference/api/python.md) |
| Transactions | `conn.autocommit = False`, `conn.commit()` | `execute("BEGIN")` fails in Python (tested locally) |
| Graph view | Cytoscape.js (MIT) | Maps directly onto nodes and edges from `cursor.graph()` |
| Version | Pin Relate 1.5.0 in the README | Five releases in two weeks (https://github.com/relatedb/relate/releases) |
| Avoided | MCP `write_cypher` with `CREATE ... RETURN`; nodes with 256+ outgoing edges | Open bugs #1134 and #1163 (https://github.com/relatedb/relate/issues) |

## 7-day plan

| Day | Date (Vietnam) | Deliverable | Done when |
|---|---|---|---|
| 1 | Dec 5 | Schema, constraints, seeded generator, six shipments in `data/store/` | `relate -d data/store --read-only -c "MATCH (s:Shipment) RETURN count(s)"` returns 6 |
| 2 | Dec 6 | Parsers for eight document types, `DERIVED_FROM` wiring | Every issued value traces to a source value. **Fallback decision point** |
| 3 | Dec 7 | Three checks, change transaction, `shipset check` CLI | Planted errors in two shipments are all found; clean shipments report nothing |
| 4 | Dec 8 | Web page: graph, findings list, path highlight | Clicking a finding highlights its exact path |
| 5 | Dec 9 | "Apply change" flow, ripple, text-search comparison panel | Change a seal number; five documents turn red, then green after apply |
| 6 | Dec 10 | Tests, MCP walkthrough, fresh-clone run on Windows, README, licence | A clean clone runs with two commands |
| 7 | Dec 11 | Record video, submit by evening | Submitted at least 12 hours before 09:00 Dec 12 |

## README skeleton (official template)

Template source: https://relate.devpost.com/

```markdown
# Shipset
When one booking detail changes, see which export documents are now wrong, why, and what each should say.

## Use case
An exporter prepares five or more documents per container: commercial invoice, packing
list, shipping instruction, draft bill of lading, health certificate. They repeat the
same facts (container and seal number, weights, consignee, vessel). When a source fact
changes late, some documents are updated and some are missed.

The relationships that matter:
- which document states which value
- which value was copied from which source
- which value has been superseded

## How it uses Relate
- Mode: directory (JSON codec)
- Why this mode: a directory store can be read by the CLI or an MCP client while the app
  is writing, and the JSON codec makes every change reviewable with `git diff`.
- What the graph models: Shipment, Document, Value, Line, Party, Product, Container;
  STATES, DERIVED_FROM, SUPERSEDES, HAS_DOC, HAS_LINE, PACKED_IN.
- Relate features used: variable-length path queries, transactions, full-text index, MCP server.

## Setup and run
Prerequisites: Python 3.9+, Relate 1.5.0 (`irm https://relatedb.ai/install.ps1 | iex`).

    pip install -r requirements.txt
    python -m shipset serve        # opens http://127.0.0.1:8000

Explore the store directly:

    relate -d data/store --read-only -c "MATCH (d:Document) RETURN d.type, count(*)"

Rebuild the store from fixtures: `python -m shipset build`

Optional, with your own coding agent:

    relate serve --database data/store --mcp stdio --read-only

## Where the data lives
`data/store/` (Relate directory store, committed). Source fixtures are in `fixtures/`.
All data is synthetic.

## LLM and API keys
None. No key is needed for any feature.

## What was built during the contest
Everything in this repo, started on <date>. Libraries: Relate (Apache-2.0),
Cytoscape.js (MIT), <web framework>.

## AI assistance
Developed with Claude Code: research, code and documentation drafts, reviewed by the author.

## Known limits
- One writer process per store.
- Fixtures are structured text, not scanned documents.

## License
MIT
```

## Demo video script (1:55)

| Time | Screen | Narration |
|---|---|---|
| 0:00–0:10 | Title card, then a bill of lading with one wrong seal number circled | "One wrong seal number on a bill of lading means an amendment fee and a container that waits. The same fact lives in five documents." |
| 0:10–0:25 | Terminal: `pip install`, `python -m shipset serve`; browser opens | "Shipset keeps a shipment's documents as a graph in Relate, an embedded graph database. Two commands, no API key." |
| 0:25–0:45 | Graph of one shipment, all green; hover a value to show its `DERIVED_FROM` chain | "Each document states values. Each value points to where it was copied from, back to the booking." |
| 0:45–1:10 | Paste a new container/seal notice; ripple; five documents turn red; findings list | "The depot sends a new seal number. One path query finds every document still carrying the old one, and shows why." |
| 1:10–1:25 | Side panel: text search for the old seal number | "Plain search finds the same documents, but not which is the authority or what the value should be. The relationships do." |
| 1:25–1:40 | Click "apply"; all green; terminal `git diff data/store` | "The correction is one transaction. The store is a folder in the repo, so the change is a readable diff." |
| 1:40–1:50 | Coding agent over MCP: "Is the draft B/L consistent with the shipping instruction?" and its answer | "Any agent can ask the same store through Relate's MCP server." |
| 1:50–1:55 | Repo URL, "Built with Relate" in plain text | "Shipset. Context, connected." |

Rules to respect while recording: own footage only, no third-party music or images, no modified Relate logo, no implied Neo4j endorsement (https://relate.devpost.com/rules).

## Submission checklist

- [ ] Repo public at https://github.com/thphuc06/neo4j_hackathon, first commit dated in the Contest Period
- [ ] GitHub topic `relate` (required); `relate-neo4j-hackathon` and `relatedb` (recommended)
- [ ] `data/store/` committed and opens with the pinned Relate version
- [ ] README follows the template: mode, why, what the graph models, setup and run, where the data lives
- [ ] README states "no API key needed"
- [ ] Open-source licence file (MIT)
- [ ] AI-assistance disclosure and list of third-party tools in README and in the Devpost form
- [ ] Devpost "Which Relate mode" field set to Directory
- [ ] Video up to 2 minutes, viewable without login
- [ ] Fresh clone tested on a second machine or clean folder
- [ ] Repo stays public and tagged through Dec 17
- [ ] No real company names, documents or personal data anywhere in the repo

## Open questions for the organizers

Post in the Devpost forum (https://relate.devpost.com/forum_topics) or the Discord linked there.

1. Which Relate release will judges use? Unanswered at https://relate.devpost.com/forum_topics/46048-a-few-questions-about-judging-and-running-entries. We pin 1.5.0.
2. Do judges clone and run every entry, or only shortlisted ones? Same thread, unanswered.
3. The Overview says "extend something you already have" and Rules §3 says new projects only. The rules control, and a new repo with disclosed reuse was confirmed eligible (https://relate.devpost.com/forum_topics/45954-eligibility-question-new-project-that-reads-data-from-an-earlier-personal-project). Not a risk for a from-zero project; ask only if earlier code is reused.
4. Is a directory store with the JSON codec an acceptable "persistent store", given the gallery filter offers only In memory, Directory and Single file? Expected yes.
5. Is narration required to be in English, and are subtitles acceptable? UNVERIFIED; not found in the rules.
6. May the README and video say "Built with Relate by Neo4j" in plain text without implying endorsement?
7. How does the Community Choice public vote work? Announced as "details to come" (https://relate.devpost.com/updates/48091-less-than-9-days-left-submit-your-projects-and-public-voting).

## Feedback for the Relate team (not sent)

Found during the local test; sending needs your approval and `relate feedback enable`.

- The bundled skill says the PyPI and npm packages are pending first publish; both are live at 1.5.0.
- The skill's Python example uses `db.execute("BEGIN")`, which fails with a parse error.
