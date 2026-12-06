# Real shipping evidence

## Seal discrepancies in Nhava Sheva

Jawaharlal Nehru Custom House published the supporting records for Bill of Entry `3383103`, a shipment from Sihanoukville, Cambodia, to Nhava Sheva, India. The [customs dossier](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf) includes scans of the carrier's bill of lading, the terminal's incident report and follow-up, a packing list, and carrier correspondence. The verified download has 111 pages and SHA-256 `5848e007715b961884bf6c0aade5f7f88ed337dcb1df4486738a5f4c1b762b72`. The table uses physical PDF page numbers, which are one less than the printed dossier page numbers for these exhibits.

| Evidence | PDF page | Printed page | What it supports |
| --- | ---: | ---: | --- |
| [Bill of lading `OOLU2761862930`](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=106) | 106 | 107 | Declared seal `OOLJVC6382` for container `DFSU7485925` and `OOLJVC6383` for `OOCU8650488`. The B/L is dated June 29, 2025. |
| [Terminal operations email](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=91) | 91 | 92 | A July 19 email records the July 16 gate-in observation of `OOLJVC6182` on `DFSU7485925`. |
| [Amendment correspondence](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=87) | 87 | 88 | A July 22 follow-up quotes the carrier's July 21 acknowledgment of the shipper's amendment request. The request was under review in this exchange. |
| [Terminal incident report](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=88) | 88 | 89 | The July 26 letter records actual seals `OOLJVC6182` for `DFSU7485925` and `OOLJVC6183` for `OOCU8650488`. |
| [Terminal follow-up](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=90) | 90 | 91 | This email agrees on `DFSU7485925`. It gives `OOLJVC6383` as the actual seal for `OOCU8650488`, conflicting with the incident report. |
| [Packing list](https://www.jawaharcustoms.gov.in/pdf/SCN-2025/ADC/SCN%20Neena%20enterprises%20RUDs.pdf#page=109) | 109 | 110 | The June 16 packing list records 804 bags, declared net weight of 52,260 kg, and declared gross weight of 53,064 kg. |

Use `DFSU7485925` to demonstrate corroboration and `OOCU8650488` to demonstrate conflicting observations. Preserve the incident report and follow-up as distinct sources. The amendment correspondence supports an amendment request and acknowledgment. Issuance of a replacement bill of lading is unverified.

Three local one-page PDFs can be used in this checkout. Each contains cropped portions of the official scan and labels the original physical and printed page numbers. The crops omit unrelated personal, contact, tax identifier, and signature details. The original dossier remains the source for the complete exhibits.

| Local upload sample | Original PDF page |
| --- | ---: |
| `output/pdf/jnch-3383103-bill-of-lading.pdf` | 106 |
| `output/pdf/jnch-3383103-terminal-incident-report.pdf` | 88 |
| `output/pdf/jnch-3383103-terminal-follow-up.pdf` | 90 |

## Weight discrepancy aboard *President Eisenhower*

The [NTSB investigation docket DCA24FM023](https://data.ntsb.gov/Docket/?NTSBNumber=DCA24FM023) includes a cargo loading plan, the draft bill of lading, and the carrier's response to investigators. The [source manifest](../data/maritime-sources.json) records the archived PDFs, their SHA-256 checksums, and the page and weight basis of the report's aggregate observations.

| Local original in `output/pdf/` | Evidence to inspect |
| --- | --- |
| `ntsb-dca24fm023-bill-of-lading.pdf` ([docket item 7](https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=Cargo-Bill+of+Lading-Rel.pdf&ID=17721823)) | Pages 1–5 list 39 containers and the values printed under `GROSS WEIGHT`. Pages 6–7 contain continuation text and terms. |
| `ntsb-dca24fm023-bay-42-loading-plan.pdf` ([docket item 6](https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=President+Eisenhower-Cargo+Loading+Plan+Bay+42-Rel.pdf&ID=17721688)) | Page 1 depicts row positions, shortened or partly obscured container IDs, and planned weights. The source screenshot shows the header `Bay 41(aft)` while the NTSB docket names the exhibit for Bay 42. |
| `ntsb-dca24fm023-carrier-correspondence.pdf` ([docket item 8](https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=APL+Email+Correspondence_Redacted-Rel.pdf&ID=17722091)) | Pages 3–5 explain the 20-foot and 40-foot bay numbering and describe the safety implications of entering the actual weights. |
| `ntsb-mir-25-06-final-report.pdf` ([official report](https://www.ntsb.gov/investigations/AccidentReports/Reports/MIR2506.pdf)) | Pages 8–10 explain the booking error and give the report-level counts and ranges. Figure 6 on page 9 shows shipper-provided actual VGM at named bay positions. |

The NTSB found that 39 incorrect entries produced planned VGM of 6.2–6.4 metric tonnes after tare was added, while actual VGM reported by shippers ranged from 24.5 to 28.6 metric tonnes. This finding applies to the booking cohort. Figure 6 gives actual VGM by position, while the B/L identifies specific containers under a separately labeled gross-weight column. [NTSB final report, pages 8–9](https://www.ntsb.gov/investigations/AccidentReports/Reports/MIR2506.pdf#page=8)

On page 1 of draft B/L `NAM6559478A`, container `TCNU7936445` has an entry of 26,590 kg. A 6.4 t cell under plan row 14 shows the visible text `CNU793644`. Keep this as a possible link for review because the scan obscures the first owner character. The plan row 08 candidate for B/L container `GESU6768428` also has an ambiguous serial digit and remains unresolved. Preserve the B/L value, planned VGM, and actual VGM as separately sourced observations.

For local extraction, `ntsb-dca24fm023-bill-of-lading-cargo-excerpts.pdf` retains the cargo tables from original pages 1–5 and omits the unrelated contact and tax fields. The one-page `ntsb-dca24fm023-bay-42-row-14-excerpt.pdf` isolates the header, upper cells around row 14, and handwritten unit. The `ntsb-dca24fm023-plan-*-crop.png` files show the three plan column groups, and `ntsb-mir-25-06-figure-6-crop.png` shows Figure 6 with its source caption. These crops retain their original exhibit and page references.

## Terminal weight context from *CMA CGM G. Washington*

The [UK MAIB investigation, section 1.7.2](https://assets.publishing.service.gov.uk/media/5e1dc891ed915d7c7c397896/2020-2-CMACGMGWashington.pdf#page=44), compares terminal weighing records for 2,469 containers against declared VGM. The measured total was 30,394 tonnes, or 736 tonnes below the declared total. These are aggregate results from physical PDF page 44, printed page 36. The 63-page original is archived locally as `output/pdf/maib-2-2020-cma-cgm-g-washington.pdf`.

## Dry-deck container audit from *MSC Napoli*

The [UK MAIB investigation, section 1.11](https://assets.publishing.service.gov.uk/media/547c703ced915d4c0d000087/NapoliReport.pdf#page=37), reports an audit of about 660 dry deck containers against their declared cargo-manifest weights. For 137 of the containers, the absolute difference exceeded three tonnes, and the combined measured weight of those 137 exceeded the manifest total by 312 tonnes. The report records these aggregates on physical PDF page 37, printed page 29. The 56-page original is archived locally as `output/pdf/maib-9-2008-msc-napoli.pdf`.

The [IMO summary of SOLAS VGM requirements](https://www.imo.org/en/mediacentre/hottopics/pages/container-default.aspx) describes the later verified-mass requirement for packed containers. The *MSC Napoli* audit compares measured weights with manifests before that requirement took effect.
