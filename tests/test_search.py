import hashlib
import subprocess

import numpy as np
import pytest

from codesearch import config, indexer, search as search_mod
from codesearch.registry import RepoConfig, UnknownRepoError
from codesearch.search import rrf_merge, search

DIM = 8


def _fake_embed_one(t: str) -> list[float]:
    seed = int(hashlib.md5(t.encode()).hexdigest()[:8], 16)
    v = np.random.default_rng(seed).normal(size=DIM)
    return (v / np.linalg.norm(v)).tolist()


@pytest.fixture(autouse=True)
def fake_env(tmp_path, monkeypatch):
    """Throwaway database + fake embedder, so no Ollama is needed."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "LANCEDB_DIR", tmp_path / "data" / "lancedb")
    monkeypatch.setattr(indexer, "embed_documents", lambda texts: [_fake_embed_one(t) for t in texts])
    monkeypatch.setattr(indexer, "embedding_dim", lambda: DIM)
    monkeypatch.setattr(search_mod, "embed_query", _fake_embed_one)


def git(d, *args):
    subprocess.run(["git", *args], cwd=d, check=True, capture_output=True)


def make_repo(root, name, files):
    d = root / name
    d.mkdir()
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@t")
    git(d, "config", "user.name", "t")
    for rel, content in files.items():
        (d / rel).write_text(content)
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    return d


@pytest.fixture
def registry(tmp_path):
    a = make_repo(tmp_path, "repoA", {
        "RetryHandler.cs": "class RetryHandler { void ExecuteAsync() { /* retry failed sync */ } }\n",
        "Invoice.cs": "class InvoiceFormatter { string Format() { return \"x\"; } }\n",
        "notes.md": "# notes\nretry policy notes\n",
    })
    b = make_repo(tmp_path, "repoB", {
        "RetryPolicy.cs": "class RetryPolicy { void Run() { /* retry http calls */ } }\n",
        "Billing.cs": "class BillingService { void Charge() { } }\n",
    })
    reg = {"A": RepoConfig("A", a), "B": RepoConfig("B", b)}
    indexer.index_repo("A", reg, progress=lambda s: None)
    indexer.index_repo("B", reg, progress=lambda s: None)
    return reg


# ---- RRF ----

def test_rrf_rows_found_by_both_lists_win():
    a, b, c = {"id": "a"}, {"id": "b"}, {"id": "c"}
    merged = rrf_merge([[a, b], [b, c]])
    assert [r["id"] for r, _ in merged] == ["b", "a", "c"]


# ---- search ----

def test_exact_class_name_returns_that_class(registry):
    results = search("RetryHandler", registry=registry)
    assert results[0].symbol == "RetryHandler"
    assert results[0].repo == "A"


def test_repo_filter_only_returns_that_repo(registry):
    only_a = search("retry", repo="A", registry=registry)
    assert only_a and {r.repo for r in only_a} == {"A"}
    only_b = search("retry", repo="B", registry=registry)
    assert only_b and {r.repo for r in only_b} == {"B"}


def test_no_repo_filter_searches_everything(registry):
    both = search("retry", registry=registry)
    assert {"A", "B"} <= {r.repo for r in both}


def test_language_filter(registry):
    md = search("retry", language="markdown", registry=registry)
    assert md and {r.language for r in md} == {"markdown"}
    cs = search("retry", language="csharp", registry=registry)
    assert cs and "markdown" not in {r.language for r in cs}


def test_unknown_repo_raises_and_lists_known(registry):
    with pytest.raises(UnknownRepoError) as e:
        search("retry", repo="nope", registry=registry)
    assert "A" in str(e.value) and "B" in str(e.value)


def test_blank_query_returns_empty_list(registry):
    assert search("   ", registry=registry) == []


def test_punctuation_in_query_does_not_crash(registry):
    for q in ['where do we retry failed syncs?', 'RetryHandler.ExecuteAsync(', '"retry" AND (sync) OR NOT x:y', "it's a 'test'", "***"]:
        search(q, registry=registry)   # must not raise


def test_limit_is_respected(registry):
    assert len(search("retry", limit=2, registry=registry)) <= 2


def test_result_has_location_and_snippet(registry):
    r = search("RetryHandler", registry=registry)[0]
    assert r.path == "RetryHandler.cs" and r.start_line == 1 and r.end_line >= 1
    assert "class RetryHandler" in r.snippet

# ---- class summaries and interfaces are context, not results ----

def _big_class(name: str) -> str:
    fields = "\n".join(f"    private int f{i};" for i in range(60))
    return (
        f"public class {name}\n{{\n{fields}\n\n"
        f"    public void Create() {{ /* build order */ }}\n\n"
        f"    public void Cancel() {{ /* cancel order */ }}\n}}\n"
    )


@pytest.fixture
def ctx_registry(tmp_path):
    d = make_repo(tmp_path, "repoC", {
        "OrderService.cs": _big_class("OrderService"),
        "IOrderStore.cs": "public interface IOrderStore { void Save(); }\n",
    })
    reg = {"C": RepoConfig("C", d)}
    indexer.index_repo("C", reg, progress=lambda s: None)
    return reg


def test_summaries_and_interfaces_are_not_results_by_default(ctx_registry):
    res = search("order", limit=20, registry=ctx_registry)
    assert res
    assert not any(r.kind.endswith("_summary") or r.kind == "interface" for r in res)


def test_method_hit_carries_its_class_summary(ctx_registry):
    res = search("order", limit=20, registry=ctx_registry)
    create = next(r for r in res if r.symbol == "OrderService.Create")
    assert "class OrderService" in create.context and "{ ... }" in create.context


def test_naming_the_class_or_interface_still_returns_it(ctx_registry):
    assert any(r.symbol == "OrderService" for r in search("OrderService", limit=20, registry=ctx_registry))
    assert any(r.symbol == "IOrderStore" for r in search("IOrderStore", limit=20, registry=ctx_registry))


def test_flags_restore_old_behavior(ctx_registry, monkeypatch):
    monkeypatch.setattr(config, "CONTEXT_ONLY_SUMMARIES", False)
    monkeypatch.setattr(config, "CONTEXT_ONLY_INTERFACES", False)
    res = search("order", limit=20, registry=ctx_registry)
    kinds = {r.kind for r in res}
    assert "class_summary" in kinds and "interface" in kinds
