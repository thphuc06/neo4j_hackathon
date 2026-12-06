"""Scratch-store test of the proposed decision/assertion model on Relate (never touches data/).

Scenarios: propose -> confirm (human, LLM) -> revision conflict resolved -> withdrawn link ->
merge -> split, plus a rolled-back transaction. Every Cypher construct that is new to this repo is
listed in results/relate_probe.json with its outcome.

Run: .venv\\Scripts\\python research\\experiments\\decision_graph_demo.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from _common import RESULTS, bl_rows
from shipset.store import GraphStore

PROBES: list[dict] = []


def probe(store: GraphStore, name: str, cypher: str, params: dict | None = None):
    """Run a read and record whether Relate accepted it."""
    try:
        rows = store.read(cypher, params)
        PROBES.append({"construct": name, "ok": True, "rows": len(rows)})
        return rows
    except Exception as exc:  # noqa: BLE001 - we record whatever Relate says
        PROBES.append({"construct": name, "ok": False, "error": str(exc)[:200]})
        return None


SEQ = {"n": 0}


def next_seq() -> int:
    """Monotonic decision sequence (a clock-free ordering)."""
    SEQ["n"] += 1
    return SEQ["n"]


def add_decision(tx, key, kind, status, method, frm, to, reason, evidence=(), supersedes=None,
                 score=None):
    """Create a Decision node with its links; never modifies or deletes an earlier decision."""
    tx.execute(
        "MERGE (d:Decision {key: $key}) SET d.type = $kind, d.status = $status, d.method = $method,"
        " d.reason = $reason, d.seq = $seq, d.score = $score",
        {"key": key, "kind": kind, "status": status, "method": method, "reason": reason,
         "seq": next_seq(), "score": score})
    tx.execute("MATCH (d:Decision {key: $d}), (a {key: $a}) MERGE (d)-[:FROM]->(a)",
               {"d": key, "a": frm})
    tx.execute("MATCH (d:Decision {key: $d}), (b {key: $b}) MERGE (d)-[:TO]->(b)",
               {"d": key, "b": to})
    for role, ev_key in evidence:
        tx.execute("MATCH (d:Decision {key: $d}), (e {key: $e}) MERGE (d)-[r:SUPPORTED_BY]->(e) "
                   "SET r.role = $role", {"d": key, "e": ev_key, "role": role})
    if supersedes:
        tx.execute("MATCH (d:Decision {key: $d}), (o:Decision {key: $o}) MERGE (d)-[:SUPERSEDES]->(o)",
                   {"d": key, "o": supersedes})


CURRENT = ("MATCH (d:Decision)-[:FROM]->(p) WHERE d.type = 'SAME_CONTAINER' AND "
           "NOT (d)<-[:SUPERSEDES]-() RETURN p.key AS cell, d.status AS status, d.key AS decision")


def current_status(store: GraphStore) -> dict:
    """Latest decision per plan cell (decisions nobody supersedes)."""
    return {r["cell"]: (r["status"], r["decision"]) for r in store.read(CURRENT)}


def main() -> None:
    det = json.loads((RESULTS / "deterministic.json").read_text())
    decisions = det["decisions"]["b_F"]
    cells = {c["pos"]: c for c in det["cells_F"]}
    llm = json.loads((RESULTS / "llm_c_claude-sonnet-5-5.json").read_text())
    report: dict = {}
    with tempfile.TemporaryDirectory() as tmp:
        store = GraphStore(str(Path(tmp) / "scratch-store"))
        try:
            # ---- 1 ingest observations and the proposals of the deterministic stage ---------
            def ingest(tx):
                tx.execute("MERGE (:Source {key: 'bl', title: 'Draft B/L NAM6559478A'})")
                tx.execute("MERGE (:Source {key: 'plan', title: 'Bay 42 loading plan'})")
                tx.execute("MERGE (:Source {key: 'mir', title: 'NTSB MIR-25-06'})")
                for r in bl_rows():
                    k = f"bl:{r['container_id']}"
                    tx.execute("MERGE (o:Obs {key: $k}) SET o.kind = 'bl_row', o.kg = $kg, "
                               "o.page = $page, o.container_no = $c",
                               {"k": k, "kg": float(r["raw_amount"]), "page": r["page"],
                                "c": r["container_id"]})
                    tx.execute("MATCH (s:Source {key: 'bl'}), (o:Obs {key: $k}) MERGE (s)-[:STATES]->(o)",
                               {"k": k})
                    tx.execute("MERGE (c:Container {key: $c}) SET c.number = $c", {"c": r["container_id"]})
                    tx.execute("MATCH (o:Obs {key: $k}), (c:Container {key: $c}) "
                               "MERGE (o)-[:FOR_CONTAINER]->(c)", {"k": k, "c": r["container_id"]})
                for pos, c in cells.items():
                    if not c["dashed"]:
                        continue
                    tx.execute("MERGE (o:Obs {key: $k}) SET o.kind = 'plan_cell', o.stub = $s, "
                               "o.row = $row, o.tier = $tier, o.plan_t = $w",
                               {"k": f"plan:{pos}", "s": c["stub"], "row": c["row"],
                                "tier": c["tier"], "w": c["plan_t"]})
                    tx.execute("MATCH (s:Source {key: 'plan'}), (o:Obs {key: $k}) "
                               "MERGE (s)-[:STATES]->(o)", {"k": f"plan:{pos}"})
                    if c["fig6"] is not None:
                        tx.execute("MERGE (o:Obs {key: $k}) SET o.kind = 'fig6_cell', o.t = $t, "
                                   "o.row = $row, o.tier = $tier",
                                   {"k": f"fig6:{pos}", "t": c["fig6"], "row": c["row"],
                                    "tier": c["tier"]})
                        tx.execute("MATCH (s:Source {key: 'mir'}), (o:Obs {key: $k}) "
                                   "MERGE (s)-[:STATES]->(o)", {"k": f"fig6:{pos}"})
                for pos, d in decisions.items():
                    if d["decision"] == "none" or not cells[pos]["dashed"]:
                        continue
                    status = "confirmed" if d["decision"] == "link" else "proposed"
                    add_decision(tx, f"dec:{pos}:1", "SAME_CONTAINER", status, "rule:b",
                                 f"plan:{pos}", f"bl:{d['container']}",
                                 "flags: " + ",".join(d.get("flags", [])) or "none",
                                 evidence=[("stub", f"plan:{pos}"), ("weight_at_position",
                                           f"fig6:{pos}")] if cells[pos]["fig6"] is not None else [("stub", f"plan:{pos}")],
                                 score=d.get("best_score"))

            store.transaction(ingest)
            report["after_ingest"] = {"decisions": store.read(
                "MATCH (d:Decision) RETURN d.status AS status, count(d) AS n ORDER BY status")}

            # ---- 2 human confirms one proposal; LLM-verified links are added ----------------
            def confirm(tx):
                add_decision(tx, "dec:8/1:2", "SAME_CONTAINER", "confirmed", "human:reviewer",
                             "plan:8/1", "bl:GESU6768428", "Reviewer read the digit as 6.",
                             evidence=[("stub", "plan:8/1"), ("weight_at_position", "fig6:8/1")],
                             supersedes="dec:8/1:1")
                for r in llm["results"]:
                    if r["verified"]:
                        pos = r["pos"]
                        cand = r["candidates"][int(r["answer"]["candidate_id"][1:]) - 1]
                        add_decision(tx, f"dec:{pos}:2", "SAME_CONTAINER", "confirmed",
                                     "llm:sonnet-5-5+verify", f"plan:{pos}", f"bl:{cand}",
                                     r["answer"]["reason"][:200],
                                     evidence=[("stub", f"plan:{pos}"),
                                               ("weight_at_position", f"fig6:{pos}")],
                                     supersedes=f"dec:{pos}:1")

            store.transaction(confirm)
            cur = current_status(store)
            report["after_confirm_status_counts"] = {
                s: sum(1 for v in cur.values() if v[0] == s) for s in ("confirmed", "proposed")}

            # ---- 3 a later document revises the B/L weight (synthetic) -----------------------
            before = cur["plan:14/1"]

            def revise(tx):
                tx.execute("MERGE (o:Obs {key: 'bl2:TCNU7936445'}) SET o.kind = 'bl_row', "
                           "o.kg = 28100.0, o.container_no = 'TCNU7936445', o.synthetic = true")
                tx.execute("MATCH (n:Obs {key: 'bl2:TCNU7936445'}), (o:Obs {key: 'bl:TCNU7936445'}) "
                           "MERGE (n)-[:REVISES]->(o)")
                add_decision(tx, "dec:14/1:2", "SAME_CONTAINER", "confirmed", "rule:b-rerun",
                             "plan:14/1", "bl:TCNU7936445",
                             "Revision of the B/L row now agrees with Figure 6 (28.1 t).",
                             evidence=[("stub", "plan:14/1"), ("weight_at_position", "fig6:14/1"),
                                       ("revised_weight", "bl2:TCNU7936445")],
                             supersedes="dec:14/1:1")

            store.transaction(revise)
            after_revise = current_status(store)["plan:14/1"]
            report["revision_case"] = {"before": before, "after": after_revise}

            # ---- 4 a still later document withdraws the link (synthetic) ---------------------
            def withdraw(tx):
                add_decision(tx, "dec:14/1:3", "SAME_CONTAINER", "rejected", "human:reviewer",
                             "plan:14/1", "bl:TCNU7936445",
                             "Gate-out report (synthetic) puts TCNU7936445 in bay 30.",
                             evidence=[("stub", "plan:14/1")], supersedes="dec:14/1:2")

            store.transaction(withdraw)
            report["withdraw_case"] = {"current": current_status(store)["plan:14/1"]}
            report["history_14_1"] = probe(
                store, "variable-length SUPERSEDES chain",
                "MATCH (d:Decision {key: 'dec:14/1:3'})-[:SUPERSEDES*1..5]->(o:Decision) "
                "RETURN o.key AS key, o.status AS status, o.method AS method ORDER BY o.seq")

            # ---- 5 merge and split of two container identities (synthetic ids) ---------------
            def merge(tx):
                # MERGE on the key only, then SET: a MERGE on key plus other properties would
                # create a second node with the same key when the node already exists.
                tx.execute("MERGE (c:Container {key: 'MAGU5727707'}) SET c.number = 'MAGU5727707', "
                           "c.valid_check = false")
                tx.execute("MERGE (c:Container {key: 'MAGU5727701'}) SET c.valid_check = true")
                add_decision(tx, "merge:1:1", "SAME_AS", "confirmed", "rule:check-digit",
                             "MAGU5727707", "MAGU5727701",
                             "Same first 10 characters; only MAGU5727701 has a valid check digit.")

            store.transaction(merge)
            canon = ("MATCH (c:Container {key: $k}) OPTIONAL MATCH (m:Decision {type: 'SAME_AS', "
                     "status: 'confirmed'})-[:FROM]->(c) WHERE NOT (m)<-[:SUPERSEDES]-() "
                     "OPTIONAL MATCH (m)-[:TO]->(t:Container) RETURN coalesce(t.key, c.key) AS canonical")
            merged = probe(store, "OPTIONAL MATCH + WHERE NOT pattern + coalesce", canon,
                           {"k": "MAGU5727707"})
            report["merge"] = merged

            def split(tx):
                add_decision(tx, "merge:1:2", "SAME_AS", "rejected", "human:reviewer",
                             "MAGU5727707", "MAGU5727701",
                             "A later terminal record carries MAGU5727707 as its own box (synthetic).",
                             supersedes="merge:1:1")

            store.transaction(split)
            report["after_split"] = probe(store, "same query after split", canon,
                                          {"k": "MAGU5727707"})
            report["nothing_deleted"] = store.read(
                "MATCH (d:Decision) RETURN count(d) AS decisions")[0]["decisions"]

            # ---- 6 a failing transaction leaves no trace -------------------------------------
            n_before = store.read("MATCH (d:Decision) RETURN count(d) AS n")[0]["n"]

            def broken(tx):
                add_decision(tx, "dec:bad:1", "SAME_CONTAINER", "confirmed", "test", "plan:14/1",
                             "bl:TCNU7936445", "x")
                raise RuntimeError("boom")

            try:
                store.transaction(broken)
            except RuntimeError:
                pass
            n_after = store.read("MATCH (d:Decision) RETURN count(d) AS n")[0]["n"]
            report["rollback"] = {"before": n_before, "after": n_after}

            # ---- 7 a few more constructs ------------------------------------------------------
            probe(store, "count(DISTINCT) + collect + ORDER BY",
                  "MATCH (d:Decision) RETURN d.method AS m, count(DISTINCT d) AS n, "
                  "collect(d.status) AS statuses ORDER BY m")
            probe(store, "pattern predicate NOT (d)<-[:SUPERSEDES]-()", CURRENT)
            probe(store, "EXPLAIN pre-flight", "EXPLAIN " + CURRENT)
            probe(store, "REVISES chain read", "MATCH (n:Obs)-[:REVISES]->(o:Obs) "
                  "RETURN n.key AS newer, o.key AS older, n.kg - o.kg AS delta_kg")
            probe(store, "two-hop evidence path", "MATCH (d:Decision {key: 'dec:12/1:1'})"
                  "-[r:SUPPORTED_BY]->(e:Obs)<-[:STATES]-(s:Source) RETURN r.role AS role, "
                  "e.key AS evidence, s.title AS source ORDER BY role")
            report["evidence_trace_12_1"] = PROBES[-1]
        finally:
            store.close()
    report["probes"] = PROBES
    (RESULTS / "relate_probe.json").write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps({k: v for k, v in report.items() if k != "probes"}, indent=1, default=str)[:3500])
    print([(p["construct"], p["ok"]) for p in PROBES])


if __name__ == "__main__":
    main()
