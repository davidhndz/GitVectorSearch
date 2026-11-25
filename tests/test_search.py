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


# ---- weighted fusion ----

def test_rrf_weights_scale_lists_and_zero_ignores_them():
    a, b, c = {"id": "a"}, {"id": "b"}, {"id": "c"}
    assert [r["id"] for r, _ in rrf_merge([[a, b], [c]], weights=[1, 5])][0] == "c"
    assert [r["id"] for r, _ in rrf_merge([[a, b], [c]], weights=[1, 0])] == ["a", "b"]
    assert rrf_merge([[a], [b]]) == rrf_merge([[a], [b]], weights=[1, 1])


def test_default_ranking_changes_nothing(registry):
    from codesearch.search import Ranking
    assert search("retry", registry=registry) == search("retry", ranking=Ranking(), registry=registry)


def test_adopted_defaults_and_legacy_ranking():
    from dataclasses import asdict
    from codesearch.search import Ranking
    d = Ranking()
    assert (d.keyword_weight, d.test_weight, d.vector_weight, d.symbol_weight) == (0.5, 0.5, 1.0, 0.0)
    assert d.category_weight("summary") == 0.0 and d.category_weight("interface") == 0.0   # still hidden
    assert asdict(Ranking(keyword_weight=1.0, test_weight=1.0))["keyword_weight"] == 1.0


def test_run_metadata_records_ranking_defaults():
    from codesearch import evaluate
    assert evaluate.run_metadata()["settings"]["ranking_defaults"]["keyword_weight"] == 0.5


def test_summary_weight_shows_summaries_and_zero_hides_them(ctx_registry):
    from codesearch.search import Ranking
    shown = search("order", limit=20, ranking=Ranking(summary_weight=1.0), registry=ctx_registry)
    assert "class_summary" in {r.kind for r in shown}
    hidden = search("order", limit=20, ranking=Ranking(summary_weight=0.0), registry=ctx_registry)
    assert "class_summary" not in {r.kind for r in hidden}
    assert any(r.symbol == "OrderService" for r in search(          # naming still wins
        "OrderService", limit=20, ranking=Ranking(summary_weight=0.0), registry=ctx_registry))


def test_lower_summary_weight_moves_summary_down(ctx_registry):
    from codesearch.search import Ranking
    def pos(w):
        res = search("order", limit=20, ranking=Ranking(summary_weight=w), registry=ctx_registry)
        return [r.kind for r in res].index("class_summary")
    assert pos(0.05) >= pos(1.0)


# ---- test-path and file weights ----

@pytest.mark.parametrize("path,expected", [
    ("MES Post/Functions/TestFunctions/X.cs", True),
    ("tests/foo.cs", True),
    ("src/UserTests.cs", True),
    ("src/TestItemBuilder.cs", True),
    ("src/Latest.cs", False),
    ("src/Contest.cs", False),
    ("src/Attestation.cs", False),
    ("src/Orders/OrderService.cs", False),
    ("tests/test_search.py", True),
    ("pkg/test_utils.py", True),
    ("pkg/utils_test.py", True),
    ("pkg/conftest.py", True),
    ("pkg/latest_utils.py", False),
    ("pkg/contest.py", False),
])
def test_test_path_detection(path, expected):
    assert search_mod._is_test_path(path) is expected


def test_category_of():
    row = lambda kind, path="a/B.cs": {"kind": kind, "path": path}
    assert search_mod.category_of(row("class_summary")) == "summary"
    assert search_mod.category_of(row("interface")) == "interface"
    assert search_mod.category_of(row("method", "x/TestFunctions/T.cs")) == "test"
    assert search_mod.category_of(row("file", "settings.json")) == "file"
    assert search_mod.category_of(row("method")) == "code"


def test_file_weight_zero_hides_unstructured_chunks(registry):
    from codesearch.search import Ranking
    assert any(r.kind == "file" for r in search("retry", limit=20, registry=registry))
    res = search("retry", limit=20, ranking=Ranking(file_weight=0.0), registry=registry)
    assert res and not any(r.kind == "file" for r in res)


# ---- symbol match list ----

def test_symbol_ranked_orders_by_shared_words():
    pool = [
        {"id": "1", "symbol": "BillingService.Charge", "path": "Billing.cs"},
        {"id": "2", "symbol": "RetryHandler.ExecuteAsync", "path": "RetryHandler.cs"},
        {"id": "3", "symbol": "InvoiceFormatter.Format", "path": "Invoice.cs"},
    ]
    ranked = search_mod._symbol_ranked(pool, ["how do we retry handlers?"])
    assert [r["id"] for r in ranked] == ["2"]          # plural "handlers" matches "Handler"
    assert search_mod._symbol_ranked(pool, ["the and of"]) == []


# ---- multi-query ----

def test_identifiers_pull_a_row_up_and_add_no_new_rows(registry):
    from codesearch.search import Ranking
    base = search("zzzz", limit=20, registry=registry)
    boosted = search("zzzz", limit=20, identifiers=["RetryHandler"],
                     ranking=Ranking(rewrite_weight=20), registry=registry)
    assert boosted[0].symbol == "RetryHandler"
    assert {(r.path, r.symbol) for r in boosted} == {(r.path, r.symbol) for r in base}


def test_extras_are_capped(registry, monkeypatch):
    calls = []
    monkeypatch.setattr(search_mod, "embed_query", lambda t: calls.append(t) or _fake_embed_one(t))
    search("retry", alternatives=[f"alt {i}" for i in range(20)], hypothetical_code="x" * 5000,
           registry=registry)
    assert len(calls) == 1 + config.MAX_ALTERNATIVES + 1
    assert max(len(c) for c in calls) <= config.MAX_HYPOTHETICAL_CHARS


def test_blank_alternatives_and_identifiers_are_ignored(registry):
    assert search("retry", alternatives=["", "  "], identifiers=[""], registry=registry) == \
        search("retry", registry=registry)


# ---- parts of very long functions stand for their parent ----

def _long_fn_repo_files() -> dict:
    steps = "".join(f"    # step {i}: combine the readings gathered for this stage\n    value_{i} = compute({i})\n    total += value_{i}\n\n" for i in range(60))
    return {"pipeline.py": "def pipeline(a, b):\n    total = 0\n\n" + steps + "    return total\n"}


@pytest.fixture
def parts_registry(tmp_path):
    d = make_repo(tmp_path, "repoP", _long_fn_repo_files())
    reg = {"P": RepoConfig("P", d)}
    indexer.index_repo("P", reg, progress=lambda s: None)
    return reg


def test_parts_are_indexed_but_results_show_the_whole_function(parts_registry):
    from codesearch import store
    table = store.open_table()
    kinds = {r["kind"] for r in table.to_arrow().to_pylist()}
    assert "function_part" in kinds
    res = search("compute value total step", limit=20, registry=parts_registry)
    assert res and not any(r.kind.endswith("_part") for r in res)
    pipeline = [r for r in res if r.symbol == "pipeline"]
    assert len(pipeline) == 1                                    # parts collapse into one parent result
    assert pipeline[0].start_line == 1 and "def pipeline" in pipeline[0].code


def test_part_ids_do_not_collide_with_the_parent(parts_registry):
    from codesearch import store
    ids = [r["id"] for r in store.open_table().to_arrow().to_pylist()]
    assert len(ids) == len(set(ids))


def test_outline_and_read_by_symbol_ignore_parts(parts_registry):
    from codesearch import store
    outline = store.file_outline(store.open_table(), "P", "pipeline.py")
    assert [r["kind"] for r in outline if r["symbol"] == "pipeline"] == ["function"]
