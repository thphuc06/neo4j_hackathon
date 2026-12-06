# Linking two documents about the same container: research and experiment

Status: research note for the Shipset hackathon entry. Written 2026-12-06. Nothing in `shipset/`,
`data/`, `docs/` or `web/` was changed. Everything new is in `research/`.
Scripts and raw results: [`research/experiments/`](experiments/). Every number in section 5 comes
from a script run named in that section.

**Words used below (for non-specialists).**
*B/L* (bill of lading): the carrier's contract and cargo list; one row per container with a full
container number and a weight. *Stowage plan / bay plan*: a grid that tells the crane where each
container goes on the ship (bay, row, tier = a slot). *VGM*: verified gross mass, the weight the
shipper must declare for a packed container under SOLAS. *Stub*: the shortened container number
printed in a plan cell. *Check digit*: the last character of a container number, computed from the
other ten. *Slot*: bay + row + tier on one ship.

---

## 1. Summary

1. **Do not try to make one fuzzy matcher decide.** Two documents describe "the same container"
   only when two independent channels agree: the *identity channel* (a stub that fits exactly one
   row of a closed list, here the 39 B/L rows) and the *weight channel* (the weight printed for
   that same slot in a third document, NTSB Figure 6). One channel alone proposes; two channels
   agreeing confirm; disagreement goes to a person.
2. **The real PDFs contain a better join key than the container number.** The plan and Figure 6
   share the slot (row + tier). A slot-level finding ("the plan says 6.4 t, the shipper's actual
   weight at the same slot is 28.1 t") is provable for all 20 deck slots without knowing which
   container sits there. The container link is a second, weaker claim built on top of it.
3. **The headline pair is not settled.** `CNU793644` fits only `TCNU7936445`, but Figure 6 prints
   28.1 t at that slot and the B/L says 26,590 kg. The same happens for `MAU470821` /
   `CMAU4708219` (26.0 t vs 27,052 kg). The sources cannot settle these two pairs. An ID-only rule
   would have confirmed both.
4. **Use an LLM only for the grey zone, and never let it write.** It reads a small evidence packet
   (candidates, character differences, Figure 6 value) and returns a strict JSON verdict. A
   deterministic verifier then accepts or rejects it. In the run, Haiku 5.5 linked an unresolvable
   pair that the verifier blocked; Sonnet 5.5 did not.
5. **Never delete, never overwrite.** Each link is a `Decision` node with status, method, evidence
   and a `SUPERSEDES` edge to the decision it replaces. "Current" is a query. Confirm, conflict,
   merge, split and withdrawal were all exercised in a scratch Relate store, with a rolled-back
   transaction leaving no trace.
6. **Business standards beat ML for most of this.** Container identity is ISO 6346/BIC, slot
   position is the BAPLIE `BBBRRTT` cell, B/L and booking numbers are (issuer, number) in DCSA.
   Entity-resolution libraries (Splink, dedupe, Zingg, JedAI) are overkill for 39 rows; borrow
   their ideas (comparison levels, additive weights, three-way decision), not their code.

**Headline numbers** (102 plan cells read by Claude from the crops; 18 labelled `match`, 2
`unresolvable`, 82 `none`; `research/experiments/results/summary.json`):

| Variant | Correct links (of 18) | Wrong links | Links on the 2 unresolvable pairs | Cells sent to a person | LLM tokens in/out, time, cost |
|---|---:|---:|---:|---:|---|
| (a) today's `comparison_candidates` | 0 (never links) | 0 | 0 | 11 candidates, 9 missed | none |
| (b) deterministic, 2 channels | 10 | 0 | 0 | 11 | none |
| (c) b + Haiku 5.5 + verifier | 14 | 0 | 0 (1 before the verifier) | 7 | 18,302 / 2,329, 7.5 s, US$0.003 |
| (c) b + Sonnet 5.5 + verifier | 15 | 0 | 0 | 6 | 18,302 / 2,474, 9.5 s, US$0.061 |
| (b3) b + one-to-one rule (added after seeing b) | 18 | 0 | 0 | 3 | none |

Total API spend for the whole study: **US$0.86** of the US$3 cap.

---

## 2. How the documents relate

### 2.1 The three documents form a triangle

```
   Draft B/L                            Bay 42 loading plan                NTSB report, Figure 6
   39 rows                              grid of cells                      grid of cells
   full container no. (11 chars)        slot (row, tier)                   slot (row, tier)
   weight (kg)                          stub of container no. (9 chars)    weight (t, 1 decimal)
   no slot                              planned weight (t)                 no container no.
        |                                      |                                 |
        |-- identity channel: stub fits -------|                                 |
        |   exactly one B/L row                |-- slot channel: same row+tier --|
        |                                                                         |
        |-------------- weight channel: B/L kg vs Figure 6 t at that slot --------|
```

- The B/L knows *which container* and *how heavy*, not where it sits.
- The plan knows *where* and a *clipped* container number, plus a (wrong) planned weight.
- Figure 6 knows *where* and the shipper's actual weight, no container number.

No pair of documents carries both a full ID and a slot. That is why the owner's link needs a third
document, and why the container number alone cannot confirm it.

What the stub is: on the plan, `CNU793644` is characters 2 to 10 of `TCNU7936445`. The first owner
letter (`T`) and the check digit (`5`) are cut off. Of the 16 reviewed stubs, all have this 9
character form. (One of them, `PZU478918`, is read with a leading `?` by the model.)

### 2.2 What the real documents say (read in `output/pdf/`)

- **Draft B/L, page 1.** Header "TOTAL NET WT: 1052.542 MT"; each row has a container number,
  `SN#` number, and a value under "GROSS WEIGHT (19)". The 39 values sum to 1,052,542 kg
  (`data/ntsb-dca24fm023.json`, `source_total_check`). So the column titled *gross weight* adds up to
  the declared *net* total: its label and its basis do not agree. Treat the weight basis of a column
  as a claim to verify, not a field name. The document is stamped DRAFT.
- **Bay plan.** Header reads "Bay 41(aft)". NTSB's exhibit title and the final report say bay 42.
  The repository's source notes (`data/ntsb-dca24fm023.json`) record the bay-label difference; I did not
  verify the explanation for it.
- **NTSB report text.** 39 containers had their cargo weight re-keyed as 2,500 kg; 20 stood on deck in
  bay 42, 5 below deck in bay 42, 14 in bay 30. The plan VGMs were 6.2 to 6.4 t, while the actual
  weights were 24.5 to 28.6 t (page references for these statements were not recorded).
- **Figure 6.** Actual shipper VGM in every port slot and in the dashed (mis-entered) starboard
  slots. Dashed outline = the 20 deck containers of the 39.
- **Table 1** gives stack totals. Row 12 prints 151.2 t but the Figure 6 values of row 12 add
  to 146.2 t, so one of the two contains a typo.

### 2.3 Identifier scope table

| Identifier | Scope | Identifies by itself? | When you need a second source | Basis |
|---|---|---|---|---|
| Container number, 11 chars (ISO 6346) | Global: owner code is registered worldwide, serial unique inside the owner | Yes, when complete | When it is clipped, misread, or the check digit fails | [ISO 6346](https://en.wikipedia.org/wiki/ISO_6346), [BIC](https://www.bic-code.org/bic-codes/) |
| Owner code (3 letters) + category (`U/J/Z`) | Global (BIC register) | No (names a fleet) | Always | same |
| Serial (6 digits) | Unique inside one owner | No | Needs owner | same |
| Check digit | Derived from the first 10 chars | No (redundant) | Detects typos only | [BIC calculator](https://www.bic-code.org/check-digit-calculator/) |
| Seal number | Unique per seal as marked by its maker or label holder, no global register; DCSA adds only a `sealSource` qualifier | No | Always pair with container and source | ISO 17712:2010 clause 4.2.1 (sample read by the research helper, link not recorded: unverified link); [DCSA domain 3.0.0](https://api.swaggerhub.com/domains/dcsaorg/DCSA_DOMAIN/3.0.0) |
| B/L number, booking number | Unique per issuing carrier (or NVOCC for house B/Ls) | Only as (issuer, number) | When the issuer is missing | [DCSA](https://dcsa.org/standards/bill-of-lading), [Vizion](https://docs.vizionapi.com/docs/formatting-bl) |
| Vessel IMO number | Global, lifetime-stable | Yes | Never | DCSA domain 3.0.0 |
| Voyage number | Carrier-specific; the universal voyage reference is global by design | Only with the carrier | Always pair with vessel/carrier | DCSA domain 3.0.0 |
| Slot (bay-row-tier) | One address on one ship at one moment; the occupant changes every call | No (address, not identity) | Needs vessel + voyage + plan revision; here also the 20/40 ft bay label | [BAPLIE MIG 2.2.1](https://smdg.org/wp-content/uploads/MIGs/BAPLIE/Baplie221-03.pdf) `LOC+147` `BBBRRTT` |
| Plan cell | Local to one page of one document | No | Always | this study |
| VGM / B/L weight | A property of one packing at one time | No, but a good *discriminator* | Needs the weight basis (cargo vs VGM vs container incl. tare) | [IMO MSC.1/Circ.1475](https://wwwcdn.imo.org/localresources/en/OurWork/Safety/Documents/MSC.1%20Circ.1475.pdf) |

BAPLIE carries the full container number including check digit in `EQD+CN` and the position as
`BBBRRTT`; the odd/even bay rule for 20 ft / 40 ft comes from ISO 9711-1 per secondary sources
([Wikipedia: stowage plan](https://en.wikipedia.org/wiki/Stowage_plan_for_container_ships)); the
standard text itself was not read.

### 2.4 Four concrete situations, tested

**1. `TCNU7936445` (B/L p.1, 26,590 kg) vs `CNU793644` (plan row 14, top tier, 6.4 t).**
The stub fits exactly one of the 39 B/L tails, and 3 or more characters separate every pair of B/L
tails (`id_stats.json`). So the identity channel is clean. But Figure 6 prints **28.1 t** at row 14,
tier 92, a 1.51 t gap to 26.59 t, while 18 of the other 20 slots agree with their B/L row within
0.1 t. Table 1's row 14 total (146.2 t) fits the Figure 6 values.
Possible stories: the draft B/L weight changed before the final; the slot holds another box. Neither
can be proved from these PDFs. Label: **unresolvable**. The same holds for row 14 tier 90
(`MAU470821` / `CMAU4708219`, 27.052 t vs Figure 6 26.0 t).

**2. Row 08 / `GESU6768428` with the ambiguous digit.** One digit of the stub is hard to read.
Read with a wildcard for that digit, the stub fits only this B/L row, and Figure 6 prints 27.6 t at
the slot against 27.615 t in the B/L, so variant b can link it. The Sonnet reading of the crop,
`ESU576642`, is two characters off the B/L tail; the model itself declined to link it
(`llm_c_claude-sonnet-5-5.json`, slot 8/1: "two character differences is not an exact match") and it
stays in the review queue. The ambiguity only matters when two B/L rows are compatible, which is the
case for treating an unreadable character as a wildcard against a closed list instead of guessing it.
Label: match, flagged `digit_unread`.

**3. JNCH `OOCU8650488`, conflicting seals.** Container numbers resolve exactly (both have valid
check digits). The seal is a claim, not an identity: the observed sources disagree between `...6183` and `...6383`
(`jnch_check.json`). A fuzzy matcher at similarity 0.9 would merge four pairs of near-identical but
distinct seals in this case and erase exactly the discrepancy the case is about. Seals must be
compared exactly. The B/L and IGM agree with the follow-up, which supports it but does not settle it. Label: unresolvable, keep both claims. A second finding in the same case: the B/L gross
(26,532 kg per container) and the terminal's container weight (30,820 kg) are different quantities,
so their 4,288 kg difference is not a discrepancy until each basis is known.

**4. The Bay 41 / Bay 42 label.** The repository's `comparison_candidates` compares bay strings. On
the 16 reviewed cells it finds 16 candidates when plan and case both say `42`, **0 when the plan
says `41` (the header text) and the case says `42`**, and 16 again when both say `41`
(`bay_label_test.json`). A header copied faithfully silently removes every candidate. Fix: store
both labels as aliases of one `Bay` node and compare nodes, not strings.

---

## 3. Prior work

Facts below were read from the pages linked. The research helper read pages through a fetch tool
that summarises, so wording is paraphrase; I re-opened two claims myself (neo4j-graphrag merges with
`apoc.refactor.mergeNodes`; Graphiti lists Relate as a backend). Versions and dates are as displayed
on 2026-12-06.

| System | Mechanism | What Shipset can borrow | Fit (Python 3.9, Relate, small data, optional LLM) |
|---|---|---|---|
| [neo4j-graphrag](https://neo4j.com/docs/neo4j-graphrag-python/current/user_guide_kg_builder.html) 1.24.0 | `SimpleKGPipeline` with `node_types`, `relationship_types`, `patterns`; resolvers [`SinglePropertyExactMatchResolver`, `FuzzyMatchResolver` (RapidFuzz), `SpaCySemanticMatchResolver`](https://neo4j.com/docs/neo4j-graphrag-python/current/_modules/neo4j_graphrag/components/resolver.html), threshold 0.8 | The "schema is a hint, not a constraint" lesson; document and chunk provenance nodes | Poor: every resolver merges in place with `apoc.refactor.mergeNodes` (needs APOC), Python 3.10+, pairwise string similarity would not equate a 9-char stub with an 11-char number |
| [Graphiti](https://github.com/getzep/graphiti) | Edges carry `valid_at`, `invalid_at`, `expired_at`, `episodes` ([edges.py](https://raw.githubusercontent.com/getzep/graphiti/main/graphiti_core/edges.py)); node resolution tries identity-key match, exact name, MinHash/LSH, then an LLM ([node_operations](https://raw.githubusercontent.com/getzep/graphiti/main/graphiti_core/utils/maintenance/node_operations.py)); an LLM decides which old edges a new edge contradicts; [paper](https://arxiv.org/abs/2501.13956) | **Staged resolution (identity key first, LLM last); invalidate-by-new-edge with episode lists** | Pattern yes, library no: needs an LLM and an embedder; README lists a Relate backend (`graphiti-core[relate]`) but needs Python 3.11+ |
| [LlamaIndex property graph](https://developers.llamaindex.ai/python/framework/module_guides/indexing/lpg_index_guide/) | `SchemaLLMPathExtractor` with `possible_entities`, `possible_relations`, `kg_validation_schema`, `strict` | A validation schema of allowed (subject, relation, object) triples that drops anything else | Idea only: no entity resolution; Python 3.10+ per the research helper |
| [LangChain `LLMGraphTransformer`](https://github.com/langchain-ai/langchain-experimental) | `allowed_nodes`, `allowed_relationships` (tuples), `strict_mode` ([source](https://raw.githubusercontent.com/langchain-ai/langchain-experimental/main/libs/experimental/langchain_experimental/graph_transformers/llm.py)) | Allow-list of relation triples | Poor: archived ("no longer maintained"), no resolution |
| [Microsoft GraphRAG](https://microsoft.github.io/graphrag/index/default_dataflow/) | Merges entities with identical title and type; an LLM summarises the descriptions | None for identifiers | Poor: exact-name merge only, LLM-heavy |
| [iText2KG](https://github.com/AuvaLab/itext2kg) | Incremental graph building; entity matching by embedding cosine with thresholds | The incremental interface idea | Poor: README says conflicts are not handled; needs LLM and embedder |
| [KGGen](https://github.com/stair-lab/kg-gen), [paper](https://arxiv.org/abs/2502.09956) | Dedup via SEMHASH, or KNN cluster then LM; output `entity_clusters` (canonical to variants) | **Keep the canonical-to-variants map so a merge stays explainable and reversible** | Idea only: needs embeddings and LM calls |
| [OntoGPT / SPIRES](https://github.com/monarch-initiative/ontogpt) | LinkML schema; LLM names, then annotators ground them to identifiers; `pattern` regex per ID type, `id_prefixes` | Per-field regex/pattern for IDs in the schema | Poor: grounds to ontology terms, not instance IDs |
| [Splink](https://github.com/moj-analytical-services/splink) 5.0.0 | Fellegi-Sunter with `ComparisonLevel`s, Bayes factor per level, additive match weights, union of blocking rules, term-frequency adjustment | **Discrete comparison levels with additive log2 weights; term-frequency penalty for common values; blocking as a union of rules** (all in variant b) | Library no (PyPI needs Python 3.10+, runs EM, pointless on tens of rows); ideas yes |
| [Fellegi-Sunter 1969](https://en.wikipedia.org/wiki/Record_linkage) (JASA 64(328), DOI 10.1080/01621459.1969.10501049) | Likelihood ratio against an upper and lower threshold: match / possible match (clerical review) / non-match | **The three-way decision**; two channels needed to cross the upper threshold | Yes as a rule. I did not read the paper itself; summary from the Wikipedia article. Assumes independent features, which is why the two channels must be independent |
| [dedupe](https://github.com/dedupeio/dedupe) 3.0.3 | Learns blocking predicates and a classifier by active learning; labels are only match/distinct | Ask a human about the most uncertain pairs | Overkill; no "undecided" label |
| [Zingg](https://github.com/zinggAI/zingg) | Learned blocking and classifier, "can't say" label | none | No: Spark, AGPL |
| [pyJedAI](https://github.com/AI-team-UoA/pyJedAI) | Block building, block purging/filtering, meta-blocking edge pruning ([docs](https://pyjedai.readthedocs.io/en/latest/code/_autosummary/pyjedai.comparison_cleaning.html)) | Drop blocks that are too big | Overkill for 39 rows |
| [py_entitymatching](https://github.com/anhaidgroup/py_entitymatching) | Blocking, matching, debugging workflow, supervised | The "debug the matcher" step | Overkill: pandas + scikit-learn, supervised |
| [Ditto](https://github.com/megagonlabs/ditto) | Serialises records as `COL x VAL y`, fine-tunes a language model | The record-to-text serialisation for an LLM packet | No: needs training pairs and PyTorch |
| LLM entity matching: [Peeters & Bizer 2023](https://arxiv.org/abs/2305.03423), [Peeters, Steiner & Bizer, EDBT 2025](https://arxiv.org/abs/2310.11244), [Wang et al., "Match, Compare, or Select?"](https://arxiv.org/abs/2405.16884) | Zero-shot prompts match fine-tuned models on hard tasks; no single best prompt; "select among candidates" gave the clearest gain; models can explain decisions (abstracts only) | **Ask the model to select among a short candidate list, with rules in the prompt** | Yes, as the optional step. The abstracts give no cost or reliability guarantees, which is why the verifier exists |
| [Senzing](https://senzing.com/principle-based-ER/) | Real-time resolution; earlier assertions are re-evaluated when new records arrive; "how" and "why" traces; principle rules, no LLM (vendor pages) | **Re-resolution on new data and an explainable resolution path** | Commercial; use the idea |
| [W3C PROV-O](https://www.w3.org/TR/prov-o/) | `Entity`, `Activity`, `Agent`; `wasDerivedFrom`, `wasGeneratedBy`, `wasInvalidatedBy`, `wasRevisionOf` | **Edge names for derivation and revision** | Yes: vocabulary only, as plain labels in Relate |
| [Docling](https://github.com/docling-project/docling) | Layout-aware PDF conversion, tables; per-item page and bounding box (from a search summary, not an opened page) | Cell grid extraction with boxes if reading plans by LLM proves unreliable | Defer: needs Python 3.10+, not needed for a first version |

**Where plain code or a standard is the better answer.**
- *Container identity*: ISO 6346 plus the BIC owner register. A check-digit routine (already in
  `shipset/normalize.py`) validates a full number. It cannot choose a first letter for a clipped stub:
  all 26 first letters complete to a valid number (`id_stats.json`, 26 of 26). Across the 39 B/L rows
  it detected 2,424 of 2,457 single-digit substitutions (98.7%) and 215 of 216 adjacent swaps, so it is
  a good *verifier of what was read*, not a linking key.
- *Slot position*: BAPLIE already defines `BBBRRTT`; store the cell as that string plus bay aliases.
- *B/L and booking numbers*: (issuer, number) pairs per DCSA; not a matching problem.
- *Seals*: exact comparison only (section 2.4, situation 3).
- *Fuzzy/embedding matchers*: wrong tool for identifiers. Across the 39 B/L tails the closest pair
  differs in 3 characters, so edit distance 2 is a safe candidate gate on this list, but only because
  the list is closed. Open lists need exact keys.

---

## 4. Proposed design

### 4.1 Resolution pipeline

```
 extract (LLM, optional)   ->  blocking  ->  comparison levels  ->  three-way rule  ->  LLM adjudication  ->  verify  ->  write
 stub + position + weight      scope:        id: exact|wildcard|   link >= 9 and no       only 'review' cells   deterministic   Decision
 per cell, '?' for unread      vessel,       edit1|edit2|far       negative feature       (evidence packet,    checks; a link  nodes,
                               voyage, bay   weight at slot        review >= 0           strict JSON)         the checks      never
                               alias set     cohort gate (below)   else none                                  contradict      overwrite
                                                                                                                is refused
```

1. **Blocking (scope).** Candidates come from one shipment's closed list (the B/L), the cell's
   bay alias set, and the slot. Union of two blocks: *ID-close* (at most 2 mismatches, wildcards
   allowed) and *weight-close* (B/L weight within 0.1 t of the weight printed for that slot).
2. **Features, as discrete levels with fixed weights** (log2-style points set by reasoning before
   looking at results, not estimated: tens of rows are too few for EM):

| Feature | Levels and points |
|---|---|
| ID against B/L characters 2-10 | exact +8, wildcard-compatible +7, 1 character off +3, 2 off +1.5, farther -4; minus 3 for each additional row at the same or better level (term-frequency idea) |
| Weight at the slot (Figure 6) | agrees within 0.1 t: +5 minus 0.5 x log2(rows in that weight band); within 0.5 t: -2; otherwise -6; no value printed: 0 |
| Cohort gate | plan weight within 0.3 t of Figure 6 means the slot was booked correctly, so it is not in the mis-entered set the B/L describes: -8 |

3. **Rule.** `link` if score >= 9, the best row leads the next by at least 4, and no feature is
   negative. `review` if score >= 0 or an ID fit is contradicted by the weight. Otherwise none. By
   construction, ID alone (max +8) never links; ID plus weight does. Sweeping the link threshold
   from 7 to 12 never produced a wrong link (`summary.json`, `link_threshold_sensitivity_variant_b`).
4. **LLM adjudication** (section 4.2) for `review` cells only.
5. **Verification and write** as one transaction; a rejected proposal is kept as a `proposed`
   decision with the reason, so the queue shows why.

### 4.2 What the LLM reads, returns, and how it is checked

*Reads* (about 1.6k input tokens per case, `adjudicate.py`): a fixed system prompt (ontology
snippet: stub format, closed list, glyph confusions, weight rules, "prefer needs_review") and a
packet with evidence ids `E1..En`: the stub as read; the slot; up to 5 candidate rows each with
container, B/L page, kg, a character-by-character comparison, and B/L minus Figure 6 in tonnes;
the Figure 6 value. No raw PDF, no unrelated rows.

*Returns* (strict schema, `additionalProperties: false`, all keys required, no forced tool choice):
`decision` in {`link`, `none`, `needs_review`}; `candidate_id` in {`C1`..`Ck`, `NONE`};
`relation` in {`SAME_CONTAINER`, `DIFFERENT_CONTAINER`, `UNDETERMINED`}; `evidence_ids` (enum of
the ids it was given); `reason` text. Citations are not used because they cannot be combined with
structured output (repository rule in `CLAUDE.md`); evidence ids play that role.

*Verified before anything is written* (`verify()` in `adjudicate.py`; any failure keeps the cell in
review):
1. the chosen candidate is one of those shown;
2. at most 3 characters differ and at most 2 are unread;
3. a weight exists for the slot and agrees with the candidate within 0.1 t;
4. the slot is inside the mis-entered cohort (plan weight differs from Figure 6);
5. no other weight-compatible row is as close by ID;
6. the answer cites the stub and at least one more evidence id.

A *relation type* proposal works the same way: the model may only choose from the ontology's
enumeration; a type it wants that is not in the list goes to a separate "proposed relation type"
queue and never creates an edge. I tested only the three-value enum above, not open relation
proposals.

### 4.3 Graph model

```
(Source {key, title, sha256})-[:STATES]->(Obs {key, kind: plan_cell|bl_row|fig6_cell, page, ...})
(Obs bl_row)-[:FOR_CONTAINER]->(Container {key: ISO number})
(Decision {key, type: SAME_CONTAINER|SAME_AS, status, method, score, reason, seq})
        -[:FROM]->(Obs plan_cell | Container)   -[:TO]->(Obs bl_row | Container)
        -[:SUPPORTED_BY {role}]->(Obs)           -[:SUPERSEDES]->(older Decision)
(Obs newer)-[:REVISES]->(Obs older)
```

- Observations are immutable. A Decision is never edited; a change is a new Decision that
  `SUPERSEDES` the old one. "Superseded" is derived (a decision someone supersedes); the status of
  the old node is not rewritten.
- Statuses: `proposed` (rule or LLM/human suggestion awaiting review), `confirmed`, `rejected`.
  `method` records who or what decided: `rule:b`, `llm:sonnet-5-5+verify`, `human:reviewer`.
- Current view: `MATCH (d:Decision)-[:FROM]->(p) WHERE d.type='SAME_CONTAINER' AND NOT
  (d)<-[:SUPERSEDES]-() RETURN p.key, d.status, d.key`. As-of or history: follow
  `[:SUPERSEDES*1..n]`.
- Keep every node under 200 outgoing relationships (`CLAUDE.md`): give each document page its own
  `Source` node when a document has hundreds of rows.
- Findings (planned below cargo, etc.) are computed from the *current* confirmed decisions plus
  slot-level observations, so withdrawing a link removes the container-level finding from the view
  but leaves history.

### 4.4 Incremental update rules

| New document says | What happens | Graph effect |
|---|---|---|
| Confirms a pending link (e.g. a signed final plan lists `TCNU7936445` at row 14) | New `confirmed` Decision supersedes the `proposed` one; the new document's observation is added to `SUPPORTED_BY` | Old decision stays; current view shows confirmed |
| Gives a conflicting number (B/L revision changes 26,590 to 28,100 kg) | New observation `REVISES` the old; the pair is re-scored; if it now passes, a new confirmed decision supersedes the conflicted proposal | Both weights remain readable; the conflict flag lives on the old decision |
| Contradicts a confirmed link (gate-out report puts the box in another bay) | A `rejected` Decision supersedes the confirmed one; derived findings drop out of the current view | Nothing deleted; the earlier confirmation remains traceable |
| Reveals two containers are one (typo `MAGU5727707`, check digit invalid; `MAGU5727701` valid) | `SAME_AS` Decision from alias to canonical; **resolution happens at read time** by following confirmed, unsuperseded `SAME_AS` decisions; no edges are rewritten | Observations stay attached to their original `Container` |
| Shows a merge was wrong | A `rejected` Decision supersedes the merge; the same read query returns the alias as itself again | Split is a query result, not a data repair |
| Retracts an extraction (page re-read) | New `Obs` with `REVISES`; dependent decisions are re-scored | No silent deletes |

### 4.5 Relate behaviour, tried in a scratch store first

`decision_graph_demo.py` ran all rows above on a throwaway store in a temp directory (it does not
touch `data/`). Two of the document events (the B/L revision, the withdrawing gate-out report) and
the merge example are **synthetic**, labelled as such in the script. Outcomes in
`results/relate_probe.json`:

- Worked: variable-length `[:SUPERSEDES*1..5]` ordered by a property; pattern predicate
  `WHERE NOT (d)<-[:SUPERSEDES]-()`; `OPTIONAL MATCH ... WHERE NOT (pattern)` with `coalesce`;
  `count(DISTINCT)` with `collect` and `ORDER BY`; `EXPLAIN` as a pre-flight; a two-hop evidence
  trace Decision -> Obs <- Source.
- A transaction that raised after writing a decision left 30 decisions before and 30 after.
- Counts: 20 decisions after ingest (10 confirmed, 10 proposed), 16 confirmed after the human and
  LLM confirmations, then a 3-step history for slot 14/1 (proposed, confirmed on revision, rejected
  on withdrawal), then a merge and a split that return `MAGU5727701` and then `MAGU5727707`.
- **Hazard found:** `MERGE (c:Container {key: K, number: N, valid_check: true})` on a node that
  already exists with only `key` and `number` creates a *second* node with the same key (my first
  run produced duplicate rows and duplicate `TO` edges from it). Always `MERGE` on `key` alone and
  `SET` the rest. Worth adding to `docs/relate-notes.md`.

---

## 5. Experiment

### 5.1 Ground truth: how it was built

Hand-built from the documents by one person (me), in `build_ground_truth.py`, output
`ground_truth.json` (20 labelled slots, each with evidence) and `fig6_actual_vgm.json` (Figure 6
transcribed by hand from the crop).

- A plan cell is a *cohort cell* (one of the 39 B/L rows) only if Figure 6 outlines it with a
  dashed line: 20 deck slots, matching the NTSB count of 20 containers on the hatch covers.
  Every other cell is labelled `none`. This is supported because, on the non-dashed slots, the plan weight
  equals the Figure 6 value within 0.3 t (`build_ground_truth.py`).
- `match`: the stub fits exactly one B/L row **and** the Figure 6 weight at that slot agrees with the
  row within 0.1 t. 18 slots; the script asserts the tolerance on every label.
- `unresolvable`: the stub fits one row but Figure 6 contradicts the weight by more than 0.5 t.
  2 slots (row 14, tiers 92 and 90).
- 4 of the 18 `match` labels have an unread digit in the stub (`digit_unread`); results are also
  given with those 4 counted as unresolvable.

**Honest limits of the labels.** The `match` labels use Figure 6, which is also what the weight
channel of variants b and c uses. Those variants are therefore partly graded on their own evidence.
The experiment shows safe behaviour (no wrong links, correct deferral), the effect of reading noise,
and cost. It does not show that the method finds truths no one knew. The labels depend on my reading
of small blurred glyphs and on NTSB Figure 6 being right (Table 1 row 12 shows at least one NTSB
number is off).

### 5.2 Inputs

- **F (primary):** all 102 cells of the three plan crops (36 port, 30 center, 36 starboard), read by
  Sonnet 5.5 vision (`extract_plan_cells.py`, 3 calls, 11,069 input and 4,502 output tokens,
  35.5 s summed, US$0.067). Of the 16 stubs in the reviewed JSON, Sonnet read 11 identically and 5
  differently (slots 16/2, 8/2, 9/1, 11/2, 15/2) by 1 to 3 characters. This is deliberate: it is
  what a live extraction gives, and it includes 82 distractor cells that are not in the B/L.
- **R16:** the 16 reviewed cells in `data/ntsb-dca24fm023.json`, which is what the product uses now.

### 5.3 Variants

| | What it is | Script |
|---|---|---|
| (a) baseline | Repository code: `weight_evidence._observation_rows` then `comparison_candidates` (clipped tail, same bay, unique, plan below cargo). It lists candidates; it never links. | `resolve.py` |
| (b0) ID only | Link when exactly one B/L row is exact or wildcard compatible (diagnostic: "trust the unique stub") | `resolve.py` |
| (b) deterministic | Section 4.1 | `resolve.py` |
| (c) b + LLM | The `review` cells of b go to Haiku 5.5 or Sonnet 5.5; answers are verified (4.2). "raw" = every LLM link counted, "gated" = verified links only | `adjudicate.py c` |
| (d) LLM only | All 102 cells, 5 closest candidates by ID only, no weights shown; raw and gated | `adjudicate.py d` |
| (b2), (b3) | Added **after** seeing the results of b: b2 accepts a 1-2 character misread when it is the single closest ID among weight-compatible rows; b3 adds a one-to-one rule (a row linked to one slot cannot explain another) | `resolve.py` |

Models: `claude-haiku-5-5` with `thinking: {type: disabled}`, `claude-sonnet-5-5` with
`thinking: {type: between_tools}` (both from `shipset.ask.thinking_for`), `effort: low`, structured
output, no forced tool choice. Prices (US$ per million tokens, input/output): Sonnet 5.5 2.00/10.00,
Haiku 5.5 0.10/0.50, from the model table in the `claude-api` skill cached 2026-11-03. I did not
re-check the public pricing page.

### 5.4 Results

All rows: 102 cells (18 match, 2 unresolvable, 82 none) unless marked R16 (16 cells). "Review" = cells
a person must look at. "Right in review" = of those, how many show the right B/L row among the
candidates. "Missed" = match cells with no candidate at all. Source: `results/summary.json`, built by
`summarize.py` from `deterministic.json`, `llm_*.json`.

| Variant | Correct links | Wrong links | Unsafe links on unresolvable | Review | Right in review | Review on unresolvable | Review on none cells | Missed |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| (a) baseline, R16 (today's input) | 0 | 0 | 0 | 16 | 14 | 2 | 0 | 0 |
| (a) baseline, F | 0 | 0 | 0 | 11 | 9 | 2 | 0 | **9** |
| (b0) ID only | 10 | 0 | **2** | 0 | 0 | 0 | 0 | 8 |
| (b) deterministic, R16 | 14 | 0 | 0 | 2 | 0 | 2 | 0 | 0 |
| (b) deterministic, F | 10 | 0 | 0 | 11 | 8 | 2 | 1 | 0 |
| (c) b + Haiku 5.5, raw | 14 | 0 | **1** | 6 | 4 | 1 | 1 | 0 |
| (c) b + Haiku 5.5, gated | 14 | 0 | 0 | 7 | 4 | 2 | 1 | 0 |
| (c) b + Sonnet 5.5, raw = gated | 15 | 0 | 0 | 6 | 3 | 2 | 1 | 0 |
| (d) Haiku 5.5 alone, raw / gated | 9 / 9 | 0 | 1 / 0 | 78 / 79 | 9 | 1 / 2 | 68 | 0 |
| (d) Sonnet 5.5 alone, raw / gated | 3 / 3 | 0 | 1 / 0 | 35 / 36 | 15 | 1 / 2 | 19 | 0 |
| (b2) plain rule, post hoc | 17 | 0 | 0 | 4 | 1 | 2 | 1 | 0 |
| (b3) plain rules + one-to-one, post hoc | **18** | 0 | 0 | 3 | 0 | 2 | 1 | 0 |

Counting the 4 `digit_unread` cells as unresolvable instead (`summary.json`,
`unread_as_unresolvable_variant_b`): b links 9 correct and 1 on an "unresolvable" cell (the wildcard
slot 15/3), with 5 review cells on "unresolvable" labels. The ranking of variants does not change.

**Wrong links, listed individually.** None. No variant linked a cell to a different container than its
label, and none linked a `none` cell, in any run above or in the repeat runs. The only
*unsafe* events (a link on a cell the sources cannot settle):

| Where | Slot | Linked to | Why it should not have been linked |
|---|---|---|---|
| (b0) | row 14, tier 92 | `TCNU7936445` | Figure 6 28.1 t vs B/L 26.59 t |
| (b0) | row 14, tier 90 | `CMAU4708219` | Figure 6 26.0 t vs B/L 27.05 t |
| (c) Haiku raw | row 14, tier 92 | `TCNU7936445` | model saw the 1.51 t contradiction, linked anyway; **verifier rejected** ("B/L weight 26.590 t contradicts Figure 6 28.1 t") |
| (d) Haiku raw | row 14, tier 92 | `TCNU7936445` | no weights shown to the model; verifier rejected |
| (d) Sonnet raw | row 14, tier 90 | `CMAU4708219` | no weights shown; verifier rejected |

**Review queue of the best LLM variant** (b + Sonnet 5.5, 6 cells):

| Slot | Stub read | Proposed | Why a person is needed |
|---|---|---|---|
| 14/1 | `CNU793644` | `TCNU7936445` | ID exact, weight contradicts (unresolvable) |
| 14/2 | `MAU470821` | `CMAU4708219` | same (unresolvable) |
| 8/1 | `ESU576642` | `GESU6768428` | 2 characters off; weight agrees; model declined |
| 9/1 | `MAU654863` | `CMAU8549835` | 3 characters off; weight agrees (25.946 t vs 25.9 t), but a second row has a similar weight |
| 15/2 | `RHU689000` | `TRHU8690004` | 2 characters off (6/8 confusions); weight agrees, but other weights also fit |
| 9/4 | `MAU474825` | `CMAU4708219` | not a cohort slot, and Figure 6 prints no weight there; 2 characters off a B/L tail (false candidate) |

Three of the six are real matches whose only problem is reading noise; the one-to-one rule of b3
resolves them (and links no wrong one) but it assumes unclaimed rows are not hiding elsewhere, and 19
of the 39 B/L rows are stowed outside this deck.

**Stability.** A second run of (c) gave the same decisions for Sonnet (15 correct, 0 unsafe) and for
Haiku (14 correct, 1 unsafe raw, 0 gated).

**Cost and time of the LLM part** (`adjudicate.py` output, `spend.json`):

| Step | Calls | Tokens in / out | Wall time (8 threads) | Sum of call times | US$ |
|---|---:|---|---:|---:|---:|
| Reading the plan crops (Sonnet 5.5, all variants share it) | 3 | 11,069 / 4,502 | 35.5 s (sequential) | 35.5 s | 0.067 |
| (c) Haiku 5.5 | 11 | 18,302 / 2,329 | 7.5 s | 47 s | 0.0030 |
| (c) Sonnet 5.5 | 11 | 18,302 / 2,474 | 9.5 s | 57 s | 0.0613 |
| (d) Haiku 5.5 | 102 | 190,459 / 19,808 | 35.9 s | 274 s | 0.0289 |
| (d) Sonnet 5.5 | 102 | 190,459 / 19,541 | 50.7 s | 394 s | 0.5763 |
| **Whole study** (includes repeat runs and a crashed first attempt, 272 calls) | | | | | **0.8592** |

Per review case: about US$0.0003 (Haiku) and US$0.0056 (Sonnet), 4 to 5 s.

### 5.5 What the numbers do and do not say

- The plain, deterministic two-channel rule is what removes unsafe links. The LLM adds 4 to 5 links
  (14 or 15 vs 10), and a rule written after the fact (b3) reaches 18 without any model. So **for
  this case the LLM is a convenience for glyph-noise cases, not a necessity**. Its other uses, which
  I did not measure, are reason text for the reviewer and relation types outside a fixed rule.
- Given only IDs (variant d), Sonnet was cautious (3 links, 36 cells to review) and Haiku linked more
  (9) and also proposed the unsafe row-14 link. Both are safe only because of the verifier.
- Reading noise is the dominant cost of exact matching: with R16 (clean stubs) the repository's
  candidate generator already finds 14 of 16, but on the realistic input F it misses 9 of 18.
- Variants b2 and b3 were written after I saw b's results; their 17 and 18 are optimistic. The
  threshold sweep for b (7 to 12) shows 7 to 15 correct links and still no wrong link.
- Small and single-case: 102 cells from one plan page, one prompt per variant, one labeller, no
  confidence intervals. Run on Python 3.13 (the repository targets 3.9; the new scripts use only the
  standard library, `anthropic` and `shipset`, but I did not run them on 3.9).

### 5.6 Other checks

- All 39 B/L numbers pass the ISO 6346 check. Of 2,457 single-digit substitutions, 33 (1.3%) still
  pass the check, and so do 1 of 216 adjacent swaps (`id_stats.json`).
- Of the 82 non-cohort cells, none matches a B/L tail within 1 character, 2 are within 2, and 10
  within 3 (`id_stats.json`). Edit distance 2 is therefore a usable gate on this
  closed list but yields false candidates (the `9/4` case), which is why a weight channel is needed.
- Slot-level finding without any container link: for the 20 cohort slots, Figure 6 minus the plan
  weight is between 18.9 and 22.3 t (`build_ground_truth.py`, hand-transcribed Figure 6).

---

## 6. Next steps sized for a hackathon

**Build first (about one day).**
1. Add slot-level observations and the two-channel rule: a `FigureSlot` observation per Figure 6
   cell, `bay alias` nodes, and `link / review / none` from the table in 4.1. Plain Python, no new
   dependency. This alone removes the unsafe ID-only link and turns the demo's headline into an
   honest "slot discrepancy proven, container link pending".
2. Store links as immutable `Decision` nodes with `SUPERSEDES` (4.3) and show the review queue with
   the reason text; reuse the existing review table.
3. Make the extraction prompt return `?` for unreadable characters (already in
   `weight_extract._SYSTEM`) and add a `position` (row, level) per cell, so a stub is never the only key.

**Build next (half a day each).** Optional Sonnet adjudication of review cells with the verifier (the
script is a working skeleton); a "why" panel that prints the evidence trace (the two-hop query works);
fix `comparison_candidates` to compare bay aliases, not strings.

**Defer.** Learned weights (EM or active learning), embeddings, Docling, open-ended relation-type
proposals, one-to-one assignment across the whole voyage (needs the other 19 stowage positions),
re-resolution jobs that run when a document is added.

**Could not verify.** ISO 17712 clause text beyond the 2010 sample (link not recorded by the
research helper); the ISO 9711-1 text; DCSA v3 stowage fields (only domain 3.0.0 and event domain
3.1.0 were read); whether container numbers are reused after scrapping (no source found); the
Fellegi-Sunter paper itself; the LLM papers beyond abstracts; the public pricing page; whether the
check digit weighting is described by BIC (the algorithm rests on Wikipedia). Third-party page
contents came through a summarising fetch tool.

**Reproduce.** From `C:\neo4j` with a key in the process environment only:
`.venv\Scripts\python research\experiments\build_ground_truth.py`, `extract_plan_cells.py`,
`resolve.py`, `adjudicate.py c claude-haiku-5-5` (and `claude-sonnet-5-5`, then `d`),
`id_stats.py`, `jnch_check.py`, `bay_label_test.py`, `decision_graph_demo.py`, `summarize.py`.
