import pytest

from shipset.store import GraphStore


@pytest.fixture
def store(tmp_path):
    """A fresh writable store with the schema applied."""
    s = GraphStore(str(tmp_path / "store"))
    s.apply_schema()
    yield s
    s.close()
