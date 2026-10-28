from dataclasses import dataclass

import numpy as np
import pytest

from codesearch import config, store

DIM = 8


@dataclass
class C:
    repo: str
    path: str
    language: str
    symbol: str
    kind: str
    start_line: int
    end_line: int
    code: str


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LANCEDB_DIR", tmp_path / "lancedb")


def vec(seed: int) -> list[float]:
    v = np.random.default_rng(seed).normal(size=DIM)
    return (v / np.linalg.norm(v)).tolist()


def row(repo, path, line, symbol, code, seed, file_hash="h1"):
    c = C(repo, path, "csharp", symbol, "method", line, line + 5, code)
    return store.make_row(c, code, vec(seed), file_hash, "abc123")


def fill():
    t = store.open_table("m", DIM)
    store.upsert_chunks(t, [
        row("A", "a/Retry.cs", 1, "RetryHandler.Execute", "retry failed sync with backoff", 1),
        row("A", "a/Other.cs", 1, "Other.Run", "format invoice number", 2),
        row("B", "b/Retry.cs", 1, "RetryPolicy.Run", "retry policy for http calls", 3),
    ])
    store.build_fts_index(t)
    return t


def test_vector_search_with_and_without_repo_filter():
    t = fill()
    q = vec(1)
    both = store.vector_search(t, q, 10)
    assert {r["repo"] for r in both} == {"A", "B"}
    assert both[0]["symbol"] == "RetryHandler.Execute"
    only_b = store.vector_search(t, q, 10, repo="B")
    assert {r["repo"] for r in only_b} == {"B"}


def test_keyword_search_with_and_without_repo_filter():
    t = fill()
    both = store.keyword_search(t, "retry", 10)
    assert {r["repo"] for r in both} == {"A", "B"}
    only_a = store.keyword_search(t, "retry", 10, repo="A")
    assert [r["repo"] for r in only_a] == ["A"]
    assert store.keyword_search(t, "zzzznotthere", 10) == []


def test_file_hashes_and_delete_are_per_repo():
    t = fill()
    assert store.get_file_hashes(t, "A") == {"a/Retry.cs": "h1", "a/Other.cs": "h1"}
    store.delete_by_path(t, "A", ["a/Retry.cs"])
    assert store.count_chunks(t, "A") == 1
    assert store.count_chunks(t, "B") == 1      # untouched
    assert store.get_file_hashes(t, "nope") == {}


def test_upsert_replaces_same_id():
    t = fill()
    store.upsert_chunks(t, [row("A", "a/Retry.cs", 1, "RetryHandler.Execute", "new code", 9, "h2")])
    assert store.count_chunks(t) == 3
    assert store.get_file_hashes(t, "A")["a/Retry.cs"] == "h2"


def test_path_with_apostrophe():
    t = store.open_table("m", DIM)
    store.upsert_chunks(t, [row("A", "it's/x.cs", 1, "X.Y", "code", 4)])
    store.delete_by_path(t, "A", ["it's/x.cs"])
    assert store.count_chunks(t) == 0


def test_model_mismatch_refuses():
    store.open_table("model-1", DIM)
    with pytest.raises(store.ModelMismatchError):
        store.open_table("model-2", DIM)