import time

import ollama

from codesearch.chunker import Chunk
from codesearch.config import (
    EMBED_BATCH_SIZE,
    EMBED_MAX_RETRIES,
    EMBED_NUM_CTX,
    EMBEDDING_MODEL,
    QUERY_INSTRUCTION,
)


class EmbeddingError(RuntimeError):
    pass


def build_embed_text(chunk: Chunk) -> str:
    """What actually gets embedded: short header + code. No query prefix here."""
    return (
        f"repo: {chunk.repo}\n"
        f"path: {chunk.path}\n"
        f"symbol: {chunk.symbol}\n"
        f"language: {chunk.language}\n\n"
        f"{chunk.code}"
    )


def _embed(texts: list[str]) -> list[list[float]]:
    last_err = None
    for attempt in range(EMBED_MAX_RETRIES):
        try:
            resp = ollama.embed(
                model=EMBEDDING_MODEL,
                input=texts,
                options={"num_ctx": EMBED_NUM_CTX},
            )
            vectors = resp["embeddings"]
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


def embed_documents(texts: list[str]) -> list[list[float]]:
    """Embed in batches. Documents get NO instruction prefix."""
    out: list[list[float]] = []
    for i in range(0, len(texts), EMBED_BATCH_SIZE):
        out.extend(_embed(texts[i : i + EMBED_BATCH_SIZE]))
    return out


def embed_query(query: str) -> list[float]:
    """Queries get the instruction prefix. Check the exact format on the model card."""
    wrapped = f"Instruct: {QUERY_INSTRUCTION}\nQuery:{query}"
    return _embed([wrapped])[0]


def embedding_dim() -> int:
    return len(_embed(["dimension check"])[0])