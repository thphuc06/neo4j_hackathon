# Phase 8: documents from any issuer

Status: plan agreed with the owner on 2026-12-07. This file is the brief for work packages 8A–8E.
It extends [real-document-ingestion.md](real-document-ingestion.md). Read that file first.

## 1. Why this phase exists

On 2026-12-06 the upload pipeline was run on public documents that it had never seen before.

- A customs panchanama (JNCH EasySmart RUDs, pages 49–50) was classified as `unsupported`.
- A Singapore LTA sample B/L lost every weight row because one identifier failed the regex.
- Two seals on one container (customs and shipping line) were saved as `conflicting_observations`.
- A packet without a B/L number could not be saved.

The reading step generalised; the failures are in the schema and in the save rules. Scripts and
results are in `output/pdf/gen-scripts/`; the PDFs are in `output/pdf/generalization/`. Both are
gitignored.

## 2. Expected input (the input contract)

**User.** A documentation clerk, freight forwarder or customs broker who has a shipment's paperwork
and wants to know whether the container-level facts agree across documents.

**Files.** PDF (digital or scanned), PNG or JPEG (phone photo or screenshot), and email printed to
PDF. Packets from customs or court records can run to 100 pages; only a few pages concern
containers. Languages are English and Vietnamese. Excel and EDI (BAPLIE, VERMAS) are out of scope.

**Document families.** Each document type has an *authority*: what kind of claim its rows make.

| `document_type` | Typical titles | Authority | Seals | Weights |
|---|---|---|---|---|
| `bill_of_lading` | B/L, MBL, HBL, sea waybill, draft B/L | declared | yes | gross cargo weight |
| `shipping_instruction` | SI, booking amendment | declared | yes | gross cargo weight |
| `packing_list` | packing list, container load plan (CLP) | declared | sometimes | gross cargo weight |
| `vgm_declaration` | VGM certificate, SOLAS VGM form | declared | rarely | verified VGM |
| `equipment_interchange_receipt` | EIR, gate-in or gate-out slip, phiếu giao nhận container | observed | yes | sometimes |
| `terminal_incident_report` | terminal letter to customs | observed | yes | no |
| `terminal_operations_email` | email thread with the terminal | observed | yes | no |
| `customs_examination_report` | panchanama, examination report, seizure memo, biên bản kiểm tra/kiểm hóa | observed | yes, often several | rarely |
| `weighbridge_ticket` | weighbridge slip, phiếu cân | measured | no | weighed gross mass |
| `stowage_plan` | bay plan, loading plan | planned | no | planned VGM |
| `commercial_invoice` | invoice | declared | rarely | rarely per container |
| `unsupported` | anything else | none | no | no |

A commercial invoice usually has no container-level facts. It must yield an empty list with a
clear message, not an error.

## 3. Three kinds of variation, and the layer that absorbs each

The same document type from two issuers differs in three ways. Each is handled at a fixed layer.
No layer uses per-issuer templates.

1. **Layout and wording.**
   - Variations:
     - "Seal No", "Seal#", "S/N", "Số chì", "Niêm phong", "Bottle seal", "OTL";
     - the seal in its own column, in the marks column, or written as "MSKU1234567 / ML123456";
     - a table versus narrative prose;
     - scanned versus digital; English versus Vietnamese.
   - Layer: **the reader (Claude) with a canonical schema**. The prompt lists label synonyms and
     layouts. The answer is always the same small schema, copied as printed.
2. **Value format.**
   - Variations:
     - numbers written `1,258.00`, `1.258,00`, `1 258,5` or `12.345`;
     - units `KGS`, `KGM`, `MT`, `LBS`, `tấn`;
     - identifiers with spaces or dashes, missing check digits or OCR errors;
     - seal prefixes;
     - B/L numbers printed with spaces.
   - Layer: **deterministic normalisation** (`shipset/evidence_normalize.py`).
     - The raw value is always kept; the normalised value sits next to it.
     - An ambiguous value (`12.345 KGS`, `TONS`) is never silently resolved. It carries a
       warning that the reviewer must confirm.
3. **Meaning.**
   - Variations: which document this is; who speaks (declares, observes, plans or measures); whose
     seal it is (carrier, shipper, customs, terminal); which weight basis (cargo, VGM or planned);
     per container or shipment total; which shipment the file belongs to.
   - Layer: **the claim model and graph rules**.
     - Document type maps to authority.
     - Each seal row carries a party.
     - Each weight row carries a basis and a scope.
     - Files join a shipment through shared references (B/L, booking, shipping bill, bill of entry)
       or shared container numbers. The reviewer confirms when a join is not unique.

Every row becomes a **claim**:
`{container (raw, normalised, identity kind, check digit), attribute (seal | weight basis), raw value,
normalised value, unit, qualifier (party | scope), authority, page, verbatim excerpt, warnings}`.
The graph stores claims; findings compare claims. That is what makes two different invoices
comparable.

**Row-level failure, never file-level.** A row that fails a check goes to `rejected` with a reason
the reviewer can read. The rest of the file stays usable. Only a malformed model response, such as
broken JSON or the wrong shape, fails the whole call.

## 4. Contracts (fixed for 8A–8E)

### 4.1 `shipset/evidence_normalize.py` (no LLM, no network)

```python
CONTAINER_KINDS = ("full", "stem", "clipped", "invalid")
def container_identity(raw: str) -> dict:
    """{'raw', 'normalized', 'kind', 'check_digit_ok': bool | None, 'reason': str | None}.
    full = 4 letters (4th U/J/Z) + 7 digits; check_digit_ok is False when the ISO digit differs.
    stem = 4 letters + 6 digits; clipped = 3 letters (3rd U/J/Z) + 6 digits; else invalid with
    a reviewer-readable reason (e.g. 'category letter must be U, J or Z')."""
REFERENCE_KINDS = ("bill_of_lading", "booking", "shipping_bill", "bill_of_entry", "invoice", "other")
def normalize_reference(kind: str, raw: str) -> str:   # 'ABC/123 - 000' -> 'ABC/123-000'
def normalize_seal(raw: str) -> str:   # drop 'SEAL', 'NO', '#', ':' prefixes, spaces, dashes; upper
def parse_amount(raw: str) -> dict:    # {'value': Decimal, 'ambiguous': bool, 'reason': str|None}
def unit_to_kg(unit: str) -> dict:     # {'factor': Decimal, 'ambiguous': bool, 'canonical': str}
def weight_kg(raw_amount: str, unit: str) -> dict  # {'kg': Decimal, 'warnings': [str]}
DOCUMENT_TYPES  # the table in section 2, in that order
AUTHORITY = {document_type: 'declared' | 'observed' | 'planned' | 'measured' | None}
SEAL_PARTIES = ("carrier", "shipper", "customs", "terminal", "unknown")
```

- `normalize("container_no")` and `iso6346_valid` in `normalize.py` stay as they are and are
  reused. Every container check in `document_extract`, `weight_extract`, `evidence` and
  `weight_evidence` goes through `container_identity`.
- Amount rules:
  - `1,258.00` and `1.258,00` both give 1258.00.
  - `1 258,5` gives 1258.5.
  - A single separator followed by exactly 3 digits (`12.345`, `12,345`) is ambiguous. Read it as
    thousands, and warn.
- Units:
  - kg-type units are `kg`, `kgs`, `kgm`, `kilo(s)`, `kilogram(s)`.
  - Metric tons are `t`, `mt`, `tne`, `tonne(s)`, `metric ton(s)`, `tấn`.
  - `ton(s)` alone is 1000 kg and ambiguous.
  - Pounds are `lb`, `lbs`, `pound(s)`.
  - Anything else is rejected.

### 4.2 Seal extraction answer (`document_extract.extract_document`)

```json
{"document_type": "<section 2 type>", "bill_of_lading": "<str|null>",
 "references": [{"kind": "<REFERENCE_KINDS>", "value": "<as printed>"}],
 "observations": [{"container_no": "...", "seal_no": "...", "seal_party": "<SEAL_PARTIES>",
                   "seal_label": "<label as printed or null>", "page": 1, "evidence": "...",
                   "container": {container_identity}, "warnings": ["check_digit", ...]}],
 "rejected": [{"container_no": "...", "seal_no": "...", "page": 1, "reason": "..."}]}
```

- `bill_of_lading` stays for compatibility. It equals the first `bill_of_lading` reference.
- One observation per seal. A container with a customs seal and a line seal has two rows.

### 4.3 Weight extraction answer (`weight_extract.extract_weight_document`)

```json
{"model": "...", "document_type": "<section 2 type>", "detected_basis": "<WEIGHT_BASES|null>",
 "basis_evidence": "...", "references": [...],
 "observations": [{"basis", "container_id", "raw_amount", "unit", "page", "evidence",
                   "scope": "container" | "single_container_total",
                   "kg": <number>, "container": {container_identity}, "warnings": [...]}],
 "rejected": [{"container_id", "raw_amount", "unit", "page", "reason"}]}
```

- `single_container_total` is allowed only when the document lists exactly one container.
- The model reports whether that holds, and the validator checks that only one distinct container
  appears in the answer.

### 4.4 Review and save payloads (`POST /api/evidence/cases`, `POST /api/evidence/weights`)

- Seal review adds three fields: `references` (list), an optional `case_key` (the reviewer's
  explicit choice), and per row `seal_party` and `seal_label`.
- `bill_of_lading` becomes optional.
- Weight review adds an optional `case_key` of an existing shipment case. `vessel` is required
  only for vessel cases.
- Old payloads must keep working; the current tests stay green.

**Case linking, in order.** The response includes
`linked_by: reviewer | reference | container | new`.

1. An explicit `case_key`, which must exist.
2. A `bill_of_lading` reference joins the existing upload case that holds the same B/L, compared
   on letters and digits only (`APSLBNDNSA0082425` = `APSL/BNDNSA/008/24-25`). Otherwise it gives
   `upload:{normalised B/L}`, created if missing. A file that prints the B/L in both forms keeps
   the separated one. An observed document may now arrive before the B/L; its case stays
   `incomplete`.
3. An existing case that already holds any of the document's other references.
4. The unique existing upload case whose containers include all of the document's containers, or,
   for a declared document, the unique case whose containers are all on this document.
5. Otherwise a new case keyed `upload-ref:{KIND}:{VALUE}` from the first reference. With no
   reference at all, return 400 "Choose the case this document belongs to."

The check that rejects containers missing from the case's B/L stays when the case has a B/L.

**Graph additions.**
- `(:EvidenceReference {key: 'KIND:VALUE', kind, value})`, joined as
  `(case)-[:HAS_REFERENCE]->(ref)` and `(doc)-[:CITES]->(ref)`.
- `SealObservation` gains `party` and `label`.
- `WeightObservation` gains `scope` and `warnings`.

Use MERGE on `key`, then SET (see `docs/relate-notes.md`).

### 4.5 Seal status (`evidence._status`, party-aware)

Each container has declared claims D and observed claims O, compared on normalised value.

- **Conflicting declarations:** two *different declaring documents* give different seal sets for
  the same party bucket. `unknown` is its own bucket.
- **Conflicting observations:** the same test applied to observing documents.
- **Incomplete:** D or O is empty.
- **Mismatch:** a declared seal is not seen in O, or an observed seal from party `carrier`,
  `shipper` or `unknown` is not in D.
- **Match:** otherwise. An observed `customs` or `terminal` seal that is not in D is an
  *additional seal*. It is reported per seal as `additional`; it does not cause a mismatch.

When several apply, the status is the first in this order: conflicting declarations, conflicting
observations, incomplete, mismatch, match.

Several seals of one container in one document are normal. They are never a conflict.

**Acceptance.** The JNCH public case keeps its current statuses: `DFSU7485925` is mismatch and
`OOCU8650488` is conflicting observations.

### 4.6 Weight findings (`weight_evidence`)

These are added to the existing `planned_below_cargo` and `planned_equals_cargo`:

- **`cargo_weight_disagreement`:** the same container and the same basis
  (`gross_cargo_weight` or `verified_vgm`) in two documents differ by more than
  `max(50 kg, 0.5 %)`.
- **`vgm_tare_implausible`:** VGM or weighed gross mass minus gross cargo weight falls outside
  1,500–5,000 kg. The finding carries `basis` and the mass row as `gross_mass` (and, for
  compatibility, under its basis name).
- **`vgm_weighing_disagreement`** (added 2026-12-07): a shipper's `verified_vgm` and a
  `weighed_gross_mass` for the same container in two documents differ by more than
  `max(50 kg, 0.5 %)`. `claims` lists the VGM first.

Weights of a shipment case (`upload:` or `upload-ref:`) are compared within that case.

### 4.6a Follow-ups from the Tawakkal live run (2026-12-07, owner's request)

- **Weighed gross mass.** `WEIGHT_BASES` gains `weighed_gross_mass`: container plus cargo as
  weighed by customs, a terminal or a weighbridge (phiếu cân, the weighment column of a
  panchanama). `verified_vgm` is now only the shipper's declaration.
- **Packets with several documents.** Each seal observation gains `source_document`: the title
  and date of the document inside the upload that reports it, or null. On save, a file whose
  rows name two or more documents gets one `EvidenceDocument` per document, keyed
  `upload:{sha256}#{n}` in order of first page, named `{file} · {title}`, with `page` and `part`.
  A file with one title (or none) keeps the key `upload:{sha256}`. Seal status still treats one
  file as one source (`SealObservation.file_key`), so two dated examinations in one packet are
  not conflicting observations.
- **Reference hygiene** (`evidence_normalize.reference_problem`, `merge_references`). A
  reference needs a digit; a bare number of fewer than four digits ("Invoice 01") is dropped by
  the extractor and refused on review. A bare manifest number is dropped when the same file
  also cites it with a line ("2384497" and "2384497/01/0"), and on save it cites the
  line-numbered node its case already holds.

### 4.7 Page triage (`shipset/page_triage.py`, optional keyed path)

- A PDF over 8 pages is split with `pypdf` into 4-page chunks.
- Each chunk goes to `SHIPSET_TRIAGE_MODEL` (default `claude-haiku-5-5`) for one strict JSON verdict
  per page:
  `{page, document_type, container_count, seals_visible, container_weights_visible}`.
- Up to 4 chunks run in parallel.
- Pages with containers and either seals or weights are kept, at most 20. They become one subset
  PDF for the extractor.
- Every `page` in the answer is mapped back to the original page number.
- The extract response gains
  `triage: {pages_total, pages_sent, model, input_tokens, output_tokens}`.
- With 8 pages or fewer, no triage runs. Add `pypdf==6.21.4` to `requirements-ask.txt`.
- Tests use fake clients only.

## 5. Work packages

All packages follow the briefing template in [PLAN.md](PLAN.md). Python 3.9 compatible. Cypher in
named constants. ruff clean. Tests never call the API.

### 8A Normalisation and seal pipeline
Owns: `shipset/evidence_normalize.py` (new), `shipset/document_extract.py`, `shipset/evidence.py`,
the seal models and `evidence_review` in `shipset/api.py`, `tests/test_evidence_normalize.py`
(new), `tests/test_document_extract.py`, `tests/test_evidence.py`, and seal tests in
`tests/test_api.py`.

- [ ] Sections 4.1, 4.2, 4.4 (seal side) and 4.5 are implemented as written.
- [ ] The prompt names the section 2 types, the label synonyms in English and Vietnamese, and
  narrative versus table layouts. It asks for one row per seal with its party.
- [ ] Table-driven tests cover at least 30 normalisation inputs, including every example in this
  file.
- [ ] Fake-client tests reproduce the 2026-12-06 cases:
  - the panchanama rows saved under a B/L case give `match`, with the customs seal `additional`;
  - `YMHC111111` is rejected with the category-letter reason while the document still returns;
  - `ABC/123 - 000` normalises.
- [ ] Linking rules 1–5 have one test each; the JNCH acceptance statuses are unchanged.

### 8B Weight pipeline and page triage
Owns: `shipset/weight_extract.py`, `shipset/weight_evidence.py`, `shipset/page_triage.py` (new),
the weight models and `evidence_extract` in `shipset/api.py`, `requirements-ask.txt`, and
`tests/test_weight_extract.py`, `tests/test_weight_evidence.py`, `tests/test_page_triage.py`
(new), plus extract and weight tests in `tests/test_api.py`.

Starts after 8A, because it uses `evidence_normalize`.

- [ ] Sections 4.3, 4.4 (weight side), 4.6 and 4.7 are implemented as written.
- [ ] A fake-client test replays the LTA answer. A real ISO number gives
  `single_container_total` at 1,258 kg; `YMHC111111` is rejected with a reason.
- [ ] The resolution tests (`tests/test_resolution.py`) and the NTSB public case are unchanged.

### 8C Generalization corpus and live evaluation
Owns: `scripts/variant_docs/` (new: HTML templates and `render.py`), `data/variants/` (new:
ground truth JSON), `shipset/evidence_eval.py` (new), `tests/test_evidence_eval.py` (new).

- At least 10 synthetic, clearly fictitious documents with different layouts. Each has an
  HTML template and a ground-truth JSON:
  - two B/L layouts: a column table, and marks-column `CONT / SEAL` text;
  - a sea waybill with 3 containers and 2 seals each (carrier and shipper);
  - a packing list with European decimals;
  - a VGM certificate in LBS;
  - an EIR or gate-in slip;
  - a Vietnamese biên bản kiểm hóa with *số chì hải quan* and *số chì hãng tàu*;
  - a terminal email;
  - a single-container B/L with a shipment total;
  - an invoice with no container facts.
- `render.py` uses Playwright (`channel="msedge"`) to print each template to PDF, and to PNG with
  a scan look (grayscale, slight rotation, blur). Output goes to `output/variants/` (gitignored).
- `python -m shipset.evidence_eval --live [--only NAME]` (key required) works as follows:
  - It runs the product extractors on each rendered file.
  - It also runs on the public pages listed in `data/variants/public.json`, given by URL and page
    numbers; downloads are cached in `output/`.
  - It reports per document: type correct; container, seal and party recall and precision;
    weight rows within 1 kg; rejected rows with reasons; seconds and tokens.
  - It writes `output/variants/report.md` and `report.json`.
- Without `--live`, the module only checks the ground-truth files. Tests cover the scoring
  functions and the loader; there are no API calls.
- Works from the contracts in section 4. It can run alongside 8A.

### 8D Review UI, graph labels and docs
Owns: `web/evidence.js`, `web/evidence.css`, `web/index.html` (cache-bust only),
`web/real-workspace.js` and `web/graph-canvas.js` (labels and layers for the new fields only),
`docs/real-document-ingestion.md`.

Starts after 8A and 8B.

- [ ] Document type select lists all section 2 types.
- [ ] Each seal row has a party select and the seal label as printed.
- [ ] References are editable. A case picker shows `linked_by` after saving.
- [ ] A "Not imported" panel lists rejected rows with reasons.
- [ ] Check-digit and ambiguous-amount warnings appear inline and need a tick before save.
- [ ] A triage banner reads "Read 90 pages; containers on pages 49–50".
- [ ] A detected-basis mismatch shows a warning.
- [ ] A shipment case shows both its seal table and its weight table.
- [ ] Graph: `EvidenceReference` nodes, seal party in the observation label, and `additional`
  seals in a neutral colour.
- [ ] Playwright (`channel="msedge"`) is used at 1280×720 on a store copy with fake extraction
  output. There are no console errors, and the JNCH and NTSB demo flows still work.
- [ ] `real-document-ingestion.md` gains "Input contract" and "Normalisation" sections. Both
  point here.

### 8E Live verification (orchestrator)
- [ ] Run `evidence_eval --live` and the four public files from 2026-12-06.
- [ ] Record results and cost in `real-document-ingestion.md`, without hiding failures.
