# Ask and insight: research and verified facts for Phase 7

Written 2026-12-04. This is the briefing every Phase 7 work package reads before coding (PLAN Phase 7). Everything under "Verified" was run on this machine on 2026-12-04 with Relate 1.5.0, Python 3.13, `anthropic` 2.17.0, `neo4j` 6.4.1 and `neo4j-graphrag` 1.24.0. If your result differs, re-run the probe (§6) and report; do not work around it silently.

## 1. Why Phase 7

The pain (README, `pain-points.md`): one late source change leaves several issued documents wrong. Shipset already finds them. What the clerk still does by hand:

| Clerk's next question | Phase 7 answer | Needs a key? |
|---|---|---|
| "Can I present this set now?" | Readiness light per shipment | No |
| "If the carrier changes the vessel, what breaks?" | What-if preview by rolled-back transaction | No |
| "What do I ask the forwarder to re-issue?" | Re-issue list with a copyable request | No |
| "The supplier emailed a change; what exactly changed?" | Email → proposed field changes → preview → apply | Email: yes; "Edit fields": no |
| "Why is this wrong? Where does it come from?" | Ask with cited answer highlighted on the cards; Explain button | Chips: no; free text: yes |

Cost of getting it wrong, for the readiness note: the ICC Banking Commission Technical Advisory Briefing No. 3 (27 June 2022) puts the share of documents refused on first presentation under documentary credits at 65–80% globally, lists conflicting data between documents among the common discrepancies, and names delayed settlement and extra bank fees as consequences. (PDF read, pages 1–3.) Shipset checks cross-document consistency; it does not examine documents the way a bank does, and the UI must not imply that.

## 2. Techniques chosen, and the evidence

| Technique | Source | What we take | Status |
|---|---|---|---|
| Templates first, text-to-Cypher as fallback | Neo4j, "Text2Cypher guide" (https://neo4j.com/blog/genai/text2cypher-guide/) | Router over parameterised query tools; few-shot examples; schema with example values | Read |
| Database-grounded repair loop | CypherGuard, arXiv 2610.41755 (Chen, Wen, Ozsoy, Zhang, 30 Oct 2026) | Validate → execute → feed back the error or empty result; at most 3 repairs; flip relationship direction on empty results. 88.50% execution accuracy on CypherBench, +25.08 points over same-backbone zero-shot; ablation: execution loop −10.78, few-shot −6.60 | Abstract and ablation read |
| Why not zero-shot only | CypherBench, arXiv 2412.18702 | gpt-4o 60.18% on a realistic benchmark | Abstract (research agent) |
| Semantic-layer style templates | dbt semantic layer benchmark (98.2% vs 90.0% reported) | Supports "named metrics/queries beat free generation" | Research agent, not opened |
| Template retriever, query corrector, validator | LlamaIndex `CypherTemplateRetriever`; LangChain `CypherQueryCorrector`; CyVer | Ideas: template routing, direction correction, schema validation | Ideas only, no code copied |
| Show the query and rows behind an answer | Neo4j LLM Graph Builder (Apache-2.0) "Retrieval information" panel | Evidence table and Cypher block under each answer | Design reference |
| Answer citations | Claude API search-result citations | Each row is a `search_result` with `source` = node key; the model's citations point back to node keys → highlight | **Verified live** (§4) |
| Grounded arguments | Claude API strict tool use | `strict: true`, enums for refs, document types, fields | **Verified live** (§4) |
| Structured extraction | Claude API structured outputs | `output_config.format` json_schema / `messages.parse` | SDK and docs; run once in 7G |
| Exact what-if | Relate transactions | Run the real change, then roll back | **Verified** (§5) |

Not used: embeddings or vector search (questions are structural; exact keys exist); LangChain (second framework for the same job); APOC schema discovery (absent in Relate); NeoConverse (no licence; ideas only).

## 3. Verified Relate Cypher for the template catalogue

All ran through `GraphStore.read` on a copy of the committed store.

```cypher
// copies_of: downstream current copies of a value (5 rows for the SHP-001 seal)
MATCH (src:Value {key: $k})<-[:DERIVED_FROM*1..3]-(c:Value {current: true})<-[:STATES]-(d:Document)
RETURN d.type AS document, c.key AS key, c.raw AS raw ORDER BY document

// trace_value: upstream source with the path (pattern predicate in WHERE works)
MATCH p = (v:Value {key: $k})-[:DERIVED_FROM*1..3]->(s:Value)
WHERE NOT (s)-[:DERIVED_FROM]->()
MATCH (d:Document)-[:STATES]->(s)
RETURN d.type AS source_doc, s.raw AS raw, [n IN nodes(p) | n.key] AS path

// readiness: open findings per shipment
MATCH (s:Shipment)
OPTIONAL MATCH (f:Finding {status: 'open'}) WHERE f.key STARTS WITH s.ref + '/'
RETURN s.ref AS shipment, count(f) AS open_findings, collect(DISTINCT f.check) AS checks
ORDER BY shipment

// compare_field: one field across the documents of a shipment
MATCH (s:Shipment {ref: $ref})-[:HAS_DOC]->(d:Document)-[:STATES]->(v:Value {current: true, field: $f})
RETURN d.type AS document, v.raw AS raw, v.norm AS norm ORDER BY document

// compare_shipments: fields that differ between two shipments for one document type
MATCH (a:Shipment {ref: $a})-[:HAS_DOC]->(:Document {type: $t})-[:STATES]->(va:Value {current: true})
MATCH (b:Shipment {ref: $b})-[:HAS_DOC]->(:Document {type: $t})-[:STATES]->(vb:Value {current: true, field: va.field})
WHERE va.norm <> vb.norm
RETURN va.field AS field, va.raw AS a, vb.raw AS b ORDER BY field

// EXPLAIN works and returns 0 rows (use it as the pre-flight check for generated Cypher)
EXPLAIN MATCH (v:Value) RETURN count(v) AS n
```

Notes for 7B:

- Value keys are `SHP-001/<document_type>/<field>@<rev>`; build the starting key from the current value (`{current: true}`), not by guessing `@1`.
- After a change, stale copies still `DERIVED_FROM` the superseded source value; that is how C1 works. `copies_of` on the *new* source value returns nothing until corrections run. Answer "what copies the seal?" from the current *field* (match the source document's value for that field at any rev), and say which copies are stale.
- `value_history`: `(new)-[:SUPERSEDES]->(old)` and `(:Change)-[:INTRODUCED]->(new)`; `Change` has `at`, `summary`, `actor`.
- Keep every result under 200 outgoing relationships per node (CLAUDE.md); none of these queries create any.

## 4. Verified Claude API behaviour (`anthropic` 2.17.0, model `claude-haiku-5-5`)

Probe: one script, three calls, key read from the user environment, never printed.

**Citations from search results.** Request:

```python
blocks = [{"type": "search_result",
           "source": row["key"],                       # graph node key
           "title": "Draft bill of lading seal number",
           "content": [{"type": "text", "text": "Draft bill of lading states seal number RS19252914."}],
           "citations": {"enabled": True}} for row in rows]
resp = client.messages.create(
    model="claude-haiku-5-5", max_tokens=1024, output_config={"effort": "low"},
    messages=[{"role": "user", "content": blocks + [{"type": "text", "text": question}]}])
for block in resp.content:
    if block.type == "text":
        keys = [c.source for c in (block.citations or [])]   # c.type == "search_result_location"
```

Result: text blocks came back with citations of type `search_result_location` whose `source` was exactly the node key we sent. That is the whole highlight mechanism.

Rules learned:

- Citations cannot be combined with `output_config.format` (400). The answer call uses plain text plus citations; extraction uses structured output without citations.
- Do not send a previous answer's cited text back in a user turn (400 under API version 2026-10-21). Each Ask is a fresh single-turn call.
- Adaptive thinking is the default on this model; `output_config={"effort": "low"}` keeps latency down.

**Strict tools.**

```python
tool = {"name": "copies_of", "description": "...", "strict": True,
        "input_schema": {"type": "object", "additionalProperties": False,
                         "required": ["ref", "field"],
                         "properties": {"ref": {"type": "string", "enum": [...]},
                                        "field": {"type": "string", "enum": [...]}}}}
resp = client.messages.create(model="claude-haiku-5-5", max_tokens=1024,
                              output_config={"effort": "low"}, tools=[tool],
                              tool_choice={"type": "auto"}, messages=[...])
```

Result: with `tool_choice` auto, "which SHP-002 documents still show the old vessel name?" returned `tool_use` with input `{"shipment": "SHP-002", "field": "vessel"}`.

**Forced tool choice.** `tool_choice={"type": "tool", "name": ...}` is accepted on Haiku 5.5 but returns 400 on Opus 5.5, Sonnet 5.5 and Fable (documented). Use auto + strict; treat a reply with no `tool_use` as `cannot_answer`. `{"type": "any"}` was not tested; try it in a scratch script before relying on it.

**Structured outputs** (for 7G): `output_config={"format": {"type": "json_schema", "schema": {...}}}`, or `client.messages.parse(..., output_format=PydanticModel)` → `response.parsed_output`. Every object needs `additionalProperties: false` and full `required`. Use `""` for unknown strings; nullable types were not tested.

**Prompt caching.** Haiku 5.5 caches prefixes of at least 512 tokens. Put `cache_control: {"type": "ephemeral"}` on the last static system block (glossary + tool guidance), keep tools and system identical between calls, and check `usage.cache_read_input_tokens > 0` on the second call.

**Pricing used for NFR-13:** $0.10 input / $0.50 output per million tokens.

## 5. Verified what-if by rollback, and reader freshness

Probe on a copy of the store (`relate_probe.py`, §6):

```python
class DryRun(Exception):
    pass

orig = store.transaction
def dry(fn):
    box = {}
    def inner(tx):
        box["r"] = fn(tx)
        raise DryRun()            # GraphStore.transaction rolls back and does not flush
    try:
        orig(inner)
    except DryRun:
        return box["r"]

store.transaction = dry
preview = receive_change(store, "SHP-001", text)   # ChangeResult with the 5 stale seal findings
store.transaction = orig
```

Results: the preview listed the five stale seal values; open findings and the current seal value were unchanged afterwards; `graph.json` was byte-identical. A real change afterwards worked normally. 7A turns this monkeypatch into `GraphStore.transaction(fn, commit=False)` and `receive_change(..., dry_run=True)` (SPEC §7.5).

Reader freshness: after a real committed change with the Python writer still open, `relate -d <store> --read-only` and `--read-only=live` both returned the new seal `RS47882505`. Both readers were opened *after* the commit. `docs/relate-notes.md` (Phase 3) records that bare `--read-only` is a snapshot taken at open, so the long-lived Ask server uses `relate serve --bolt --read-only=live`. 7C confirms over Bolt: start the server, query, commit a change, query again; if `=live` does not show the change, restart the reader after every committed change instead. Record the result in `docs/relate-notes.md`.

## 6. Probes

The two probe scripts lived in the session scratchpad and are reproduced here in short form; re-create them under a temporary folder, never in the repo.

- Claude probe: three calls as in §4 (citations, strict tool with auto choice, forced tool choice). Needs `ANTHROPIC_API_KEY`; costs well under one cent.
- Relate probe: copy `data/store` to a temp folder, open `GraphStore` on the copy, run the §3 queries, the §5 dry run with a hash of `graph.json` before and after, a real change, then the two CLI readers.

## 7. Live run of the v1 `ask` (baseline)

The three README questions returned six shipments, all nine SHP-001 document types, and the two open SHP-003 findings, with Cypher and rows. A further free-form question was answered wrongly. Four causes, each fixed by a Phase 7 design point:

| Cause | Fix |
|---|---|
| The answer step saw the rows but not the Cypher, so it could not tell what the rows meant | Answer call gets question, route and Cypher, rows as `search_result` blocks (SPEC §7.10) |
| No domain semantics and no examples in the generation prompt | Enhanced schema with meanings and enums; few-shot from the catalogue and `docs/queries.cypher` |
| `answer_rows` has hardcoded special cases | Removed; templates carry their own fixed answers |
| Rows carried no node keys, so nothing could be cited or highlighted | Every template returns keys; generated Cypher is told to return `<var>_key` |

The baseline number for SPEC §10.5 is measured by 7D on the full evaluation set.

## 8. Still to verify inside the work packages

| Item | Package | How |
|---|---|---|
| `tool_choice={"type": "any"}` on Haiku 5.5 | 7C | Scratch call; use only if accepted |
| `relate serve --bolt --read-only=live` sees commits made after it started (and accepts `--auth none` with `=live`) | 7C | Verified: yes, about 66 ms behind the commit (docs/relate-notes.md) |
| `Text2CypherRetriever` accepts a question with an appended feedback block via `custom_prompt` | 7C | Verified: yes; the template is `.format`-ted, so it holds no literal braces |
| Structured output with the 7G schema on Haiku 5.5 | 7G | One live call |
| `render_document` → `parse` round trip for all four source types | 7A | Test |
| `navigator.clipboard.writeText` works on `http://127.0.0.1` in Edge | 7F | Browser check (loopback counts as a secure context) |

## 9. Live run: email extraction (WP 7G, 2026-12-04)

`python -m shipset.extract --store <temporary copy> --all`, `claude-haiku-5-5`, structured output, effort low. The `output_config.format` schema of SPEC §7.12 was accepted as written.

| Email (pasted into) | Proposals (status) | Matches the scenario file | Tokens in / out |
|---|---|---|---|
| `SHP-001.seal.txt` (SHP-001) | `seal_no` RS19252914 → RS47882505 (proposed) | Yes | 1835 / 137 |
| `SHP-002.vessel.txt` (SHP-002) | `vessel` INDIGO EGRET → MEKONG DAWN, `voyage` V685E → V185E (proposed) | Yes, voyage taken from a different sentence | 1819 / 489 |
| `SHP-004.tally.txt` (SHP-004) | totals 1,180 cartons, 14,700 kg net, 15,845 kg gross, plus line 1 (proposed) | Yes (norms equal 1180 / 14700.00 / 15845.00) | 1829 / 252 |
| `no-action.txt` (SHP-003) | none; `unclear` says no change is stated | Yes | 1762 / 69 |
| `wrong-shipment.txt` (SHP-001) | `seal_no` → RS30417766 (proposed), `unclear` names the SHP-005 mismatch | Yes | 1750 / 90 |

5 of 5 correct; every quote was found in its email. Total about 9,000 input and 1,000 output tokens, roughly US$0.0014. The SHP-001 run also declined, in `unclear`, to report the unchanged container number and the draft B/L mention.

## 10. Live run: Ask v2 (WP 7C, 2026-12-04)

A copy of `data/store` with the SHP-001 seal change applied; one `AskEngine`, `claude-haiku-5-5`, effort low, `thinking` disabled. Third run, after the fixes listed below.

| Question (ref) | Route / tool | Status | Cited spans | ms | Tokens in / out / cache read |
|---|---|---|---|---|---|
| Why is the draft B/L seal number wrong? (SHP-001) | template / `explain_finding` | answered; names CHG-0001, the clerk and the time | 4 | 6203 | 2000 / 437 / 5836 |
| What has to be re-issued? (SHP-001) | template / `reissue_list` | answered; all five documents | 3 | 3519 | 1942 / 372 / 8059 |
| Where does the draft B/L seal number come from? (SHP-001) | template / `trace_value` | answered; four-step path to the notice, revision 2 | 4 | 8815 | 1572 / 1578 / 8059 |
| Is SHP-003 ready to present? | template / `readiness` | answered; blocked, 2 errors | 2 | 2577 | 422 / 170 / 8059 |
| Which shipments have a commercial invoice gross weight above 5000 kg? | text2cypher, 1 attempt | answered; SHP-002 to SHP-006 with their weights | 5 | 6650 | 2470 / 896 / 11341 |
| What is the weather in Hanoi tomorrow? | refused | `out_of_scope`, no answer call | 0 | 1446 | 106 / 77 / 5836 |
| Why is the draft B/L seal number wrong? (again) | template / `explain_finding` | answered | 2 | 3083 | 2000 / 389 / 8059 |

The cache is read from the first call on (the static router and answer prefixes). `relate serve` ran as one child while the engine was open and none was left after `close()` (`tasklist`).

What the first two runs showed, and the fix for each:

| Seen live | Cause | Fix |
|---|---|---|
| Only the stale copy was cited; the source and the new value were in the answer but uncited | Every fact sat in the primary row's block, so the model cited that block for all of them | `_own_columns`: a column that has its own block (a key, its `_raw`, the change context with `superseded_by`) leaves the primary block, but only when that block made it under the 40-block limit |
| "The results do not show what change caused it" | The evidence list and `superseded_by` name the same value; the second block was dropped as a duplicate, taking the change with it | Blocks for the same key merge their lines |
| The answer pasted `document: …` / `says: …` lines (re-issue list) | Haiku copies result lines when it lists many documents | Rule 5 names the lines not to copy. `copies_result_lines` (two or more lines that start with a result's column name) catches what is left: the template route shows its fixed answer with a notice (NFR-13 allows it two calls); the fallback asks once more with a fixed reminder when its five-call budget allows. In the third run no answer pasted lines |
| "four documents" for a five-document list | Rule 1 asked for at most four sentences | At most five sentences; name every listed item and give the count |
| A fallback answer stopped mid-word | `stop_reason: max_tokens`: the response held a thinking block of about 1,000 tokens although `thinking` was disabled, because the row's value sat in a block with no number (the shipment key was the primary) | `row_primary_key` picks the most specific key (a value key with `@`); `max_tokens` = 2048; a `max_tokens` stop is never shown (fixed answer or `error` with a notice) |

Still open, for 7D to measure (now on Sonnet 5.5, see §11): `trace_value` answers sometimes run a cited restatement onto the sentence before it without a full stop; warm latency is 2.6–8.8 s, above NFR-12's 4 s, mostly answer-call output (the trace answer spent 1,578 output tokens).

## 11. Probe: Sonnet 5.5 agent loop (Ask v3 design, 2026-12-04)

Owner's decision: Ask becomes an agent (the model plans and calls tools; code keeps only the guards) and the model is `claude-sonnet-5-5`. Probe with `anthropic` 2.17.0, two strict tools (`readiness`, `reissue_list`), fake rows, `thinking: {"type": "between_tools"}`, effort low, `tool_choice` auto, a 1,424-token cached system prompt. Question: "Which of SHP-001, SHP-003 and SHP-005 are blocked, and what has to be re-issued for each blocked one?"

| Turn | What came back | ms | Tokens in / out / cache read |
|---|---|---|---|
| 0 | one text block (the plan), then six `tool_use` blocks in the same turn: `readiness` and `reissue_list` for each of the three refs | 3736 | 119 / 332 / 1424 |
| 1 | thirteen text blocks; each fact cited with `search_result_location` whose `source` is the node key we sent inside the `tool_result`'s `search_result` blocks | 4736 | 1474 / 360 / 2214 |

- `search_result` blocks inside `tool_result` content give citations on the final answer, so the agent needs no separate answer call: a one-tool question is two model calls, as in router mode.
- `thinking: {"type": "between_tools"}` was accepted and returned no thinking blocks at effort low. `{"type": "disabled"}` returns 400 on Sonnet 5.5; forced `tool_choice` returns 400 (API docs), so `auto` with strict tools.
- Streaming (`client.messages.stream`): the first event came after 1.1–1.6 s; block starts were `text`, then `tool_use`.
- The answer used Markdown (bold, bullet lists) and two connective sentences without a citation; the agent system prompt asks for plain sentences.
- Cost of the probe: about 3,600 input, 700 output and 3,600 cache-read tokens, under US$0.02.

## 12. Live review of WP 7I: agent mode on Sonnet 5.5 (2026-12-04)

A copy of `data/store` with the SHP-001 seal change applied; one `AskEngine` (default agent mode, `claude-sonnet-5-5`, effort low, `thinking: between_tools`). Times are wall-clock per question; "first step" is when the first `plan`/`step_start` event arrived.

| Question (ref) | Mode | What the agent did | Status | First step ms | Total ms | Tokens in / out / cache read |
|---|---|---|---|---|---|---|
| Why is the draft B/L seal number wrong? (SHP-001) | agent | turn 1: `explain_finding(SHP-001/C1/draft_bl/seal_no@1)` | answered; names CHG-0001, the clerk, the copy chain | 8907 (cold) | 15044 | 1448 / 317 / 0 |
| Which shipments are blocked, and what has to be re-issued for each? | agent | turn 1: `readiness(all)`; turn 2: `reissue_list` for SHP-001, SHP-003, SHP-005 in parallel | answered; three blocked, every document and value | 1586 | 8993 | 4653 / 771 / 30098 |
| Which documents copy the seal number of SHP-001, and which of them are stale? (SHP-001) | agent | `copies_of(SHP-001, container_seal_notice, seal_no)` | answered; five stale copies, source revision 2 | 2435 | 6123 | 1681 / 397 / 19802 |
| How many line items does SHP-004's packing list have, and how many cartons in total? | agent | `run_cypher` with `count` and `sum` | answered; 4 lines, 1140 cartons | 3424 | 6204 | 587 / 254 / 19802 |
| Which shipments have a commercial invoice gross weight above 5000 kg? | agent | `run_cypher` | answered; SHP-002 to SHP-006 with weights, SHP-001 below at 4975 kg | 2674 | 5770 | 2948 / 501 / 19802 |
| What is the freight rate to Rotterdam? | agent | `cannot_answer` | out_of_scope | 2901 | 2902 | 104 / 98 / 9506 |
| Why is the draft B/L seal number wrong? (SHP-001) | router | `explain_finding` | answered | 2387 | 4682 | 2000 / 440 / 0 |

- Planning was the model's own: a sequential step (readiness of all) followed by a parallel turn (three re-issue lists), with a one-sentence plan before each turn.
- A repeat of the first question, warm: 6614 ms; three of four sentences cited (source revision 2, the copy chain, the stale copy); the last sentence ("needs to be re-issued") carried no citation and is shown greyed in the UI.
- The agent drops only the finding-key block (not a graph value) from tool results; every value, source and chain block reaches the model.
- Sonnet 5.5 still writes `**bold**` labels and `- ` bullets for multi-shipment lists despite the prompt; SPEC §7.9 now has the card render that subset safely (7J).
- Cold start: the first question of a fresh engine paid the cache write (first step 8.9 s, over NFR-12's 6 s); every later question read about 20k–30k cached tokens.
- `relate serve` ran as one child and none was left after `close()`.

Email extraction on Sonnet 5.5 (`python -m shipset.extract --store <copy> --all`, structured output with `thinking: between_tools`): 5 of 5 match `fixtures/emails/expected.json` (seal RS47882505; vessel MEKONG DAWN and voyage V185E; tally totals and line 1; nothing for the no-action email; RS30417766 with the SHP-005 mismatch noted). About 1,750–1,830 input and 74–251 output tokens per email.
