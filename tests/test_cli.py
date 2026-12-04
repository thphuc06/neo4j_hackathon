import pytest

from shipset.cli import build_parser, main, rebuild_store
from shipset.store import GraphStore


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


def test_unimplemented_commands_exit_2(capsys):
    for cmd in ("generate", "check", "evaluate", "diff"):
        assert main([cmd]) == 2
    assert "not implemented yet (see docs/PLAN.md)" in capsys.readouterr().err


def test_serve_options():
    args = build_parser().parse_args(["serve", "--port", "9000", "--no-browser"])
    assert (args.port, args.no_browser) == (9000, True)
