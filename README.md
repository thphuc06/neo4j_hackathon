# Shipset
When one booking detail changes, see which export documents are now wrong, why, and what each should say.

> TODO: status. This is the Phase 0 skeleton: the store, schema, API and an empty graph page
> work; parsing, checks, the generator and the change flow are not implemented yet.

## Use case
An exporter prepares five or more documents per container: commercial invoice, packing
list, shipping instruction, draft bill of lading, health certificate. They repeat the
same facts (container and seal number, weights, consignee, vessel). When a source fact
changes late, some documents are updated and some are missed.

The relationships that matter:
- which document states which value
- which value was copied from which source
- which value has been superseded

TODO: cite the cost of an amendment, delayed release or refused document set.

## How it uses Relate
- Mode: directory (JSON codec)
- Why this mode: a directory store can be read by the CLI or an MCP client while the app
  is writing, and the JSON codec makes every change reviewable with `git diff`.
- What the graph models: Shipment, Document, Value, Line, Party, Product, Container;
  STATES, DERIVED_FROM, SUPERSEDES, HAS_DOC, HAS_LINE, PACKED_IN.
- Relate features used: variable-length path queries, transactions, full-text index, MCP server.

TODO: confirm each feature listed above is actually used once the checks and change flow exist.

## Setup and run
Prerequisites: Python 3.9+, Relate 1.5.0 (`irm https://relatedb.ai/install.ps1 | iex`).

    pip install -r requirements.txt
    python -m shipset serve        # opens http://127.0.0.1:8000

Explore the store directly:

    relate -d data/store --read-only -c "MATCH (d:Document) RETURN d.type, count(*)"

Rebuild the store from fixtures: `python -m shipset build`

## Read-only MCP

From the checkout root, configure your coding agent to launch Relate over local stdio.

```sh
relate serve -d data/store --mcp stdio --read-only
```

Try asking your agent:

- What documents are in SHP-001, and which are sources?
- Where did the seal number on the SHP-001 draft bill of lading come from?
- Which open findings need attention on SHP-003, and what does each document say?

See the [MCP guide](docs/mcp.md) for the `.mcp.json` example, Cypher and verified results.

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

Search returns the matching raw values. Each graph finding identifies the authoritative
source and the replacement value through the document's lineage.

## Where the data lives
`data/store/` (Relate directory store, committed). Source fixtures are in `fixtures/`.
All data is synthetic.

TODO: `fixtures/` does not exist yet (Phase 1).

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

First set `ANTHROPIC_API_KEY` to your own Claude Platform key in Windows' **Edit environment
variables for your account** dialog; the command above reads it into the current shell without
putting the key in PowerShell history. Do not commit or share the key. The command starts a
temporary loopback-only, read-only Relate Bolt server and prints the generated Cypher, rows,
and an answer based on those rows. Questions and returned synthetic data are sent to Anthropic.
No rows means no answer is generated. This optional feature requires a working network
connection and incurs API usage charges. The model response should be checked against the
printed rows. Live verification returned six shipments, all nine SHP-001 document types, and
the two open SHP-003 findings. The required owner-made video demonstration is pending.

## What was built during the contest
Everything in this repo, started on TODO: <date>. Libraries: Relate (Apache-2.0),
Cytoscape.js (MIT), FastAPI (MIT), Uvicorn (BSD-3-Clause).

## AI assistance
Developed with Claude Code: research, code and documentation drafts, reviewed by the author.

## Known limits
- One writer process per store.
- Fixtures are structured text, not scanned documents.
