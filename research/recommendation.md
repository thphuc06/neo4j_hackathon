# Recommendation

Written 2026-12-04. Build **Shipset** (working title). Fallback: **RelDiff**. Both are described in full in `ideas.md`.

## Why Shipset, against the rubric

| Criterion | Points | Why Shipset scores |
|---|---|---|
| Relate and connected context | 30 | The main feature is a path query: follow `DERIVED_FROM` from a changed value to every document that still carries the old one. Judges can open the committed store with one CLI command and run the same query. |
| Functionality and completeness | 25 | The core runs without a key. Four deterministic checks and the preview, change, and correction flow are available from the graph. |
| Usefulness | 20 | Named user (export documentation clerk) and a cost that can be cited: amendment fees and release delays (https://www.maersk.com/support/faqs/when-does-a-shipping-instruction-amendment-charge-apply, https://www.freightwaves.com/news/document-drudgery), and document sets refused at first presentation (https://www.tradefinanceglobal.com/letters-of-credit/presentation-of-documents/). |
| Documentation and reproducibility | 15 | `pip install`, one command to run, store in the repo as JSON text. |
| Creativity | 10 | No trade-document entry among 170 submissions (https://relate.devpost.com/project-gallery); the crowded themes are agent memory and code graphs. |

It also answers the three best-evidenced pains in `pain-points.md` (stale facts, contradictions, untraceable answers) without competing head-on with the 30 agent-memory entries.

Deterministic checks, changes, and suggested questions run without a key. Optional free-text Ask and Email use Claude. The judge can also query the graph through their own MCP host.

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
shipset/api.py          local FastAPI server: workspace graph, findings, previews, and changes
      |
      v
web/index.html          one SVG shipment graph with Ask, Findings, and Re-issue

relate serve --database data/store --mcp stdio --read-only    <-- optional: coding agent
```

| Part | Choice | Reason |
|---|---|---|
| Store | Directory, JSON codec, `data/store/` | Readers beside the writer; readable `git diff` (https://relatedb.ai/docs/guides/storage/choose-a-store-layout.md) |
| Engine access | Python `relate-db` 1.5.0, one connection on one thread | Connections are thread-bound (https://relatedb.ai/docs/reference/api/python.md) |
| Transactions | `conn.autocommit = False`, `conn.commit()` | `execute("BEGIN")` fails in Python (tested locally) |
| Graph view | SVG and JavaScript | Groups shipment documents and highlights cited graph nodes |
| Version | Pin Relate 1.5.0 in the README | Five releases in two weeks (https://github.com/relatedb/relate/releases) |
| Avoided | MCP `write_cypher` with `CREATE ... RETURN`; nodes with 256+ outgoing edges | Open bugs #1134 and #1163 (https://github.com/relatedb/relate/issues) |

## Original 7-day plan

| Day | Date (Vietnam) | Deliverable | Done when |
|---|---|---|---|
| 1 | Dec 5 | Schema, constraints, seeded generator, six shipments in `data/store/` | `relate -d data/store --read-only -c "MATCH (s:Shipment) RETURN count(s)"` returns 6 |
| 2 | Dec 6 | Parsers for eight document types, `DERIVED_FROM` wiring | Every issued value traces to a source value. **Fallback decision point** |
| 3 | Dec 7 | Three checks, change transaction, `shipset check` CLI | Planted errors in two shipments are all found; clean shipments report nothing |
| 4 | Dec 8 | Web page: graph, findings list, path highlight | Clicking a finding highlights its exact path |
| 5 | Dec 9 | "Apply change" flow, ripple, text-search comparison panel | Change a seal number; five documents turn red, then green after apply |
| 6 | Dec 10 | Tests, MCP walkthrough, fresh-clone run on Windows, README, licence | A clean clone runs with two commands |
| 7 | Dec 11 | Record video, submit by evening | Submitted at least 12 hours before 09:00 Dec 12 |

## Submission README

The live [README](../README.md) follows the [Devpost template](https://relate.devpost.com/#requirements) and links to screenshots taken from the same UI. Use it for the setup commands, data location, and API-key instructions.

## Demo video script (1:55 target)

Superseded on 2026-12-07 by the [hook-first storyboard and automated recorder](../docs/demo-video.md). The table below is the earlier draft.

Record the browser at 1280×720 using a pristine store. Keep the key off screen. Capture Ask and Email as separate takes with the owner's Anthropic key so the tool output and citations are visible in the recording.

| Time | Screen and action | Narration |
|---|---|---|
| 0:00–0:09 | Start on the [six-shipment workspace](../docs/screenshots/workspace.png). Point to SHP-001 and the draft B/L. | “A late seal change can leave a shipment's paperwork out of sync. Shipset follows each field back to the source that supplies it.” |
| 0:09–0:24 | Click **Preview SHP-001 seal change**. Show the [amber graph and five documents](../docs/screenshots/ripple.png), then point to the old and new seal. | “This preview tests the change in Relate. Five documents would still show the old seal. The preview leaves the store unchanged.” |
| 0:24–0:39 | Click **Apply change**. Show the red findings and open [Re-issue](../docs/screenshots/stale-seal.png). | “Once the change is saved, the clerk can see which documents need a new version and the seal each should use.” |
| 0:39–1:07 | Ask **Why is the draft B/L seal number wrong in SHP-001?** Show a tool step, then click the citation for the source value. | “Ask finds the stale copy and its source. Clicking the citation opens the value on the graph.” |
| 1:07–1:19 | Click **Apply corrections** and show [SHP-001 Ready](../docs/screenshots/corrected-seal.png). | “Shipset records the corrections together and keeps the earlier values for inspection.” |
| 1:19–1:43 | On a reset copy, use **Receive change → Email** with the synthetic [seal email](../fixtures/emails/SHP-001.seal.txt). Show the proposed field, quoted text, and preview. | “A supplier can send the same change in plain language. The clerk sees the quoted evidence and reviews the preview before saving.” |
| 1:43–1:55 | Show the [shipment-first Evidence table](../docs/screenshots/ask-evidence.png) using the ready-to-present question. | “Suggested questions work without a key. The local repo includes the same Relate directory store and a 30-question scripted Ask evaluation.” |

Use owned or licensed footage, graphics, and audio. The owner records and uploads the video and can verify that the final link opens without a login. See the [official rules](https://relate.devpost.com/rules).

## Submission checklist

- [x] Repository public at https://github.com/thphuc06/neo4j_hackathon; first commit `c875074` dated December 4, 2026.
- [x] The public repo has the required topic `relate`, plus `relate-neo4j-hackathon` and `relatedb`.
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
