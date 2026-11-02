from codesearch import config, embed, embedcache


def test_round_trip_and_miss():
    embedcache.put_many(["a"], [[0.5, -1.0, 2.0]])
    assert embedcache.get_many(["a", "b"]) == [[0.5, -1.0, 2.0], None]
    assert embedcache.size() == 1


def test_key_includes_the_model(monkeypatch):
    embedcache.put_many(["a"], [[1.0]])
    monkeypatch.setattr(config, "EMBEDDING_MODEL", "some-other-model")
    assert embedcache.get_many(["a"]) == [None]


def test_embed_only_calls_the_model_for_uncached_texts(monkeypatch):
    calls = []

    def fake(texts):
        calls.append(list(texts))
        return [[float(len(t))] for t in texts]

    monkeypatch.setattr(embed, "_embed", fake)
    monkeypatch.setattr(embed, "DOC_PREFIX", "")
    assert embed.embed_documents(["aa", "b"]) == [[2.0], [1.0]]
    assert embed.embed_documents(["b", "ccc", "aa"]) == [[1.0], [3.0], [2.0]]   # order kept
    assert calls == [["aa", "b"], ["ccc"]]                                       # only the new one


def test_queries_are_cached_too(monkeypatch):
    calls = []
    monkeypatch.setattr(embed, "_embed", lambda t: (calls.append(t), [[1.0]] * len(t))[1])
    monkeypatch.setattr(embed, "QUERY_PREFIX", "Q:")
    embed.embed_query("hello")
    embed.embed_query("hello")
    assert calls == [["Q:hello"]]


def test_unwritable_cache_falls_back_to_embedding(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "EMBED_CACHE_PATH", tmp_path)   # a directory, not a db file
    monkeypatch.setattr(embed, "_embed", lambda t: [[7.0]] * len(t))
    monkeypatch.setattr(embed, "DOC_PREFIX", "")
    assert embed.embed_documents(["x"]) == [[7.0]]
