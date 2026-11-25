import hashlib
import logging
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field

from codesearch import store
from codesearch.chunker import chunk_file
from codesearch.config import EMBEDDING_MODEL
from codesearch.embed import EmbeddingError, build_embed_text, embed_documents, embedding_dim
from codesearch.files import collect_files
from codesearch.registry import get_repo

log = logging.getLogger(__name__)

FLUSH_ROWS = 200   # write to the database every ~200 chunks


@dataclass
class IndexSummary:
    repo: str
    files_scanned: int = 0
    files_reindexed: int = 0
    files_deleted: int = 0
    chunks_written: int = 0
    languages: Counter = field(default_factory=Counter)
    failed: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def __str__(self) -> str:
        langs = ", ".join(f"{k} {v}" for k, v in self.languages.most_common()) or "-"
        s = (
            f"{self.repo}: scanned {self.files_scanned} files, "
            f"re-indexed {self.files_reindexed}, removed {self.files_deleted}, "
            f"wrote {self.chunks_written} chunks in {self.seconds:.1f}s\n"
            f"  chunk languages: {langs}"
        )
        if self.failed:
            s += f"\n  FAILED ({len(self.failed)}): " + ", ".join(self.failed)
        return s


def _commit_sha(repo_path) -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_path,
            capture_output=True, check=True, text=True,
        ).stdout.strip()
    except Exception:
        return "unknown"


def index_repo(repo_name: str, registry=None, progress=print, force: bool = False) -> IndexSummary:
    """force=True re-chunks and re-embeds every file even if its hash is unchanged
    (needed after a chunker change).

    A changed file keeps its old chunks until its new chunks are embedded and stored, so a failed or
    interrupted run never leaves a file unsearchable (see store.replace_files)."""
    t0 = time.time()
    repo = get_repo(repo_name, registry)
    summary = IndexSummary(repo.name)

    # 1. hash every candidate file
    hashes: dict[str, str] = {}
    for rel in collect_files(repo):
        p = rel.as_posix()
        try:
            hashes[p] = hashlib.sha256((repo.path / p).read_bytes()).hexdigest()
        except OSError as e:
            log.warning("cannot read %s: %s", p, e)
            summary.failed.append(p)
    summary.files_scanned = len(hashes)

    # 2. open the store (first run records the model + dimension)
    meta = store.read_global_meta()
    dim = meta["embedding_dim"] if meta else embedding_dim()
    table = store.open_table(EMBEDDING_MODEL, dim)

    # 3. what changed? (this repo only)
    old = store.get_file_hashes(table, repo.name)
    deleted = sorted(set(old) - set(hashes))
    changed = sorted(p for p in hashes if p in old and (force or old[p] != hashes[p]))
    new = sorted(p for p in hashes if p not in old)
    todo = new + changed
    summary.files_deleted = len(deleted)

    # 4. files that no longer exist can go now; a changed file keeps its old chunks until step 5 replaces them
    store.delete_by_path(table, repo.name, deleted)

    # 5. chunk + embed (nothing is written yet), then swap the file's chunks in batches
    commit = _commit_sha(repo.path)
    pending: list[dict] = []
    pending_paths: list[str] = []

    def flush() -> None:
        nonlocal pending, pending_paths
        store.replace_files(table, repo.name, pending_paths, pending)
        pending, pending_paths = [], []

    try:
        for i, p in enumerate(todo, 1):
            try:
                text = (repo.path / p).read_bytes().decode("utf-8-sig", errors="replace")
                chunks = chunk_file(repo.name, p, text)
                texts = [build_embed_text(c) for c in chunks]
                vectors = embed_documents(texts) if chunks else []
            except (OSError, EmbeddingError) as e:
                log.error("skipping %s (its previous chunks, if any, are kept): %s", p, e)
                summary.failed.append(p)
                continue

            pending_paths.append(p)       # with no chunks this removes whatever the file had before
            for c, t, v in zip(chunks, texts, vectors):
                pending.append(store.make_row(c, t, v, hashes[p], commit))
            if chunks:
                summary.files_reindexed += 1
                summary.chunks_written += len(chunks)
                summary.languages.update(c.language for c in chunks)

            if len(pending) >= FLUSH_ROWS:
                flush()
            if i % 10 == 0 or i == len(todo):
                progress(f"  [{i}/{len(todo)}] {p}")
    finally:
        flush()

    # 6. keyword index + repo metadata
    if (todo or deleted) and store.count_chunks(table) > 0:
        store.build_fts_index(table)
    store.write_repo_meta(
        repo.name, str(repo.path), commit, len(hashes), store.count_chunks(table, repo.name)
    )

    summary.seconds = time.time() - t0
    return summary


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.WARNING)
    print(index_repo(sys.argv[1]))