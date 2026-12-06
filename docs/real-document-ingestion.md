# Real shipping document ingestion

## Use case

A documentation clerk uploads a bill of lading and a terminal report to check whether
the seals recorded on the B/L agree with what the terminal observed. Shipset fills a
review table with one row per container and document. Each row links back to its source.

Start with shipment `OOLU2761862930` from the Jawaharlal Nehru Custom House (JNCH) case
file. The [transcribed case](../data/jnch-3383103.json) retains claims from its original
records and can be used to demonstrate the graph without an API key. For the extraction
demo, upload the original B/L and terminal pages so the values come from the files.
[B/L](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=106) ·
[Terminal incident report](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=88) ·
[Terminal follow-up](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=90)

## Extraction approach

- **Use Claude for the first release.** The optional provider already used for email
  accepts inline PDF and image blocks. Send one document per call and request structured
  output with its document type, B/L reference when visible, and a list of container and
  seal observations. Every observation carries a page number and a short source excerpt.
  Leave unreadable fields empty for review. Use a small set of relevant pages from a public
  case packet to make page references clear and keep unrelated content out of the upload.
  [PDF inputs](https://platform.claude.com/docs/en/build-with-claude/pdf-support) ·
  [Image inputs](https://platform.claude.com/docs/en/build-with-claude/vision) ·
  [Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- **Use the review screen to verify values.** A valid JSON response can still misread a
  character. Page and excerpt fields are model proposals that the reviewer checks against
  the original. Claude's native citations cannot be combined with JSON outputs, and its
  image coordinates are relative to the processed image. Start with page-level evidence.
  A precise overlay requires aligning coordinates to the displayed image.
  [Citation compatibility](https://platform.claude.com/docs/en/build-with-claude/structured-outputs#feature-compatibility) ·
  [Image coordinates](https://platform.claude.com/docs/en/build-with-claude/vision-coordinates)
- **Evaluate PaddleOCR when offline processing or line-level overlays are required.**
  Its local pipeline returns recognized text, line polygons, and recognition scores, and
  PP-OCRv5 has a Vietnamese recognizer. Those outputs still need field mapping and
  container-row association. Keep the reviewer and graph contract common to both paths.
  [PaddleOCR outputs](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/OCR.html) ·
  [Multilingual model](https://www.paddleocr.ai/main/en/version3.x/algorithm/PP-OCRv5/PP-OCRv5_multi_languages.html)

## Review and graph mapping

1. **Extract.** Return a draft with document identity, page, source text, and the raw
   container and seal values. An extraction error leaves the existing graph intact.
2. **Review.** Show the source next to the proposed rows. Compare only exact normalized
   container identifiers within the reviewed B/L case. If a report omits the B/L number,
   the reviewer can select a previously uploaded B/L. The first release stores the
   confirmed rows. Follow-up work can record pre-edit values separately and use Shipset's
   ISO 6346 check digit to flag a mistyped number during review.
3. **Save.** Write the case, documents, container identities and observations as a single
   `GraphStore` transaction. Give uploads a stable identity based on their file digest
   and keep observations attached to the document and container that support them.
   Compare each declared seal with all observed seals for the same container. A repeated
   save should preserve one copy of the same evidence.

Shipset's original [`ParsedDocument`](../shipset/models.py) has one value per field and
its [fixture ingestion](../shipset/ingest.py) chooses one container per shipment. Use
evidence-oriented records for the upload flow so one B/L can contain multiple seals and
multiple documents can report different seals for the same container. A seal mismatch is
a discrepancy between claims. A stale value or superseding B/L requires separate evidence
that a source changed or a new revision was issued.

## Acceptance with case 3383103

| Container | B/L | Incident report | Other terminal evidence |
| --- | --- | --- | --- |
| `DFSU7485925` | `OOLJVC6382` | `OOLJVC6182` | Gate-in and follow-up also report `OOLJVC6182` |
| `OOCU8650488` | `OOLJVC6383` | `OOLJVC6183` | Follow-up reports `OOLJVC6383` |

- Upload the real pages to verify that both container rows survive extraction and are
  associated with the correct document. Compare each raw value and page with the source.
- Save and open each discrepancy from the graph. For `OOCU8650488`, both observation
  records should stay visible because the terminal sources disagree.
- Run the save twice, reopen the case, and confirm the first save, retry and reload
  preserve the same distinct observations and source references.
- Report API extraction separately from a run using the transcribed case. The former
  measures what the model read. The latter verifies mapping and graph behavior.

### Verified run

The live Anthropic API read the three scanned JNCH excerpts and returned all six
expected container and seal pairs. Each supported document type matched after tuning
classification for a formal incident letter. The two terminal documents were linked
to the reviewed B/L reference. The saved Relate graph contained 12 nodes and 15
relationships, including both conflicting observations for `OOCU8650488`. This run
covers these three pages. Extraction accuracy on other documents remains unmeasured.

## Replay the NTSB weight investigation

1. Open [the President Eisenhower case](http://127.0.0.1:8000/?case=public%3ADCA24FM023).
2. Extract **Gross cargo weight** from the archived draft B/L cargo excerpt. Claude proposed
   39 rows that were checked against pages 1–5 of the original and sum to 1,052,542 kg.
3. Extract **Planned VGM** from the archived row 14 plan excerpt. A live replay read
   `CNU793644` and `6.4 Mt` on upload page 1. Review those raw values before saving them.
4. Save both documents to the same weight case. For `TCNU7936445`, the B/L has 26,590 kg and
   the partial plan identifier is a review candidate at 6,400 kg. The 20,190 kg difference is
   conditional on matching the container. The original chart obscures part of the identifier.
5. Use **Ask the evidence graph** to trace the candidate to both documents, then compare the
   NTSB report's 39 incorrect VGM entries with the MAIB report's 2,469 containers compared.
   The citations and lookup steps show the two scopes.

The [audited extraction](../data/ntsb-dca24fm023.json) contains 39 cargo observations and 16
reviewed planned VGM observations. The [source manifest](../data/maritime-sources.json) records
the official documents, page counts, hashes and report-level aggregates. The NTSB final report
establishes the incident-level VGM discrepancy. Its published actual VGM figures are group or
stow-position evidence and do not establish individual full container IDs for these chart cells.

## Linking shortened plan identifiers

The Bay 42 plan prints `CNU793644`, not `TCNU7936445`: the first letter and the check digit are
cut off. An identifier that fits is not enough, so `shipset/resolution.py` uses two independent
channels (design and evaluation in `research/document-graph-resolution.md`).

- **Identifier channel.** The stub is compared character by character with characters 2–10 of
  each B/L number: exact, unread `?`, one or two characters off, or far.
- **Slot-weight channel.** `data/ntsb-dca24fm023-figure6.json` transcribes NTSB MIR-25-06
  Figure 6: the actual verified weight at each deck slot (`BBBRRTT`, for example `0421492`). A
  plan cell and a Figure 6 cell at the same slot are joined by `SAME_SLOT`. The B/L weight must
  agree with the slot weight within 0.1 t.
- **Rule.** Link at 9 points with a 4-point lead and no contradicting feature; otherwise review.
  On the 16 reviewed cells this links 14 and holds 2: both row 14 cells fit their B/L number,
  but Figure 6 prints 28.1 t and 26.0 t where the B/L states 26.59 t and 27.05 t.
- **Bay labels.** The plan header says Bay 41; the case says Bay 42. ISO bay numbering makes
  41, 42 and 43 one 40-foot bay, so bays are compared through `canonical_bay`.
- **Decisions.** Each link is a `Decision` node (`FROM` the plan cell, `TO` the container,
  `SUPPORTED_BY` the B/L row and the slot weight). A new decision `SUPERSEDES` the last; none is
  ever edited. Methods: `rule:two-channel-v1`, `llm:claude-haiku-5-5+verify`, `human:reviewer`.
- **Adjudicator (optional).** *Ask Haiku 5.5 + verifier* sends a numbered evidence packet and
  reads strict JSON. Deterministic checks decide: at most 3 differing and 2 unread characters,
  a slot weight within 0.1 t, a plan weight outside the corrected cohort, no equally close rival
  in the weight band, and citations of the stub plus one more item. An answer that fails stays
  a proposal. Model: `SHIPSET_ADJUDICATE_MODEL`, default `claude-haiku-5-5`.
- **API.** `GET /api/evidence/cases/{key}` adds `resolution` (cells, rule result, current
  decision, history, slot findings). `POST /api/evidence/links/review` records a reviewer's
  confirm or reject; `POST /api/evidence/links/adjudicate` runs the adjudicator.

Live check (2026-12-06, Haiku 5.5): on `CNU793644` the model answered `link` to `TCNU7936445`
while its own reason said the weight contradicts; the verifier kept the cell in review. One call
took 2.3 s, 1,800 input and 151 output tokens, about US$0.0003.
