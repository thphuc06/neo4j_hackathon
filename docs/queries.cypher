// Shipset: named example queries for the committed store.
//
// Run one from a shell (read-only, works while the app is running):
//   relate -d data/store --read-only -c "<query>"
// Or interactively:
//   relate -d data/store --read-only
//
// Each query is a "// <id>: <name>" header, comment lines saying what it shows, then the
// Cypher up to the closing semicolon. Queries use single-quoted literals only (no $params, no
// double quotes), so they can be pasted inside -c "..." in PowerShell or a POSIX shell. The
// literal values (SHP-001, SHP-003, value keys) come from the committed fixtures.
// Add --json for machine-readable output.

// Q1: document set of a shipment
// The nine documents of SHP-001, source documents first.
MATCH (s:Shipment {key: 'SHP-001'})-[:HAS_DOC]->(d:Document)
RETURN d.type AS document, d.role AS role, d.version AS version, d.title AS title
ORDER BY role DESC, document;

// Q2: where a value came from
// The full DERIVED_FROM chain of the draft B/L gross weight, as written in each document,
// ending at the source document that is the authority for it. Each document writes the same
// weight in its own format. Swap the key for any other value, for example
// 'SHP-001/draft_bl/seal_no@1'.
MATCH p = (v:Value {key: 'SHP-001/draft_bl/gross_weight_kg@1'})-[:DERIVED_FROM*1..5]->(src:Value)
MATCH (origin:Document {role: 'source'})-[:STATES]->(src)
RETURN length(p) AS hops, [n IN nodes(p) | n.key] AS chain,
       [n IN nodes(p) | n.raw] AS written_as, src.norm AS norm, origin.type AS authority;

// Q3: who else states this container number
// Every current value, in any document, whose normalised container number equals the one the
// SHP-001 draft B/L states; the raw column shows each document's own spelling.
MATCH (mine:Value {key: 'SHP-001/draft_bl/container_no@1'})
MATCH (d:Document)-[:STATES]->(other:Value {field: 'container_no', current: true})
WHERE other.norm = mine.norm AND other.key <> mine.key
RETURN d.key AS document, other.raw AS written_as, other.norm AS norm
ORDER BY document;

// Q4: lineage depth per field
// For each field, how many DERIVED_FROM hops separate an issued value of SHP-001 from its
// source value, and which documents carry it at that depth.
MATCH (d:Document)-[:STATES]->(v:Value {current: true})
WHERE d.key STARTS WITH 'SHP-001/'
MATCH p = (v)-[:DERIVED_FROM*1..5]->(src:Value)
MATCH (:Document {role: 'source'})-[:STATES]->(src)
RETURN v.field AS field, length(p) AS depth, collect(d.type) AS documents
ORDER BY field, depth;

// Q5: values per document
// How many current values each document of SHP-001 states, and how many are copied from
// another document.
MATCH (:Shipment {key: 'SHP-001'})-[:HAS_DOC]->(d:Document)-[:STATES]->(v:Value {current: true})
OPTIONAL MATCH (v)-[l:DERIVED_FROM]->()
RETURN d.type AS document, d.role AS role, count(v) AS values, count(l) AS copied
ORDER BY role DESC, document;

// Q6: line totals per document
// Sum of the current line items of each SHP-003 document beside the totals it states. SHP-003
// has a planted totals error: one packing-list line gross weight does not add up to the stated
// total.
MATCH (:Shipment {key: 'SHP-003'})-[:HAS_DOC]->(d:Document)-[:HAS_LINE]->(l:Line {current: true})
WITH d, count(l) AS lines, sum(l.cartons) AS line_cartons,
     round(sum(toFloat(l.net_kg)) * 100) / 100 AS line_net_kg,
     round(sum(toFloat(l.gross_kg)) * 100) / 100 AS line_gross_kg
MATCH (d)-[:STATES]->(c:Value {field: 'total_cartons', current: true})
MATCH (d)-[:STATES]->(n:Value {field: 'net_weight_kg', current: true})
MATCH (d)-[:STATES]->(g:Value {field: 'gross_weight_kg', current: true})
RETURN d.type AS document, lines, line_cartons, toInteger(c.norm) AS stated_cartons,
       line_net_kg, toFloat(n.norm) AS stated_net_kg,
       line_gross_kg, toFloat(g.norm) AS stated_gross_kg
ORDER BY document;

// Q7: shared parties across shipments
// Parties named in the documents of more than one shipment, matched on the normalised name.
MATCH (s:Shipment)-[:HAS_DOC]->(:Document)-[:NAMES]->(p:Party)
WITH p, count(DISTINCT s) AS shipments, collect(DISTINCT s.key) AS refs
WHERE shipments > 1
RETURN p.name AS party, shipments, refs
ORDER BY shipments DESC, party;

// Q8: current versus superseded value counts
// Per shipment: current values and superseded ones (history kept by changes). Right after
// `shipset build` every value is current.
MATCH (s:Shipment)-[:HAS_DOC]->(:Document)-[:STATES]->(v:Value)
RETURN s.key AS shipment,
       sum(CASE WHEN v.current THEN 1 ELSE 0 END) AS current,
       sum(CASE WHEN v.current THEN 0 ELSE 1 END) AS superseded
ORDER BY shipment;

// Q9: products and the shipments that carry them
// Products are shared nodes: one per normalised description, linked from every line revision.
// Only current lines count here.
MATCH (s:Shipment)-[:HAS_DOC]->(:Document)-[:HAS_LINE]->(:Line {current: true})-[:OF]->(p:Product)
RETURN p.name AS product, count(DISTINCT s) AS shipments, collect(DISTINCT s.key) AS refs
ORDER BY shipments DESC, product;

// Q10: how many nodes of each label exist
MATCH (n)
RETURN labels(n)[0] AS label, count(*) AS nodes
ORDER BY label;

// Q11: which constraints guarantee unique keys
SHOW CONSTRAINTS;

// ---------------------------------------------------------------------------------------------
// Integrity queries. Each lists exceptions to a rule of SPEC 7.3 / FR-3; it must return zero
// rows on a correct store.
// ---------------------------------------------------------------------------------------------

// I1: issued values without a lineage path to a source value
// FR-3: every current value of an issued document reaches a value of a source document within
// three DERIVED_FROM hops.
MATCH (d:Document {role: 'issued'})-[:STATES]->(v:Value {current: true})
WHERE NOT EXISTS {
  MATCH (v)-[:DERIVED_FROM*1..3]->(:Value)<-[:STATES]-(:Document {role: 'source'})
}
RETURN d.key AS document, v.field AS field, v.key AS value
ORDER BY value;

// I2: document fields without exactly one current value
// SPEC 7.3: current = true on exactly one Value per document and field.
MATCH (d:Document)-[:STATES]->(v:Value)
WITH d, v.field AS field, sum(CASE WHEN v.current THEN 1 ELSE 0 END) AS current
WHERE current <> 1
RETURN d.key AS document, field, current
ORDER BY document, field;

// I3: nodes with 200 or more outgoing relationships
// SPEC 3 / 7.3: no hub nodes (two-hop matches slow down past 256).
MATCH (n)-[r]->()
WITH n, count(r) AS outgoing
WHERE outgoing >= 200
RETURN labels(n)[0] AS label, n.key AS key, outgoing
ORDER BY outgoing DESC;

// I4: document lines without exactly one current line
// SPEC 7.3: current = true on exactly one Line per document and line no.
MATCH (d:Document)-[:HAS_LINE]->(l:Line)
WITH d, l.no AS no, sum(CASE WHEN l.current THEN 1 ELSE 0 END) AS current
WHERE current <> 1
RETURN d.key AS document, no, current
ORDER BY document, no;
