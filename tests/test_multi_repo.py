import hashlib
import subprocess

import numpy as np
import pytest

from codesearch import config, indexer, store
from codesearch.registry import RepoConfig, UnknownRepoError, get_repo

DIM = 8


@pytest.fixture(autouse=True)
def fake_env(tmp_path, monkeypatch):
    """Throwaway database + fake embedder, so no Ollama is needed."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "LANCEDB_DIR", tmp_path / "data" / "lancedb")

    def fake_embed(texts):
        out = []
        for t in texts:
            seed = int(hashlib.md5(t.encode()).hexdigest()[:8], 16)
            v = np.random.default_rng(seed).normal(size=DIM)
            out.append((v / np.linalg.norm(v)).tolist())
        return out

    monkeypatch.setattr(indexer, "embed_documents", fake_embed)
    monkeypatch.setattr(indexer, "embedding_dim", lambda: DIM)


def git(repo_dir, *args):
    subprocess.run(["git", *args], cwd=repo_dir, check=True, capture_output=True)


def make_repo(root, name, files: dict[str, str]):
    d = root / name
    d.mkdir()
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@t")
    git(d, "config", "user.name", "t")
    for rel, content in files.items():
        f = d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    return d


@pytest.fixture
def two_repos(tmp_path):
    a = make_repo(tmp_path, "repoA", {
        "Same.cs": "class SameA { void Run() {} }\n",
        "OnlyA.cs": "class OnlyA { void Go() {} }\n",
    })
    b = make_repo(tmp_path, "repoB", {
        "Same.cs": "class SameB { void Run() {} }\n",   # same path as repo A on purpose
        "OnlyB.cs": "class OnlyB { void Go() {} }\n",
        "Extra.cs": "class Extra { void Go() {} }\n",
    })
    return {"A": RepoConfig("A", a), "B": RepoConfig("B", b)}


def index(name, registry):
    return indexer.index_repo(name, registry, progress=lambda s: None)


def snapshot(repo):
    t = store.open_table()
    return store.count_chunks(t, repo), store.get_file_hashes(t, repo)


def test_indexing_b_does_not_change_a(two_repos):
    index("A", two_repos)
    before = snapshot("A")
    index("B", two_repos)
    assert snapshot("A") == before
    assert store.count_chunks(store.open_table(), "B") > 0


def test_reindexing_b_after_edit_leaves_a_alone(two_repos):
    index("A", two_repos)
    index("B", two_repos)
    before_a = snapshot("A")

    (two_repos["B"].path / "OnlyB.cs").write_text("class OnlyB { void Go() {} void More() {} }\n")
    s = index("B", two_repos)

    assert s.files_reindexed == 1
    assert snapshot("A") == before_a


def test_deleting_a_file_in_b_only_affects_b(two_repos):
    index("A", two_repos)
    index("B", two_repos)
    before_a = snapshot("A")
    b_count_before = snapshot("B")[0]

    (two_repos["B"].path / "Extra.cs").unlink()
    git(two_repos["B"].path, "rm", "-q", "--cached", "Extra.cs")
    s = index("B", two_repos)

    assert s.files_deleted == 1
    assert snapshot("B")[0] < b_count_before
    assert "Extra.cs" not in snapshot("B")[1]
    assert snapshot("A") == before_a


def test_same_path_in_two_repos_stays_separate(two_repos):
    index("A", two_repos)
    index("B", two_repos)
    before_a = snapshot("A")

    # change Same.cs in B only, then delete it in B
    (two_repos["B"].path / "Same.cs").write_text("class SameB { void Changed() {} }\n")
    index("B", two_repos)
    assert snapshot("A") == before_a
    assert "Same.cs" in snapshot("A")[1]

    (two_repos["B"].path / "Same.cs").unlink()
    git(two_repos["B"].path, "rm", "-q", "--cached", "Same.cs")
    index("B", two_repos)
    assert snapshot("A") == before_a        # A's Same.cs survived
    assert "Same.cs" not in snapshot("B")[1]


def test_second_run_reembeds_nothing(two_repos):
    index("A", two_repos)
    s = index("A", two_repos)
    assert s.files_reindexed == 0 and s.chunks_written == 0


def test_unknown_repo_lists_known_repos(two_repos):
    with pytest.raises(UnknownRepoError) as e:
        get_repo("nope", two_repos)
    assert "A" in str(e.value) and "B" in str(e.value)
    with pytest.raises(UnknownRepoError):
        index("nope", two_repos)