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

// =============================================================================================
// ===== Templates (Phase 7, shipset/ask_tools.py) =====
// =============================================================================================
// The eight template tools of the Ask catalogue that run one Cypher statement (SPEC 7.10.1),
// with the example values filled in for the committed store. shipset/ask_tools.py runs the same
// statements with $parameters; a test checks that this file and the module agree. Run any of
// them with relate -d data/store --read-only -c "<query>", for example over MCP
// (relate serve -d data/store --mcp stdio --read-only), to ask the same questions with no
// Shipset code. Findings are the persisted Finding nodes, so build the store first.

// T1: shipment_overview: what is in a shipment
// Tool shipment_overview(ref). The documents of SHP-001 with version, number of current
// values and open findings (persisted Finding nodes).
MATCH (:Shipment {key: 'SHP-001'})-[:HAS_DOC]->(d:Document)
OPTIONAL MATCH (d)-[:STATES]->(v:Value {current: true})
WITH d, count(v) AS values
OPTIONAL MATCH (f:Finding {status: 'open'})-[:ABOUT]->(:Value)<-[:STATES]-(d)
RETURN d.key AS document_key, d.type AS document, d.title AS title, d.role AS role,
       d.version AS version, values, count(f) AS open_findings
ORDER BY document_key;

// T2: open_findings: what is wrong
// Tool open_findings(ref, check). Open findings of SHP-003 with the value they are about
// and the values they were compared against. check is C1, C2, C3, C4 or 'any'.
MATCH (f:Finding {status: 'open'})-[:ABOUT]->(v:Value)<-[:STATES]-(d:Document)
WHERE f.key STARTS WITH 'SHP-003' + '/' AND ('any' = 'any' OR f.check = 'any')
OPTIONAL MATCH (f)-[:EVIDENCE]->(e:Value)
WITH f, v, d, collect(e.key) AS evidence
RETURN f.key AS finding_key, f.check AS check, f.severity AS severity, d.type AS document,
       v.field AS field, v.raw AS says, f.expected AS expected, f.message AS message,
       v.key AS about, evidence
ORDER BY check, finding_key;

// T3: explain_finding: why is this wrong
// Tool explain_finding(finding_key). One finding with its evidence, the DERIVED_FROM chain
// from the wrong value to its source, and the Change that replaced the source value (empty
// unless a source value was superseded; the SHP-003 findings have no such change).
MATCH (f:Finding {key: 'SHP-003/C2/commercial_invoice/net_weight_kg@1'})-[:ABOUT]->(v:Value)<-[:STATES]-(d:Document)
OPTIONAL MATCH (f)-[:EVIDENCE]->(e:Value)<-[:STATES]-(ed:Document)
WITH f, v, d, collect({key: e.key, document: ed.type, field: e.field, raw: e.raw}) AS evidence
OPTIONAL MATCH p = (v)-[:DERIVED_FROM*1..5]->(s:Value)
WHERE NOT (s)-[:DERIVED_FROM]->()
OPTIONAL MATCH (sd:Document)-[:STATES]->(s)
OPTIONAL MATCH (c:Change)-[:INTRODUCED]->(x:Value)-[:SUPERSEDES]->(s)
RETURN f.key AS finding_key, f.check AS check, f.severity AS severity, f.status AS status,
       f.message AS message, f.expected AS expected, d.type AS document, v.field AS field,
       v.key AS about, v.raw AS says, evidence,
       [n IN nodes(p) | n.key] AS chain, s.key AS source, sd.type AS source_document,
       s.raw AS source_raw, x.key AS superseded_by, x.raw AS superseded_by_raw,
       c.key AS change, c.at AS at, c.actor AS actor, c.summary AS summary;

// T4: trace_value: where does this value come from
// Tool trace_value(ref, document_type, field). The upstream chain of the current draft B/L
// seal number, one row per document, ending at the source document. latest_raw is what that
// value says now (it differs from raw once a source value has been superseded).
MATCH (:Shipment {key: 'SHP-001'})-[:HAS_DOC]->(:Document {type: 'draft_bl'})
      -[:STATES]->(v:Value {field: 'seal_no', current: true})
MATCH p = (v)-[:DERIVED_FROM*0..5]->(s:Value)
WHERE NOT (s)-[:DERIVED_FROM]->()
UNWIND range(0, length(p)) AS step
WITH step, nodes(p)[step] AS n
MATCH (d:Document)-[:STATES]->(n)
OPTIONAL MATCH (n)<-[:SUPERSEDES*0..5]-(latest:Value {current: true})
RETURN step, n.key AS key, d.type AS document, n.field AS field, n.raw AS raw, n.rev AS rev,
       n.current AS current, latest.key AS latest_key, latest.raw AS latest_raw
ORDER BY step;

// T5: copies_of: which documents copy this value
// Tool copies_of(ref, document_type, field). Every current downstream copy of the seal number
// in the container and seal notice, with its path. Starts from every revision of the source
// value, so stale copies of a superseded value are listed too: up_to_date is false for them.
MATCH (:Shipment {key: 'SHP-001'})-[:HAS_DOC]->(:Document {type: 'container_seal_notice'})
      -[:STATES]->(src:Value {field: 'seal_no'})
MATCH (head:Value {current: true})-[:SUPERSEDES*0..5]->(src)
MATCH p = (c:Value {current: true})-[:DERIVED_FROM*1..3]->(src)
MATCH (d:Document)-[:STATES]->(c)
RETURN d.type AS document, c.key AS key, c.raw AS raw, c.norm = head.norm AS up_to_date,
       src.key AS source, head.key AS latest, head.raw AS latest_raw, length(p) AS hops,
       [n IN nodes(p) | n.key] AS path
ORDER BY document, key;

// T6: compare_field: do the documents agree on this field
// Tool compare_field(ref, field). The net weight as every document of SHP-003 states it,
// raw and normalised. SHP-003 has a planted conflict: the commercial invoice differs.
MATCH (:Shipment {key: 'SHP-003'})-[:HAS_DOC]->(d:Document)
      -[:STATES]->(v:Value {current: true, field: 'net_weight_kg'})
RETURN d.type AS document, d.role AS role, v.key AS key, v.raw AS raw, v.norm AS norm
ORDER BY document;

// T7: value_history: how did this value change
// Tool value_history(ref, document_type, field). Every revision of the seal number in the
// container and seal notice, with the Change that introduced it. Right after build there is
// one revision and no Change; after the SHP-001 scenario change there are two.
MATCH (:Shipment {key: 'SHP-001'})-[:HAS_DOC]->(:Document {type: 'container_seal_notice'})
      -[:STATES]->(v:Value {field: 'seal_no'})
OPTIONAL MATCH (c:Change)-[:INTRODUCED]->(v)
RETURN v.key AS key, v.rev AS rev, v.raw AS raw, v.current AS current, c.key AS change,
       c.at AS at, c.actor AS actor, c.summary AS summary
ORDER BY rev;

// T8: compare_shipments: how do two shipments differ
// Tool compare_shipments(ref_a, ref_b, document_type). The fields of the booking confirmation
// whose normalised values differ between SHP-001 and SHP-002.
MATCH (:Shipment {key: 'SHP-001'})-[:HAS_DOC]->(:Document {type: 'booking_confirmation'})
      -[:STATES]->(va:Value {current: true})
MATCH (:Shipment {key: 'SHP-002'})-[:HAS_DOC]->(:Document {type: 'booking_confirmation'})
      -[:STATES]->(vb:Value {current: true, field: va.field})
WHERE va.norm <> vb.norm
RETURN va.field AS field, va.raw AS a, vb.raw AS b, va.key AS a_key, vb.key AS b_key
ORDER BY field;

// The three remaining tools take their rows from shipset.insights (readiness, reissue_list)
// and from the real change flow run in a transaction that is always rolled back (what_if), so
// they have no Cypher of their own. T9 and T10 list the same open findings from the persisted
// Finding nodes, for an agent that wants the numbers without Shipset.

// T9: readiness (equivalent over Finding nodes)
// Tool readiness(ref). blocked when a shipment has an open error finding, review when only
// warnings are open, ready otherwise. Same status as insights.readiness.
MATCH (s:Shipment)
OPTIONAL MATCH (f:Finding {status: 'open'}) WHERE f.key STARTS WITH s.ref + '/'
WITH s, sum(CASE WHEN f.severity = 'error' THEN 1 ELSE 0 END) AS open_errors,
     sum(CASE WHEN f.severity = 'warning' THEN 1 ELSE 0 END) AS open_warnings
RETURN s.ref AS shipment,
       CASE WHEN open_errors > 0 THEN 'blocked' WHEN open_warnings > 0 THEN 'review'
            ELSE 'ready' END AS status,
       open_errors, open_warnings
ORDER BY shipment;

// T10: reissue_list (equivalent over Finding nodes)
// Tool reissue_list(ref). The values of SHP-003 that must be corrected or checked, per
// document, with the value they state and what they were compared against. The corrected text
// in each document's own format is rendered by insights.reissue_list.
MATCH (f:Finding {status: 'open'})-[:ABOUT]->(v:Value)<-[:STATES]-(d:Document)
WHERE f.key STARTS WITH 'SHP-003/'
OPTIONAL MATCH (f)-[:EVIDENCE]->(e:Value)
RETURN d.type AS document, v.field AS field, v.raw AS says, f.expected AS should_say,
       f.check AS check, collect(e.raw) AS compared_with
ORDER BY document, field;
