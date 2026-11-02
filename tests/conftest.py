import pytest

from codesearch import config


@pytest.fixture(autouse=True)
def isolated_embed_cache(tmp_path, monkeypatch):
    """Tests must never read or write the real embedding cache next to the live index."""
    monkeypatch.setattr(config, "EMBED_CACHE_PATH", tmp_path / "embed_cache.sqlite")
