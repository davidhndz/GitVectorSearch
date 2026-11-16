import time

import httpx
import ollama

from codesearch import embedcache
from codesearch.chunker import Chunk
from codesearch.config import (
    EMBED_BACKEND,
    EMBED_BATCH_SIZE,
    EMBED_MAX_RETRIES,
    EMBED_SERVER_URL,
    EMBED_NUM_CTX,
    EMBEDDING_MODEL,
    DOC_PREFIX,
    QUERY_PREFIX,
)


class EmbeddingError(RuntimeError):
    pass


def build_embed_text(chunk: Chunk) -> str:
    """What actually gets embedded: short header + code. No query prefix here."""
    context = f"context: {chunk.context}\n" if chunk.context else ""   # empty for every language that has not opted in
    return (
        f"repo: {chunk.repo}\n"
        f"path: {chunk.path}\n"
        f"symbol: {chunk.symbol}\n"
        f"language: {chunk.language}\n"
        f"{context}\n"
        f"{chunk.code}"
    )


def _request(texts: list[str]) -> list[list[float]]:
    if EMBED_BACKEND == "llama-server":
        # llama.cpp server, started with --embedding --pooling last (see config.py)
        r = httpx.post(f"{EMBED_SERVER_URL}/v1/embeddings",
                       json={"model": EMBEDDING_MODEL, "input": texts}, timeout=300)
        r.raise_for_status()
        data = sorted(r.json()["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in data]
    resp = ollama.embed(
        model=EMBEDDING_MODEL,
        input=texts,
        options={"num_ctx": EMBED_NUM_CTX},
    )
    return resp["embeddings"]


def _embed(texts: list[str]) -> list[list[float]]:
    last_err = None
    for attempt in range(EMBED_MAX_RETRIES):
        try:
            vectors = _request(texts)
            if len(vectors) != len(texts):
                raise EmbeddingError(
                    f"Asked for {len(texts)} embeddings, got {len(vectors)}"
                )
            return vectors
        except Exception as e:
            last_err = e
            time.sleep(2 ** attempt)   # 1s, 2s, 4s
    raise EmbeddingError(
        f"Embedding failed after {EMBED_MAX_RETRIES} tries: {last_err}"
    )


def _embed_cached(texts: list[str]) -> list[list[float]]:
    """_embed, but only for texts the cache has not seen (see embedcache.py)."""
    vectors = embedcache.get_many(texts)
    missing = [i for i, v in enumerate(vectors) if v is None]
    if missing:
        fresh = _embed([texts[i] for i in missing])
        embedcache.put_many([texts[i] for i in missing], fresh)
        for i, v in zip(missing, fresh):
            vectors[i] = v
    return vectors  # type: ignore[return-value]


def embed_documents(texts: list[str]) -> list[list[float]]:
    """Embed in batches. The profile's document prefix (empty for Qwen3) is added here, so
    the stored embed_text stays the plain chunk text."""
    out: list[list[float]] = []
    for i in range(0, len(texts), EMBED_BATCH_SIZE):
        out.extend(_embed_cached([DOC_PREFIX + t for t in texts[i : i + EMBED_BATCH_SIZE]]))
    return out


def embed_query(query: str) -> list[float]:
    """Queries get the profile's query prefix. Check the exact format on the model card."""
    return _embed_cached([f"{QUERY_PREFIX}{query}"])[0]


def embedding_dim() -> int:
    return len(_embed(["dimension check"])[0])