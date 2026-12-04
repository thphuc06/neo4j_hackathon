from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from shipset import cli
from shipset.cli import build_parser, main, rebuild_store
from shipset.models import Finding
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ERRORS = json.loads((FIXTURES / "expected" / "errors.json").read_text(encoding="utf-8"))


def test_rebuild_store_twice_in_a_row(tmp_path):
    target = rebuild_store(tmp_path)
    assert target == tmp_path / "data" / "store"
    first = (target / "graph.json").read_bytes()
    rebuild_store(tmp_path)
    assert (target / "graph.json").read_bytes() == first  # deterministic (NFR-3)
    with GraphStore(str(target), read_only=True) as s:
        assert len(s.read("SHOW CONSTRAINTS")) == 9


def test_rebuild_deletes_old_content(tmp_path):
    target = rebuild_store(tmp_path)
    with GraphStore(str(target)) as s:
        s.write_tx([("CREATE (:Shipment {key: 'SHP-001'})", {})])
    rebuild_store(tmp_path)
    with GraphStore(str(target), read_only=True) as s:
        assert s.read("MATCH (n) RETURN count(n) AS n")[0]["n"] == 0


def test_rebuild_refuses_any_other_path(tmp_path):
    victim = tmp_path / "precious"
    victim.mkdir()
    (victim / "keep.txt").write_text("x")
    for bad in (victim, tmp_path, tmp_path / "data", tmp_path / "data" / "store" / ".." / ".."):
        with pytest.raises(ValueError):
            rebuild_store(tmp_path, bad)
    assert (victim / "keep.txt").exists()


def test_only_diff_is_unimplemented(capsys):
    assert main(["diff"]) == 2
    assert "not implemented yet (see docs/PLAN.md)" in capsys.readouterr().err


def test_serve_options():
    args = build_parser().parse_args(["serve", "--port", "9000", "--no-browser"])
    assert (args.port, args.no_browser) == (9000, True)


# --- check (FR-11) ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    """A fake repo root with the committed fixtures and a store built from them."""
    root = tmp_path_factory.mktemp("repo")
    shutil.copytree(FIXTURES, root / "fixtures")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cli, "REPO_ROOT", root)
        assert main(["build"]) == 0
    return root


@pytest.fixture
def in_repo(repo, monkeypatch):
    monkeypatch.setattr(cli, "REPO_ROOT", repo)
    return repo


def _planted(ref: str | None = None) -> list[tuple[str, str, str, str]]:
    return sorted(
        (e["shipment"], e["check"], e["document_type"], e["field"])
        for e in ERRORS["errors"]
        if ref is None or e["shipment"] == ref
    )


def test_check_exits_1_and_prints_the_planted_findings(in_repo, capsys):
    assert main(["check"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["shipment", "check", "severity", "document", "field", "message"]
    rows = [line.split()[:5] for line in out[1:] if line.strip()]
    assert sorted((r[0], r[1], r[3], r[4]) for r in rows) == _planted()
    assert {r[2] for r in rows} == {"error", "warning"}


def test_check_a_clean_shipment_exits_0(in_repo, capsys):
    assert main(["check", "--shipment", "SHP-001"]) == 0
    assert capsys.readouterr().out == "SHP-001: no findings\n"


def test_check_json_is_a_sorted_list_of_findings(in_repo, capsys):
    assert main(["check", "--shipment", "SHP-005", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert [(d["shipment_ref"], d["check"], d["document_type"], d["field"]) for d in data] == (
        _planted("SHP-005")
    )
    for d in data:
        assert list(d) == sorted(Finding.__dataclass_fields__)
        assert isinstance(d["path_node_keys"], list)


def test_check_json_of_a_clean_shipment_is_an_empty_list(in_repo, capsys):
    assert main(["check", "--shipment", "SHP-001", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_check_an_unknown_shipment_exits_2(in_repo, capsys):
    assert main(["check", "--shipment", "SHP-999"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: no shipment SHP-999 in data/store\n"


def test_check_without_a_store_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    assert main(["check"]) == 2
    assert "run `python -m shipset build` first" in capsys.readouterr().err


# --- evaluate (SPEC 10.1, 10.2) --------------------------------------------------------------


def _store_hashes(root: Path) -> dict[str, str]:
    store = root / "data" / "store"
    return {
        p.relative_to(store).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(store.rglob("*"))
        if p.is_file()
    }


def test_evaluate_prints_both_tables_and_exits_0(in_repo, capsys):
    before = _store_hashes(in_repo)
    assert main(["evaluate"]) == 0
    out = capsys.readouterr().out
    assert _store_hashes(in_repo) == before
    lines = out.splitlines()
    assert lines[0] == "SPEC 10.1 Correctness against ground truth"
    assert lines[1].split() == ["metric", "target", "result", "met"]
    assert lines[2].startswith("Planted errors found (recall)")
    assert lines[2].split()[-6:] == ["100%", "100%", "(4", "of", "4)", "yes"]
    assert "SPEC 10.2 Text search for the old value" in out
    assert out.rstrip().endswith("evaluate: every SPEC 10.1 target met")
    for ref, field in (("SHP-001", "seal_no"), ("SHP-002", "vessel"), ("SHP-004", "total_cartons")):
        assert any(line.split()[:2] == [ref, field] for line in lines), (ref, field)


def test_evaluate_json_has_the_same_data(in_repo, capsys):
    assert main(["evaluate", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["passed"] is True
    assert [t["met"] for t in data["targets"]] == [True] * 6
    assert len(data["text_search"]) == 6


def test_evaluate_exits_1_when_a_target_is_missed(tmp_path, monkeypatch, capsys):
    shutil.copytree(FIXTURES, tmp_path / "fixtures")
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    assert main(["build"]) == 0
    with GraphStore(str(tmp_path / "data" / "store")) as s:  # hide one planted conflict
        s.write_tx(
            [
                (
                    "MATCH (v:Value {key: $key}) SET v.norm = $norm",
                    {"key": "SHP-005/draft_bl/voyage@1", "norm": "V104E"},
                )
            ]
        )
    capsys.readouterr()
    assert main(["evaluate"]) == 1
    out = capsys.readouterr().out
    assert "75% (3 of 4)  no" in out
    assert out.rstrip().endswith("evaluate: 1 SPEC 10.1 target(s) missed")


def test_evaluate_without_a_store_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    assert main(["evaluate"]) == 2
    assert "run `python -m shipset build` first" in capsys.readouterr().err
