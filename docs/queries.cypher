// Shipset: named example queries for the committed store.
//
// Run one from a shell (read-only, works while the app is running):
//   relate -d data/store --read-only -c "<query>"
// Or interactively:
//   relate -d data/store --read-only
//
// Status: skeleton. At least eight named queries are required (SPEC FR-13); they are added
// once fixtures are ingested (Phase 1). The two below work on any store built by
// `python -m shipset build`, including the schema-only one.

// Q1: how many nodes of each label exist
MATCH (n)
RETURN labels(n)[0] AS label, count(*) AS nodes
ORDER BY label;

// Q2: which constraints guarantee unique keys
SHOW CONSTRAINTS;
