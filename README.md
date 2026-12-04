# Shipset

When one shipment detail changes, see which export documents are stale, why, and what each should say.

![A source change ripples through the document graph](docs/screenshots/ripple.png)

## Use case

An export documentation clerk handles documents that repeat container, seal, vessel and weight details. A late source change can leave issued documents inconsistent. Shipset follows each value back to its source, identifies stale or conflicting statements, and shows the evidence before applying corrections. A carrier's [shipping instruction amendment FAQ](https://www.maersk.com/support/faqs/when-does-a-shipping-instruction-amendment-charge-apply) describes when changes to details such as weight or container number may incur charges; it explicitly exempts seal updates. The demonstration uses synthetic data.

## How it uses Relate

Shipset uses a committed **directory store** with the JSON codec. A directory store supports CLI or MCP inspection, and its snapshot makes changes reviewable. Shipment, Document, Value, Line, Party, Product, Container, Finding and Change nodes are connected by relationships including `HAS_DOC`, `STATES`, `DERIVED_FROM` and `SUPERSEDES`. Variable-length Cypher paths trace evidence to source documents; transactions version changed values and corrections; a full-text index supports comparison with search. Relate also provides read-only CLI and MCP access.

## Setup and run

From a clone, with Python 3.9–3.13 and pip, run:

```sh
pip install -r requirements.txt
python -m shipset serve
```

Open http://127.0.0.1:8000 if the browser does not open automatically. The committed demo store is ready before any build; no API key is needed for the core application, evaluation or MCP. The Python package is pinned to `relate-db==1.5.0`. For the separate CLI and MCP, install the matching binary from the [Relate 1.5.0 release](https://github.com/relatedb/relate/releases/tag/v1.5.0), add it to PATH and check `relate --version`.

Choose SHP-001, click **Receive change**, accept the prefilled notice, and watch the ripple and C1 findings. Select a finding to inspect its evidence, use the comparison panel, then apply corrections. Reset restores the fixtures. The [stale state](docs/screenshots/stale-seal.png), [search comparison](docs/screenshots/text-search.png), [totals evidence](docs/screenshots/totals-evidence.png) and [corrected state](docs/screenshots/corrected-seal.png) are captured in screenshots.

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

`data/store/` is the committed Relate directory store; `fixtures/` contains seeded synthetic documents and expected results. No real company documents or personal records are used.

## LLM and API keys
The main demo, evaluation and MCP guide need no API key. The optional `ask` command uses
Anthropic's Claude Platform API and model `claude-haiku-5-5`. It requires Python 3.10 or
newer, Relate 1.5.0 on PATH, and an Anthropic API key with available credits:

```powershell
pip install -r requirements-ask.txt
$env:ANTHROPIC_API_KEY = [Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY', 'User')
python -m shipset ask "How many shipments are in the store?"
python -m shipset ask "What document types are in SHP-001?"
python -m shipset ask "Which open findings are associated with SHP-003?"
```

On Windows, first set `ANTHROPIC_API_KEY` to your own Claude Platform key in Windows' **Edit environment
variables for your account** dialog; the command above reads it into the current shell without
putting the key in PowerShell history. On other platforms, securely load the same environment variable from your secret manager before running `ask`; avoid entering a literal key in shell history. Do not commit or share the key. The command starts a
temporary loopback-only, read-only Relate Bolt server and prints the generated Cypher, rows,
and an answer based on those rows. Questions and returned synthetic data are sent to Anthropic.
No rows means no answer is generated. This optional feature requires a working network
connection and incurs API usage charges. The model response should be checked against the
printed rows. Live verification returned six shipments, all nine SHP-001 document types, and
the two open SHP-003 findings. The required owner-made video demonstration is pending.

## What was built during the contest

Shipset was built for the Relate by Neo4j Hackathon; the first commit `c875074` is dated December 4, 2026, within the contest period. The generator, parser, lineage graph, checks, transactional change and correction flow, UI, evaluation, diff, MCP guide and optional ask command were built in this project.

Third-party components: [Relate / relate-db](https://github.com/relatedb/relate/blob/main/LICENSE) (Apache-2.0), [FastAPI](https://github.com/fastapi/fastapi/blob/master/LICENSE) (MIT), [Uvicorn](https://github.com/encode/uvicorn/blob/master/LICENSE.md) (BSD-3-Clause), [Cytoscape.js](https://github.com/cytoscape/cytoscape.js/blob/master/LICENSE) (MIT), [Neo4j Python driver](https://github.com/neo4j/neo4j-python-driver/blob/6.x/LICENSE.txt) (Apache-2.0), [Neo4j GraphRAG](https://github.com/neo4j/neo4j-graphrag-python/blob/main/LICENSE.txt) (Apache-2.0), and [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python/blob/main/LICENSE) (MIT). The last three are optional ask dependencies. Development uses [pytest](https://github.com/pytest-dev/pytest/blob/main/LICENSE) (MIT) [Ruff](https://github.com/astral-sh/ruff/blob/main/LICENSE) (MIT), [HTTPX](https://github.com/encode/httpx/blob/master/LICENSE.md) (BSD-3-Clause), and [Playwright](https://github.com/microsoft/playwright/blob/main/LICENSE) (Apache-2.0).

## AI assistance

Claude Code and OpenAI Codex were used substantially for research, implementation, documentation and review; the author directs and reviews the work. The optional ask feature calls Claude Haiku 5.5 as described above.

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
