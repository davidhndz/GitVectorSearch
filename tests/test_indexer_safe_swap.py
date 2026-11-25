"""The indexer must never leave a file unsearchable because embedding failed: it embeds first, writes the new
chunks, and only then removes the old ones."""
import hashlib
import subprocess

import numpy as np
import pytest

from codesearch import config, indexer, store
from codesearch.embed import EmbeddingError
from codesearch.registry import RepoConfig

DIM = 8


def _fake_embed(texts):
    out = []
    for t in texts:
        seed = int(hashlib.md5(t.encode()).hexdigest()[:8], 16)
        v = np.random.default_rng(seed).normal(size=DIM)
        out.append((v / np.linalg.norm(v)).tolist())
    return out


@pytest.fixture(autouse=True)
def fake_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "LANCEDB_DIR", tmp_path / "data" / "lancedb")
    monkeypatch.setattr(indexer, "embed_documents", _fake_embed)
    monkeypatch.setattr(indexer, "embedding_dim", lambda: DIM)


def git(d, *args):
    subprocess.run(["git", *args], cwd=d, check=True, capture_output=True)


def write(d, rel, content):
    f = d / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)
    git(d, "add", "-A")


@pytest.fixture
def repo(tmp_path):
    d = tmp_path / "shop"
    d.mkdir()
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@t")
    git(d, "config", "user.name", "t")
    write(d, "a.py", "def alpha():\n    return 1\n\n\ndef beta():\n    return 2\n")
    write(d, "b.py", "def gamma():\n    return 3\n")
    git(d, "commit", "-qm", "init")
    return d, {"shop": RepoConfig("shop", d)}


def run(reg):
    return indexer.index_repo("shop", reg, progress=lambda s: None)


def symbols(path=None):
    rows = [r for r in store.open_table().to_arrow().to_pylist() if r["repo"] == "shop"]
    return sorted(r["symbol"] for r in rows if path is None or r["path"] == path)


def fail_embedding(monkeypatch, when=lambda texts: True, exc=EmbeddingError("ollama is down")):
    def boom(texts):
        if when(texts):
            raise exc
        return _fake_embed(texts)
    monkeypatch.setattr(indexer, "embed_documents", boom)


# ---- a failed embedding must not cost the file its old chunks ----

def test_embedding_failure_keeps_the_old_chunks_searchable(repo, monkeypatch):
    d, reg = repo
    run(reg)
    assert symbols("a.py") == ["alpha", "beta"]
    write(d, "a.py", "def alpha():\n    return 10\n\n\ndef delta():\n    return 4\n")
    fail_embedding(monkeypatch)
    s = run(reg)
    assert s.failed == ["a.py"]
    assert symbols("a.py") == ["alpha", "beta"]          # the old version is still there
    assert symbols("b.py") == ["gamma"]


def test_failed_file_is_retried_on_the_next_run(repo, monkeypatch):
    d, reg = repo
    run(reg)
    write(d, "a.py", "def alpha():\n    return 10\n\n\ndef delta():\n    return 4\n")
    fail_embedding(monkeypatch)
    run(reg)
    monkeypatch.setattr(indexer, "embed_documents", _fake_embed)
    s = run(reg)
    assert s.files_reindexed == 1 and not s.failed
    assert symbols("a.py") == ["alpha", "delta"]          # beta is gone, delta is in


def test_new_file_whose_embedding_fails_is_absent_then_picked_up(repo, monkeypatch):
    d, reg = repo
    run(reg)
    write(d, "c.py", "def omega():\n    return 9\n")
    fail_embedding(monkeypatch)
    assert run(reg).failed == ["c.py"]
    assert "omega" not in symbols()
    monkeypatch.setattr(indexer, "embed_documents", _fake_embed)
    run(reg)
    assert "omega" in symbols()


def test_a_run_interrupted_midway_keeps_every_file_searchable(repo, monkeypatch):
    d, reg = repo
    run(reg)
    write(d, "a.py", "def alpha():\n    return 10\n")
    write(d, "b.py", "def gamma():\n    return 30\n\n\ndef epsilon():\n    return 5\n")
    calls = []

    def interrupt_on_second(texts):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return _fake_embed(texts)

    monkeypatch.setattr(indexer, "embed_documents", interrupt_on_second)
    with pytest.raises(KeyboardInterrupt):
        run(reg)
    assert symbols("a.py") == ["alpha"]                   # finished before the interrupt: new version stored
    assert symbols("b.py") == ["gamma"]                   # interrupted: old version intact, not missing
    monkeypatch.setattr(indexer, "embed_documents", _fake_embed)
    run(reg)
    assert symbols("b.py") == ["epsilon", "gamma"]


# ---- a successful run still replaces everything ----

def test_successful_run_removes_chunks_that_no_longer_exist(repo):
    d, reg = repo
    run(reg)
    write(d, "a.py", "def alpha():\n    return 1\n")
    s = run(reg)
    assert s.files_reindexed == 1
    assert symbols("a.py") == ["alpha"]


def test_file_emptied_to_no_chunks_loses_its_old_chunks(repo):
    d, reg = repo
    run(reg)
    write(d, "b.py", "\n")
    run(reg)
    assert symbols("b.py") == []


def test_deleted_file_is_removed(repo):
    d, reg = repo
    run(reg)
    (d / "b.py").unlink()
    git(d, "add", "-A")
    s = run(reg)
    assert s.files_deleted == 1 and symbols("b.py") == []


def test_unchanged_run_writes_nothing(repo):
    d, reg = repo
    run(reg)
    s = run(reg)
    assert s.files_reindexed == 0 and s.chunks_written == 0


def test_force_replaces_rows_without_duplicates(repo):
    d, reg = repo
    run(reg)
    before = symbols()
    indexer.index_repo("shop", reg, progress=lambda s: None, force=True)
    assert symbols() == before


# ---- a crash between writing the new rows and removing the old ones heals itself ----

def test_crash_between_write_and_cleanup_is_repaired_next_run(repo, monkeypatch):
    d, reg = repo
    run(reg)
    # delta starts on a different line than the old beta, so beta's row is not overwritten and survives the crash
    write(d, "a.py", "def alpha():\n    return 10\n\n\n\n\n\ndef delta():\n    return 4\n")

    armed = [True]
    real = store.delete_ids

    def crash(*a, **k):
        if armed[0]:
            raise RuntimeError("process killed")
        return real(*a, **k)

    monkeypatch.setattr(store, "delete_ids", crash)
    with pytest.raises(RuntimeError):
        run(reg)
    assert set(symbols("a.py")) == {"alpha", "beta", "delta"}   # nothing lost; the old beta row lingers beside the new rows
    armed[0] = False
    s = run(reg)
    assert s.files_reindexed == 1                          # the mixed old/new rows were noticed
    assert symbols("a.py") == ["alpha", "delta"]
