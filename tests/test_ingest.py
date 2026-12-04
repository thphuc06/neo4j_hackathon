import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from shipset import cli, ingest, labels, lineage, normalize
from shipset import models as m
from shipset.ingest import ingest_fixtures, ingest_shipment
from shipset.parse import parse_shipment
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SHIPMENTS = FIXTURES / "shipments"


def test_ingest_fixtures_ingests_six_shipments(store):
    assert ingest_fixtures(store, FIXTURES) == 6
    rows = store.read("MATCH (s:Shipment) RETURN s.key AS key ORDER BY key")
    assert [r["key"] for r in rows] == [f"SHP-00{n}" for n in range(1, 7)]


def test_shp003_has_nine_documents(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    rows = store.read(
        "MATCH (:Shipment {key: 'SHP-003'})-[:HAS_DOC]->(d:Document) RETURN d.key AS key"
    )
    assert len(rows) == 9


def test_shp003_value_counts_follow_the_layouts(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    rows = store.read(
        "MATCH (:Shipment {key: 'SHP-003'})-[:HAS_DOC]->(d:Document)-[:STATES]->(v:Value) "
        "RETURN d.type AS type, count(v) AS n"
    )
    assert {r["type"]: r["n"] for r in rows} == {
        t: len(labels.fields_of(t)) for t in m.DOCUMENT_TYPES if labels.fields_of(t)
    }


def test_value_keeps_raw_and_norm(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    rows = store.read(
        "MATCH (d:Document)-[:STATES]->(v:Value {key: 'SHP-003/packing_list/container_no@1'}) "
        "RETURN d.key AS doc, v.field AS field, v.raw AS raw, v.norm AS norm, "
        "v.rev AS rev, v.current AS current"
    )
    assert rows == [
        {
            "doc": "SHP-003/packing_list",
            "field": "container_no",
            "raw": "ZPAU 043137-7",
            "norm": "ZPAU0431377",
            "rev": 1,
            "current": True,
        }
    ]


def test_shp003_has_eight_lines_with_product_and_container(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    count = store.read(
        "MATCH (:Shipment {key: 'SHP-003'})-[:HAS_DOC]->(:Document)-[:HAS_LINE]->(l:Line) "
        "RETURN count(l) AS n"
    )
    assert count == [{"n": 8}]
    rows = store.read(
        "MATCH (:Document {key: 'SHP-003/packing_list'})-[:HAS_LINE]->"
        "(l:Line {key: 'SHP-003/packing_list/line/2@1'}) "
        "MATCH (l)-[:OF]->(p:Product) MATCH (l)-[:PACKED_IN]->(c:Container) "
        "RETURN l.no AS no, l.rev AS rev, l.current AS current, "
        "l.description AS description, l.cartons AS cartons, l.net_kg AS net_kg, "
        "l.gross_kg AS gross_kg, l.net_kg_raw AS net_kg_raw, l.gross_kg_raw AS gross_kg_raw, "
        "p.key AS product, p.name AS product_name, c.key AS container, c.number AS number"
    )
    assert rows == [
        {
            "no": 2,
            "rev": 1,
            "current": True,
            "description": "FROZEN PANGASIUS FILLETS",
            "cartons": 420,
            "net_kg": "4200.00",
            "gross_kg": "4554.50",
            "net_kg_raw": "4,200.00",
            "gross_kg_raw": "4,554.50",
            "product": "PRD-FROZEN-PANGASIUS-FILLETS",
            "product_name": "FROZEN PANGASIUS FILLETS",
            "container": "ZPAU0431377",
            "number": "ZPAU0431377",
        }
    ]


def test_tally_and_packing_list_share_products_and_container(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    products = store.read(
        "MATCH (l:Line)-[:OF]->(p:Product) RETURN p.key AS key, count(l) AS lines ORDER BY key"
    )
    assert products == [
        {"key": "PRD-FROZEN-PANGASIUS-FILLETS", "lines": 2},
        {"key": "PRD-FROZEN-SNAKEHEAD-FILLETS", "lines": 2},
        {"key": "PRD-FROZEN-SQUID-TUBES", "lines": 2},
        {"key": "PRD-FROZEN-TUNA-LOINS", "lines": 2},
    ]
    containers = store.read(
        "MATCH (l:Line)-[:PACKED_IN]->(c:Container) RETURN c.key AS key, count(l) AS lines"
    )
    assert containers == [{"key": "ZPAU0431377", "lines": 8}]


def test_line_key_names_the_document_line_and_revision():
    # SPEC 7.3: Line key ``SHP-001/packing_list/line/1@1``.
    assert ingest.line_key("SHP-001", "packing_list", 1) == "SHP-001/packing_list/line/1@1"
    assert ingest.line_key("SHP-004", "loading_tally", 3, rev=2) == (
        "SHP-004/loading_tally/line/3@2"
    )


def test_every_line_is_revision_1_and_current(store):
    # SPEC 7.3: Lines are versioned like Values (PLAN WP 2.0).
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    rows = store.read(
        "MATCH (d:Document)-[:HAS_LINE]->(l:Line) "
        "RETURN d.type AS type, l.key AS key, l.no AS no, l.rev AS rev, l.current AS current "
        "ORDER BY type, no"
    )
    assert len(rows) == 8
    assert [(r["type"], r["no"]) for r in rows] == [
        (t, n) for t in ("loading_tally", "packing_list") for n in range(1, 5)
    ]
    for r in rows:
        assert r["key"] == f"SHP-003/{r['type']}/line/{r['no']}@1"
        assert (r["rev"], r["current"]) == (1, True)


def test_documents_name_their_parties_by_normalised_name(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    rows = store.read(
        "MATCH (:Document {key: 'SHP-003/booking_confirmation'})-[r:NAMES]->(p:Party) "
        "RETURN r.as AS as_field, p.key AS key, p.name AS name ORDER BY as_field"
    )
    assert rows == [
        {
            "as_field": "consignee",
            "key": "OAKMOOR COLD CHAIN COMPANY LIMITED",
            "name": "OAKMOOR COLD CHAIN COMPANY LIMITED",
        },
        {
            "as_field": "notify_party",
            "key": "MARIGOLD CLEARING SERVICES COMPANY LIMITED",
            "name": "MARIGOLD CLEARING SERVICES COMPANY LIMITED",
        },
        {
            "as_field": "shipper",
            "key": "SEVEN TIDES FROZEN SEAFOOD CORPORATION",
            "name": "SEVEN TIDES FROZEN SEAFOOD CORPORATION",
        },
    ]
    # booking 3 + sales contract 2 + invoice 2 + shipping instruction 3 + draft B/L 3 + health 1
    totals = store.read(
        "MATCH ()-[r:NAMES]->(p:Party) RETURN count(r) AS r, count(DISTINCT p) AS p"
    )
    assert totals == [{"r": 14, "p": 3}]


def test_ingest_uses_the_party_fields_of_normalize():
    # One definition of which fields name a Party (review fix: no local copy in ingest).
    assert ingest.PARTY_FIELDS is normalize.PARTY_FIELDS


# A property value written as a literal: a number, boolean, null or quoted string after ``key:``.
_LITERAL_VALUE = re.compile(r"\w\s*:\s*(?:-?\d|true\b|false\b|null\b|'|\")", re.IGNORECASE)


def test_ingest_cypher_takes_every_value_as_a_parameter():
    # CLAUDE.md: Cypher constants use parameters for all values.
    constants = {
        name: value
        for name, value in vars(ingest).items()
        if name.isupper() and isinstance(value, str) and re.search(r"\b(CREATE|MERGE)\b", value)
    }
    assert {"CREATE_DOCUMENT", "CREATE_VALUES"} <= set(constants)
    for name, cypher in constants.items():
        assert not _LITERAL_VALUE.search(cypher), (name, cypher)


def test_draft_bl_seal_traces_back_to_the_seal_notice(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    rows = store.read(
        "MATCH p = (:Value {key: 'SHP-003/draft_bl/seal_no@1'})-[:DERIVED_FROM*]->(end:Value) "
        "WHERE NOT (end)-[:DERIVED_FROM]->() "
        "RETURN [n IN nodes(p) | n.key] AS chain"
    )
    assert rows == [
        {
            "chain": [
                "SHP-003/draft_bl/seal_no@1",
                "SHP-003/shipping_instruction/seal_no@1",
                "SHP-003/packing_list/seal_no@1",
                "SHP-003/container_seal_notice/seal_no@1",
            ]
        }
    ]


def test_source_values_derive_from_nothing(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    rows = store.read(
        "MATCH (d:Document {role: 'source'})-[:STATES]->(v:Value)-[r:DERIVED_FROM]->() "
        "RETURN count(r) AS n"
    )
    assert rows == [{"n": 0}]


# --- CLI: build and generate ------------------------------------------------------------------


def _repo_with_fixtures(tmp_path, monkeypatch):
    """A fake repo root holding a copy of the committed shipment fixtures only."""
    shutil.copytree(SHIPMENTS, tmp_path / "fixtures" / "shipments")
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    return tmp_path


def test_build_exits_1_without_fixtures(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    assert cli.main(["build"]) == 1
    assert "fixtures" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()


def test_build_ingests_fixtures_without_regenerating_them(tmp_path, monkeypatch, capsys):
    root = _repo_with_fixtures(tmp_path, monkeypatch)
    assert cli.main(["build"]) == 0
    out = capsys.readouterr().out
    assert re.fullmatch(r"built data/store: 6 shipments, \d+ nodes in \d+\.\d\d s\n", out), out
    assert sorted(p.name for p in (root / "fixtures").iterdir()) == ["shipments"]
    with GraphStore(str(root / "data" / "store"), read_only=True) as s:
        assert s.read("MATCH (n:Shipment) RETURN count(n) AS n") == [{"n": 6}]


def test_two_builds_give_identical_graph_json(tmp_path, monkeypatch):
    root = _repo_with_fixtures(tmp_path, monkeypatch)
    graph = root / "data" / "store" / "graph.json"
    assert cli.main(["build"]) == 0
    first = graph.read_bytes()
    assert cli.main(["build"]) == 0
    assert graph.read_bytes() == first  # NFR-3


def test_generate_writes_fixtures(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    assert cli.main(["generate"]) == 0
    # 6 shipments x 9 documents, 3 change files, 2 ground-truth files (PLAN WP 1A)
    assert capsys.readouterr().out == "wrote 59 files to fixtures\n"
    assert len(list((tmp_path / "fixtures").rglob("*.*"))) == 59


# --- docs/queries.cypher ----------------------------------------------------------------------

QUERIES_FILE = Path(__file__).resolve().parent.parent / "docs" / "queries.cypher"
_HEADER = re.compile(r"// ([QI]\d+): (.+)")


def named_queries() -> dict[str, str]:
    """``{"Q1": "<cypher without the closing semicolon>", ...}`` from docs/queries.cypher."""
    queries: dict[str, str] = {}
    name = None
    body: list[str] = []
    for line in QUERIES_FILE.read_text(encoding="utf-8").splitlines():
        header = _HEADER.fullmatch(line.strip())
        if header:
            name, body = header.group(1), []
        elif name is not None and line.strip() and not line.lstrip().startswith("//"):
            body.append(line.strip())
            if line.rstrip().endswith(";"):
                queries[name] = " ".join(body)[:-1]
                name = None
    return queries


@pytest.fixture(scope="module")
def built_store(tmp_path_factory):
    """A store built from the committed fixtures, shared by the read-only tests below."""
    path = tmp_path_factory.mktemp("built") / "store"
    s = GraphStore(str(path))
    s.apply_schema()
    ingest_fixtures(s, FIXTURES)
    yield s
    s.close()


def test_queries_file_has_the_required_named_queries():
    queries = named_queries()
    assert len([n for n in queries if n.startswith("Q")]) >= 8  # FR-13
    assert {"I1", "I2", "I3", "I4"} <= set(queries)
    for cypher in queries.values():
        assert '"' not in cypher and "$" not in cypher  # safe inside -c "..."


@pytest.mark.parametrize("name", ["I1", "I2", "I3", "I4"])
def test_integrity_query_finds_no_exceptions(built_store, name):
    assert built_store.read(named_queries()[name]) == []


def test_i4_reports_a_line_no_with_two_current_lines_or_none(store):
    # SPEC 7.3: exactly one current Line per document and line no. Break it both ways.
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-003"))
    store.write_tx(
        [
            (
                "MATCH (d:Document {key: $doc}) "
                "CREATE (d)-[:HAS_LINE]->(:Line {key: $key, no: $no, rev: $rev, current: $cur})",
                {"doc": "SHP-003/packing_list", "key": "x@2", "no": 1, "rev": 2, "cur": True},
            ),
            (
                "MATCH (l:Line {key: $key}) SET l.current = $cur",
                {"key": "SHP-003/loading_tally/line/3@1", "cur": False},
            ),
        ]
    )
    assert store.read(named_queries()["I4"]) == [
        {"document": "SHP-003/loading_tally", "no": 3, "current": 0},
        {"document": "SHP-003/packing_list", "no": 1, "current": 2},
    ]


def test_built_store_counts(built_store):
    rows = built_store.read(
        "MATCH (s:Shipment) WITH count(s) AS shipments "
        "MATCH (d:Document) WITH shipments, count(d) AS documents "
        "MATCH (n)-[r]->() WITH shipments, documents, n, count(r) AS out "
        "RETURN shipments, documents, max(out) AS max_out"
    )
    assert rows[0]["shipments"] == 6 and rows[0]["documents"] == 54
    assert rows[0]["max_out"] < 200


def test_every_issued_value_is_linked_to_its_lineage_upstream(built_store):
    rows = built_store.read(
        "MATCH (d:Document)-[:STATES]->(v:Value)-[:DERIVED_FROM]->(u:Value)"
        "<-[:STATES]-(ud:Document) "
        "RETURN d.key AS doc, d.type AS type, v.field AS field, ud.key AS up_doc, "
        "ud.type AS up_type, u.field AS up_field"
    )
    # Every link joins two documents of one shipment along a row of the lineage map ...
    for r in rows:
        assert r["doc"].split("/")[0] == r["up_doc"].split("/")[0]
        assert lineage.upstream_of(r["type"], r["field"]) == (r["up_type"], r["up_field"])
    # ... and every issued value of every shipment has its link.
    issued = [t for t in m.DOCUMENT_TYPES if m.DOCUMENT_ROLE_BY_TYPE[t] == m.ROLE_ISSUED]
    assert len(rows) == 6 * sum(len(labels.fields_of(t)) for t in issued)


RELATE = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "relate" / "relate.exe"
RELATE_CLI = str(RELATE) if RELATE.is_file() else shutil.which("relate")
REPO_STORE = Path(__file__).resolve().parent.parent / "data" / "store"
BUILD_SECONDS_LIMIT = 10.0  # NFR-4


@pytest.fixture(scope="module")
def cli_build(tmp_path_factory):
    """``(root, seconds)``: one ``shipset build`` of the committed fixtures in a fake repo root."""
    root = tmp_path_factory.mktemp("repo")
    shutil.copytree(SHIPMENTS, root / "fixtures" / "shipments")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cli, "REPO_ROOT", root)
        started = time.perf_counter()
        assert cli.main(["build"]) == 0
        seconds = time.perf_counter() - started
    return root, seconds


def test_build_finishes_in_under_ten_seconds(cli_build):
    _, seconds = cli_build
    assert seconds < BUILD_SECONDS_LIMIT, f"build took {seconds:.2f} s"  # NFR-4


def test_build_persists_the_planted_findings(cli_build):
    # FR-15: an agent can query the planted errors in the built store.
    root, _ = cli_build
    errors = json.loads((FIXTURES / "expected" / "errors.json").read_text(encoding="utf-8"))
    with GraphStore(str(root / "data" / "store"), read_only=True) as s:
        rows = s.read(
            "MATCH (f:Finding)-[:ABOUT]->(v:Value)<-[:STATES]-(d:Document) "
            "RETURN split(f.key, '/')[0] AS shipment, f.check AS check, d.type AS document_type, "
            "v.field AS field, f.status AS status"
        )
    assert sorted((r["shipment"], r["check"], r["document_type"], r["field"]) for r in rows) == (
        sorted(
            (e["shipment"], e["check"], e["document_type"], e["field"]) for e in errors["errors"]
        )
    )
    assert {r["status"] for r in rows} == {"open"}


def test_committed_store_matches_a_fresh_build(cli_build):
    root, _ = cli_build
    fresh = (root / "data" / "store" / "graph.json").read_bytes()
    committed = (REPO_STORE / "graph.json").read_bytes()
    assert committed == fresh, "data/store is stale: stop `shipset serve`, run `shipset build`"


@pytest.mark.skipif(RELATE_CLI is None, reason="relate CLI not installed")
@pytest.mark.parametrize("name", sorted(named_queries()))
def test_every_named_query_runs_in_the_relate_cli(cli_build, name):
    root, _ = cli_build
    result = subprocess.run(
        [RELATE_CLI, "-d", str(root / "data" / "store"), "--read-only", "--json", "-c"]
        + [named_queries()[name]],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, (name, result.stderr)
    rows = json.loads(result.stdout)["data"]
    if name.startswith("Q"):
        assert rows, f"{name} returned no rows"
    else:
        assert rows == [], f"{name} found exceptions: {rows}"
