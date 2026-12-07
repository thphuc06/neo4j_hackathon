# Shipset

When one shipment detail changes, see which export documents are stale, why, and what each should say.

**Demo video (2 min):** https://www.youtube.com/watch?v=SiCcwnjExL4

![Shipset previews five stale documents after the SHP-001 seal changes](docs/screenshots/ripple.png)

## Use case

An export documentation clerk handles documents that repeat container, seal, vessel and weight details. A late source change can leave issued documents inconsistent. Shipset follows each value back to its source, identifies stale or conflicting statements, and shows the evidence before applying corrections. A carrier's [shipping instruction amendment FAQ](https://www.maersk.com/support/faqs/when-does-a-shipping-instruction-amendment-charge-apply) describes when changes to details such as weight or container number may incur charges; it explicitly exempts seal updates. The seal-amendment walkthrough uses synthetic data. **Real documents** demonstrates seal comparison with public records.

## How it uses Relate

Shipset uses a committed **directory store** with the JSON codec. A directory store supports CLI or MCP inspection, and its snapshot makes changes reviewable. Shipment, Document, Value, Line, Party, Product, Container, Finding and Change nodes are connected by relationships including `HAS_DOC`, `STATES`, `DERIVED_FROM` and `SUPERSEDES`. Variable-length Cypher paths trace evidence to source documents; transactions version changed values and corrections; a full-text index supports comparison with search. Relate also provides read-only CLI and MCP access.

## Setup and run

From a clone, with Python 3.9–3.13 and pip, run:

```sh
pip install -r requirements.txt
python -m shipset serve
```

Open http://127.0.0.1:8000 if the browser does not open automatically. The committed demo store is ready before any build; no API key is needed for the core application, evaluation or MCP. The Python package is pinned to `relate-db==1.5.0`. For the separate CLI and MCP, install the matching binary from the [Relate 1.5.0 release](https://github.com/relatedb/relate/releases/tag/v1.5.0), add it to PATH and check `relate --version`.

### Explore real shipping documents

The [main workspace](http://127.0.0.1:8000/) opens the real evidence graph. Select the Nhava Sheva
case to compare the seal on
the carrier's B/L with seals reported for the same container at the terminal. Click the document
links to read the original pages. The six public records were transcribed from the source, and the
case works offline. See the [source catalogue](docs/real-evidence-sources.md).

Open the [President Eisenhower case](http://127.0.0.1:8000/?case=public%3ADCA24FM023)
to trace gross cargo weights from draft B/L `NAM6559478A` and planned VGM from the Bay 42 stowage
plan. VGM includes the container as well as its cargo. A plan value below the cargo weight is
implausible for a confirmed pair. The interface labels candidates from clipped plan identifiers
for manual review. Two MAIB cases add source-published fleet and incident figures. Copies of the
public PDFs and demo excerpts live in `output/pdf/` with a [source and SHA-256 manifest](data/maritime-sources.json).

With the optional Anthropic setup below, choose **Upload documents** and select a JPEG, PNG or
PDF containing one document.
Start with the bill of lading, review each container, seal and page against the preview, and save it.
Upload the terminal report or email next and review the B/L number linking it to that case. The
graph keeps each observation and reports differing seals and conflicting evidence by container.
The **Extract** action sends the selected file to Anthropic. Confirmed values, filenames, page
references, quotes, and file hashes are stored locally in `data/store-evidence/`. Keep the original
files to reopen the source pages from reviewed uploads.

For a weight replay, select **Gross cargo weight** for the draft B/L and **Planned VGM** for a
loading-plan excerpt. Save both under the same weight case ID after reviewing the container IDs,
basis, units and physical PDF pages. **Ask the evidence graph** reads the real cases, lists its
lookups and cites the public source documents. Try asking it to explain the Bay 42 weight
candidate and distinguish the uncertain identifier join from the investigation's findings.

### Try the seed-based change walkthrough without an API key

Open the [change walkthrough](http://127.0.0.1:8000/?demo=1).

1. Click **Preview SHP-001 seal change**. The graph focuses on SHP-001 and highlights the five documents that would still show the old seal. The [preview](docs/screenshots/ripple.png) leaves the store unchanged.
2. Click **Apply change** and open **Re-issue**. The [re-issue list](docs/screenshots/stale-seal.png) shows which documents need a new version and the old and new seal numbers. The **Findings** tab also shows the [full-text comparison](docs/screenshots/text-search.png).
3. Click **Apply corrections**. The [corrected values](docs/screenshots/corrected-seal.png) turn green and SHP-001 returns to Ready. **Reset demo** restores the fixtures.

The [workspace graph](docs/screenshots/workspace.png) puts SHP-001 through SHP-006 on one canvas. Filter by shipment or relationship, or click a node to zoom into its connections. The **Ask** panel covers all shipments. Try **Which shipments are ready to present?** without a key to see a template answer and a [shipment-first Evidence table](docs/screenshots/ask-evidence.png). Click a highlighted source to jump to that node. Choose SHP-003 in **Findings** to inspect a [packing-list totals mismatch](docs/screenshots/totals-evidence.png).

```sh
python -m shipset evaluate
relate -d data/store --read-only -c "MATCH (s:Shipment) RETURN count(s) AS n"
```

See [queries](docs/queries.cypher) for more read-only examples and [MCP guide](docs/mcp.md) for configuration, example questions and tested answers. Stop the server before `python -m shipset build` rebuilds the store. While the server writes, use Relate's `--read-only=live` for a live CLI view; ordinary `--read-only` opens a snapshot.

After the SHP-001 change and corrections, inspect the logical snapshot diff without Git configuration:

```powershell
python -m shipset diff | Select-String '^[-+]SHP-001/.*/seal_no'
```

For example, the tested flow includes:

```text
-SHP-001/draft_bl/seal_no = "RS19252914"
+SHP-001/draft_bl/seal_no = "RS47882505"
```

## Evaluation

`python -m shipset evaluate` uses a temporary store and compares against independently generated fixture expectations. It reports 4 of 4 planted errors (100% recall), zero false positives, all 3 of 3 stale sets exact, and zero open findings after corrections for SHP-001, SHP-002 and SHP-004. These are results for the synthetic fixture set, not production accuracy estimates.

`python -m shipset evaluate --ask --mode both` runs 30 scripted questions against both agent and router mode. In the offline evaluation, each mode passed 12/12 routing checks, 24/24 execution checks, and 6/6 refusal checks with zero writes. Add `--json` for per-case results. A keyed comparison is available with `--live` and uses the credentials below.

## Text-search comparison

`python -m shipset evaluate` runs each fixture change and compares lineage with full-text
search before corrections. Search uses the longest token from the old source value and
counts the current matching documents for that shipment and field.

| Shipment | Changed field | Search term | Stale documents in graph | Stale documents found by search | Missed by search |
|---|---|---|---:|---:|---|
| SHP-001 | Seal number | `RS19252914` | 5 | 5 | — |
| SHP-002 | Vessel | `INDIGO` | 4 | 4 | — |
| SHP-002 | Voyage | `V685E` | 3 | 3 | — |
| SHP-004 | Gross weight | `15415` | 4 | 1 | Draft bill of lading, packing list, shipping instruction |
| SHP-004 | Net weight | `14300` | 4 | 2 | Packing list, shipping instruction |
| SHP-004 | Carton count | `1140` | 4 | 2 | Draft bill of lading, packing list |

Search returns the matching raw values. For these stale-value (C1) scenarios, each graph finding identifies the authoritative
source and replacement value through the document's lineage.

## Where the data lives

`data/store/` and `fixtures/` hold the synthetic change demo and its expected results.
`data/jnch-3383103.json` holds the sourced public case used by **Real documents**.
See [design and verification notes](docs/real-document-ingestion.md) for the real-document flow.

## LLM and API keys
Free-text **Ask** in the browser and CLI, and **Receive change → Email** in the browser, use
Anthropic's Claude Platform API. Both default to `claude-sonnet-5-5`. Set
`SHIPSET_ASK_MODEL` to override the Anthropic model. Install the optional extra on Python 3.10
or newer and use your own Anthropic API key. The Relate 1.5.0 CLI is needed for generated Cypher.

```powershell
pip install -r requirements-ask.txt
$env:ANTHROPIC_API_KEY = [Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY', 'User')
python -m shipset serve
```

On Windows, first set `ANTHROPIC_API_KEY` in **Edit environment variables for your account**.
The command above reads it into the current shell without putting the key in PowerShell history.
On other platforms, load the same environment variable before starting the server. Keep the key
out of the repo and the recording. Ask sends questions and returned synthetic graph evidence to
Anthropic. Email sends the pasted text for extraction, then shows proposed fields for review and
preview. Both features require network access and may incur usage charges.

After applying the SHP-001 seal change, try **Why is the draft B/L seal number wrong in
SHP-001?** Ask streams the agent's tool steps. Citation chips link to the corresponding
graph nodes, and generated queries run through a loopback-only, read-only Relate Bolt reader.
The [MCP guide](docs/mcp.md) shows how to use the same store with your own MCP host.

## What was built during the contest

Shipset was built for the Relate by Neo4j Hackathon; the first commit `c875074` is dated December 4, 2026, within the contest period. The generator, parser, lineage graph, checks, transactional change and correction flow, UI, evaluation, diff, MCP guide and optional ask command were built in this project.

Third-party components: [Relate / relate-db](https://github.com/relatedb/relate/blob/main/LICENSE) (Apache-2.0), [FastAPI](https://github.com/fastapi/fastapi/blob/master/LICENSE) (MIT), [Uvicorn](https://github.com/encode/uvicorn/blob/master/LICENSE.md) (BSD-3-Clause), [Neo4j Python driver](https://github.com/neo4j/neo4j-python-driver/blob/6.x/LICENSE.txt) (Apache-2.0), [Neo4j GraphRAG](https://github.com/neo4j/neo4j-graphrag-python/blob/main/LICENSE.txt) (Apache-2.0), and [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python/blob/main/LICENSE) (MIT). The last three are optional ask dependencies. Development uses [pytest](https://github.com/pytest-dev/pytest/blob/main/LICENSE) (MIT) [Ruff](https://github.com/astral-sh/ruff/blob/main/LICENSE) (MIT), [HTTPX](https://github.com/encode/httpx/blob/master/LICENSE.md) (BSD-3-Clause), and [Playwright](https://github.com/microsoft/playwright/blob/main/LICENSE) (Apache-2.0).

## AI assistance

Claude Code and OpenAI Codex were used substantially for research, implementation, documentation and review. The author directs and reviews the work.

## Verification and limits

The Phase 5A fresh-clone matrix passed on Windows with CPython 3.9.25, 3.10.20, 3.11.15, 3.12.13 and 3.13.13, and with Git Bash on Windows using 3.13. The public GitHub revision `21a8669` also passed a fresh-clone run. Linux and macOS have not been physically verified.

```powershell
.\scripts\fresh_clone_check.ps1
```

```sh
bash scripts/fresh_clone_check.sh
```

These scripts clone the public repository by default and need Git, Python, network access for dependencies, and Relate 1.5.0 on PATH. They create and clean up a temporary checkout. One writer process can own a store at a time; fixtures are structured text rather than scanned documents.

## License

[MIT](LICENSE).
