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

## Demo video script (Phase 7 draft, 1:58)

Record at 1280×720. Load the API key into the environment before recording; keep secrets off screen. Reset the demo before filming. Record the keyed shots (0:28–0:46 and 1:10–1:36) as separate takes so a slow network can be retried. The owner records, uploads and submits. 7H finalises timings against the built page.

| Time | Screen and action | Narration |
|---|---|---|
| 0:00–0:10 | SHP-001 cards, readiness dots on the tabs; hover "Why it matters" | "The ICC puts first-presentation refusals of letter-of-credit documents at 65 to 80%; conflicting data between documents is a common cause. Shipset follows every value back to its source." |
| 0:10–0:28 | Click Receive change → **Email** mode; paste the supplier email | "A supplier emails a new seal number, in their own words." |
| 0:28–0:46 | Proposals appear with their quotes; click **Preview impact**: amber dashed ripple, banner "Preview: nothing saved" | "Claude proposes the change and quotes where it found it. The preview runs the real change in a Relate transaction and rolls it back: five documents would go stale, and nothing is written." |
| 0:46–0:56 | Click **Apply change**: red ripple, readiness turns red | "Apply it, and the graph marks every stale copy." |
| 0:56–1:10 | **Re-issue** tab: five documents, old → new; click Copy re-issue request | "The re-issue list is ready to send to the forwarder." |
| 1:10–1:36 | **Ask** tab: type "Why is the draft B/L seal number wrong?"; cited answer appears and the cited rows and their lineage light up; open the Cypher block with its route badge | "Ask in plain language. The answer cites graph nodes, so its evidence lights up on the cards, with the exact query underneath. Templates come first; generated Cypher is checked and repaired by the database." |
| 1:36–1:46 | Apply corrections; readiness turns green | "Corrections go in as a transaction, with full history." |
| 1:46–1:58 | Terminal: `python -m shipset evaluate --ask --live` table, then the README MCP section | "Measured on 24 questions, read-only, a fraction of a cent each. The same graph is open to any agent through Relate's MCP server." |

Use only owned or permitted visuals and audio; follow the [official rules](https://relate.devpost.com/rules). Every keyed feature claimed in the README must appear in the video; one that does not is removed from the README before submission (SPEC FR-17 to FR-27 constraints). Replace the 1:46 claims with the measured numbers from 7D.

## Submission checklist

- [x] Repository public at https://github.com/thphuc06/neo4j_hackathon; first commit `c875074` dated December 4, 2026.
- [ ] Owner: add required GitHub topic `relate` (currently absent); add recommended `relate-neo4j-hackathon` and `relatedb`.
- [x] Complete the Gate 5 review and Windows release checks; evidence is recorded in `docs/PLAN.md`.
- [ ] Verify the final pushed public clone, committed store and README.
- [ ] Phase 7 Gate passed (`docs/PLAN.md`); README reflects only what shipped.
- [ ] Owner: record the full working flow including the keyed Ask and Email shots, upload a video no longer than two minutes, and verify it is viewable without login.
- [ ] Owner: complete Devpost form, select Directory mode, disclose AI assistance and third-party tools, and submit by the evening of December 11 Vietnam time (deadline 09:00 December 12).
- [ ] Reopen repository and video in a private window; keep the repository public and tagged through December 17.
- [ ] Confirm no secrets or real personal data appear in the submission or recording.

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
