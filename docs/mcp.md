# Explore Shipset through MCP

The [browser demo](../README.md#try-the-demo-without-an-api-key) runs locally and shows how a seal
change propagates through the graph. Use this guide to give your own MCP host read access to the same
store. The host supplies its own model configuration. The Relate MCP connection uses stdio and
needs no Shipset API key.

From the root of a Shipset checkout, check the installed version with `relate --version`.
Configure your MCP host to launch the Relate 1.5.0 binary with this command.

```sh
relate serve -d data/store --mcp stdio --read-only
```

The committed directory store is ready to open. The MCP host starts Relate as a child process and
exchanges newline-delimited JSON-RPC over its stdin and stdout. The read-only server exposes
`get_schema` and `read_cypher`. It sees the store as of launch. Restart the MCP server after
applying changes or resetting the demo to open a fresh snapshot.

## MCP host configuration

For a host that reads project `.mcp.json` files, save this example at the checkout root and open
that checkout as the project. `data/store` is relative to the subprocess working directory. If
your host launches subprocesses from a different directory, set the `-d` argument to the absolute
path to the checkout's `data/store`.

```json
{
  "mcpServers": {
    "shipset": {
      "type": "stdio",
      "command": "relate",
      "args": ["serve", "-d", "data/store", "--mcp", "stdio", "--read-only"]
    }
  }
}
```

On Windows, the installer typically places the binary at
`%LOCALAPPDATA%\Programs\relate\relate.exe`. In PowerShell, find the full path with
`Join-Path $env:LOCALAPPDATA 'Programs/relate/relate.exe'`. If the host cannot find `relate` on
`PATH`, use the full path for `command`. Forward slashes in the JSON path avoid escaping Windows
backslashes.

## Example questions

Ask your agent to use the Shipset MCP server and show the Cypher and rows behind its answer.
The statements below use `read_cypher` with the supplied `parameters` object.

### What documents are in SHP-001, and which are sources?

```cypher
MATCH (:Shipment {key: $shipment})-[:HAS_DOC]->(d:Document)
RETURN d.title AS document, d.role AS role
ORDER BY role DESC, document
LIMIT 20
```

```json
{"shipment": "SHP-001"}
```

`HAS_DOC` returns nine documents. Four are sources and five are issued.

### Where did the seal number on the SHP-001 draft bill of lading come from?

```cypher
MATCH (:Shipment {key: $shipment})-[:HAS_DOC]->(d:Document {type: $document})
MATCH (d)-[:STATES]->(v:Value {field: $field, current: true})
MATCH p = (v)-[:DERIVED_FROM*1..5]->(src:Value)
MATCH (origin:Document {role: $source_role})-[:STATES]->(src)
RETURN [n IN nodes(p) | n.key] AS lineage,
       [n IN nodes(p) | n.raw] AS written_as,
       origin.type AS authority
LIMIT 20
```

```json
{"shipment": "SHP-001", "document": "draft_bl", "field": "seal_no", "source_role": "source"}
```

`DERIVED_FROM` leads from the draft bill of lading through the shipping instruction and packing
list to the container and seal notice. Every document in that chain states `RS19252914` in the
committed demo store.

### Which open findings need attention on SHP-003, and what does each document say?

```cypher
MATCH (:Shipment {key: $shipment})-[:HAS_DOC]->(d:Document)
MATCH (d)-[:STATES]->(v:Value {current: true})<-[:ABOUT]-(f:Finding {status: $status})
RETURN f.check AS check_id, d.type AS document, v.field AS field, v.raw AS stated,
       f.expected AS expected, f.message AS explanation
ORDER BY check_id, document, field
LIMIT 20
```

```json
{"shipment": "SHP-003", "status": "open"}
```

`ABOUT` connects each open finding to the value that needs review. `C2` reports that the
commercial invoice states `16450 kg` net and should say `16300 kg`. `C3` reports that the packing
list states `17,561.00 KGS` gross and its lines sum to `17,579.50 KGS`. The `C3` explanation
points to line 2 for review.

## Verification

A coding agent launched Relate 1.5.0 over stdio against a temporary copy of the committed store,
negotiated MCP `2025-03-26`, called `get_schema`, and ran all three statements with `read_cypher`.
Closing the client's stdin stopped Relate. The eight files in the store matched their original
SHA-256 hashes after the session.
