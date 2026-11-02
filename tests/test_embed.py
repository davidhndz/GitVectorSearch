import pytest

from codesearch import config, embed


@pytest.fixture
def captured(monkeypatch):
    seen = []
    monkeypatch.setattr(embed, "_embed", lambda texts: (seen.append(list(texts)), [[0.0]] * len(texts))[1])
    return seen


def test_qwen3_query_format_is_unchanged():
    p = config.PROFILES["qwen3"]
    assert p["query_prefix"] == f"Instruct: {config.QUERY_INSTRUCTION}\nQuery:"
    assert p["doc_prefix"] == ""


def test_jina_v2_code_is_symmetric_with_no_prefixes():
    p = config.PROFILES["jina-v2-code"]      # model card shows raw text, no instructions
    assert p["query_prefix"] == "" and p["doc_prefix"] == ""
    assert p["model"] == "ordis/jina-embeddings-v2-base-code"


def test_profiles_use_separate_data_folders():
    dirs = [p["data_dir"] for p in config.PROFILES.values()]
    assert len(set(dirs)) == len(dirs)


def test_documents_get_doc_prefix_and_queries_get_query_prefix(captured, monkeypatch):
    monkeypatch.setattr(embed, "DOC_PREFIX", "DOC:")
    monkeypatch.setattr(embed, "QUERY_PREFIX", "Q:")
    embed.embed_documents(["a", "b"])
    embed.embed_query("hello")
    assert captured == [["DOC:a", "DOC:b"], ["Q:hello"]]


def test_batches_keep_the_prefix(captured, monkeypatch):
    monkeypatch.setattr(embed, "DOC_PREFIX", "D:")
    monkeypatch.setattr(embed, "EMBED_BATCH_SIZE", 2)
    embed.embed_documents(["a", "b", "c"])
    assert captured == [["D:a", "D:b"], ["D:c"]]
