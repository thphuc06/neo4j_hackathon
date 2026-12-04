from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from shipset import cli
from shipset.change import apply_corrections, receive_change
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GRAPH = "data/store/graph.json"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, encoding="utf-8"
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    shutil.copytree(FIXTURES, tmp_path / "fixtures")
    assert cli.main(["build"]) == 0
    capsys.readouterr()

    _git(tmp_path, "init")
    _git(tmp_path, "add", "--", GRAPH)
    _git(
        tmp_path,
        "-c",
        "user.name=Shipset Test",
        "-c",
        "user.email=shipset@example.invalid",
        "commit",
        "-m",
        "Fixture baseline",
    )
    return tmp_path


def test_diff_prints_old_and_new_seal_numbers_against_head(repo, capsys):
    text = (FIXTURES / "changes" / "SHP-001.container_seal_notice.txt").read_text(encoding="utf-8")
    with GraphStore(str(cli.store_path(repo))) as store:
        change = receive_change(store, "SHP-001", text)
        assert len(change.new_findings) == 5
        assert apply_corrections(store, "SHP-001").findings == ()

    _git(repo, "add", "--", GRAPH)
    snapshot = (repo / GRAPH).read_bytes()
    assert cli.main(["diff"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    lines = output.out.splitlines()
    assert '-SHP-001/container_seal_notice/seal_no = "RS19252914"' in lines
    assert '+SHP-001/container_seal_notice/seal_no = "RS47882505"' in lines
    assert '-SHP-001/draft_bl/seal_no = "RS19252914"' in lines
    assert '+SHP-001/draft_bl/seal_no = "RS47882505"' in lines
    assert f"--- HEAD:{GRAPH}" in lines
    assert f"+++ {GRAPH}" in lines
    assert any('"type": "SUPERSEDES"' in line for line in lines)
    assert (repo / GRAPH).read_bytes() == snapshot


def test_diff_reports_an_unchanged_store(repo, capsys):
    assert cli.main(["diff"]) == 0
    assert capsys.readouterr().out == f"No changes to {GRAPH} since HEAD.\n"


def test_diff_reports_a_missing_store(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    assert cli.main(["diff"]) == 2
    assert "Run `python -m shipset build` first." in capsys.readouterr().err


@pytest.mark.parametrize("content", [b"{", b"[]"])
def test_diff_rejects_an_invalid_working_snapshot(repo, capsys, content):
    (repo / GRAPH).write_bytes(content)
    assert cli.main(["diff"]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert f"cannot read {GRAPH} as a Relate JSON snapshot" in output.err
    assert (repo / GRAPH).read_bytes() == content
