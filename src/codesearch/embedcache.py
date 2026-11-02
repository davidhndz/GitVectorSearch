"""Content-addressed embedding cache: (model, exact text) -> vector.

Embedding is the slow part of every index rebuild (CPU-only Ollama). The text that gets embedded
is deterministic, so identical text under the same model never needs embedding twice: a forced
rebuild after a chunker change only pays for chunks whose text actually changed, and repeated
eval runs reuse the query vectors. The cache lives next to the index (git-ignored with it)."""
import hashlib
import logging
import sqlite3
from array import array
from contextlib import closing

from codesearch import config

log = logging.getLogger(__name__)


def _key(text: str) -> str:
    return hashlib.sha256(f"{config.EMBEDDING_MODEL}\0{text}".encode("utf-8")).hexdigest()


def _connect() -> sqlite3.Connection:
    path = config.EMBED_CACHE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, vec BLOB NOT NULL)")
    return con


def get_many(texts: list[str]) -> list[list[float] | None]:
    """One entry per text: the cached vector, or None. A broken cache just means all misses."""
    out: list[list[float] | None] = [None] * len(texts)
    if not texts:
        return out
    try:
        with closing(_connect()) as con:
            for i, t in enumerate(texts):
                row = con.execute("SELECT vec FROM cache WHERE key = ?", (_key(t),)).fetchone()
                if row:
                    v = array("f")
                    v.frombytes(row[0])
                    out[i] = v.tolist()
    except sqlite3.Error as e:
        log.warning("embedding cache unavailable (%s); embedding everything", e)
    return out


def put_many(texts: list[str], vectors: list[list[float]]) -> None:
    if not texts:
        return
    try:
        with closing(_connect()) as con, con:
            con.executemany(
                "INSERT OR REPLACE INTO cache (key, vec) VALUES (?, ?)",
                [(_key(t), array("f", v).tobytes()) for t, v in zip(texts, vectors)],
            )
    except sqlite3.Error as e:
        log.warning("could not write embedding cache (%s)", e)


def size() -> int:
    try:
        with closing(_connect()) as con:
            return con.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
    except sqlite3.Error:
        return 0
