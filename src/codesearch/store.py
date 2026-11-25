import json
from datetime import datetime, timezone
from pathlib import Path

import lancedb
import pyarrow as pa
from lancedb.index import FTS

from codesearch import config
from codesearch.tokens import build_fts_text


class ModelMismatchError(RuntimeError):
    pass


# ---------- helpers ----------

def _q(s: str) -> str:
    """Escape a string for use inside a single-quoted SQL literal."""
    return "'" + s.replace("'", "''") + "'"


def _where(repo: str | None = None, language: str | None = None, extra: str | None = None):
    parts = []
    if repo:
        parts.append(f"repo = {_q(repo)}")
    if language:
        parts.append(f"language = {_q(language)}")
    if extra:
        parts.append(extra)
    return " AND ".join(parts) if parts else None


def _schema(dim: int) -> pa.Schema:
    return pa.schema([
        pa.field("id", pa.string()),
        pa.field("repo", pa.string()),
        pa.field("path", pa.string()),
        pa.field("language", pa.string()),
        pa.field("symbol", pa.string()),
        pa.field("kind", pa.string()),
        pa.field("start_line", pa.int32()),
        pa.field("end_line", pa.int32()),
        pa.field("code", pa.string()),
        pa.field("embed_text", pa.string()),
        pa.field("fts_text", pa.string()),
        pa.field("file_hash", pa.string()),
        pa.field("commit_sha", pa.string()),
        pa.field("vector", pa.list_(pa.float32(), dim)),
    ])


def make_row(chunk, embed_text: str, vector: list[float], file_hash: str, commit_sha: str) -> dict:
    return {
        "id": f"{chunk.repo}:{chunk.path}:{chunk.start_line}",
        "repo": chunk.repo,
        "path": chunk.path,
        "language": chunk.language,
        "symbol": chunk.symbol,
        "kind": chunk.kind,
        "start_line": chunk.start_line,
        "end_line": chunk.end_line,
        "code": chunk.code,
        "embed_text": embed_text,
        "fts_text": build_fts_text(chunk.symbol, chunk.path, chunk.code),
        "file_hash": file_hash,
        "commit_sha": commit_sha,
        "vector": vector,
    }


# ---------- metadata (small JSON files, no extra tables) ----------

def _meta_dir() -> Path:
    d = Path(config.DATA_DIR) / "meta"
    (d / "repos").mkdir(parents=True, exist_ok=True)
    return d


def write_global_meta(model: str, dim: int) -> None:
    (_meta_dir() / "global.json").write_text(
        json.dumps({"embedding_model": model, "embedding_dim": dim}, indent=2)
    )


def read_global_meta() -> dict | None:
    f = _meta_dir() / "global.json"
    return json.loads(f.read_text()) if f.exists() else None


def write_repo_meta(repo: str, path: str, commit_sha: str, file_count: int, chunk_count: int) -> None:
    meta = {
        "repo": repo,
        "path": path,
        "commit_sha": commit_sha,
        "indexed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "file_count": file_count,
        "chunk_count": chunk_count,
    }
    (_meta_dir() / "repos" / f"{repo}.json").write_text(json.dumps(meta, indent=2))


def read_repo_meta(repo: str) -> dict | None:
    f = _meta_dir() / "repos" / f"{repo}.json"
    return json.loads(f.read_text()) if f.exists() else None


def list_repos_meta() -> list[dict]:
    return [json.loads(f.read_text()) for f in sorted((_meta_dir() / "repos").glob("*.json"))]


# ---------- table ----------

def _db():
    Path(config.LANCEDB_DIR).mkdir(parents=True, exist_ok=True)
    return lancedb.connect(str(config.LANCEDB_DIR))


def open_table(model: str | None = None, dim: int | None = None):
    """Open (or create) the chunks table.

    Pass model and dim when indexing. The first call records them; later calls
    refuse to continue if the model or dimension differs from what is stored.
    Searching can call open_table() with no arguments.
    """
    meta = read_global_meta()
    if model is not None:
        if meta is None:
            if dim is None:
                raise ValueError("dim is required the first time the store is created")
            write_global_meta(model, dim)
            meta = read_global_meta()
        elif meta["embedding_model"] != model or (dim is not None and meta["embedding_dim"] != dim):
            raise ModelMismatchError(
                f"Index was built with {meta['embedding_model']} (dim {meta['embedding_dim']}) "
                f"but config says {model} (dim {dim}). Delete the data/ folder and re-index every repo."
            )
    if meta is None:
        raise RuntimeError("Nothing indexed yet. Run: codesearch index <repo>")

    db = _db()
    try:
        table = db.open_table(config.TABLE_NAME)
    except ValueError:   # table does not exist yet
        return db.create_table(config.TABLE_NAME, schema=_schema(meta["embedding_dim"]))
    if model is not None:
        _ensure_fts_text(table)
    return table


def _ensure_fts_text(table, batch: int = 500) -> None:
    """Older tables have no fts_text column. Add it and fill it from the stored
    symbol/path/code. Vectors are untouched, so nothing is re-embedded."""
    if "fts_text" in table.schema.names:
        return
    table.add_columns({"fts_text": "cast('' as string)"})
    rows = table.search().select(["id", "symbol", "path", "code"]).limit(table.count_rows()).to_list()
    for i in range(0, len(rows), batch):
        part = [
            {"id": r["id"], "fts_text": build_fts_text(r["symbol"], r["path"], r["code"])}
            for r in rows[i : i + batch]
        ]
        table.merge_insert("id").when_matched_update_all().execute(part)
    if rows:
        build_fts_index(table)


# ---------- writes (all take a repo) ----------

def upsert_chunks(table, rows: list[dict]) -> None:
    if not rows:
        return
    unique = {r["id"]: r for r in rows}   # last one wins if ids repeat
    (
        table.merge_insert("id")
        .when_matched_update_all()
        .when_not_matched_insert_all()
        .execute(list(unique.values()))
    )


def delete_by_path(table, repo: str, paths: list[str]) -> None:
    if not paths:
        return
    in_list = ", ".join(_q(p) for p in paths)
    table.delete(f"repo = {_q(repo)} AND path IN ({in_list})")


_BATCH = 200   # values per IN (...) list


def delete_ids(table, ids) -> None:
    ids = sorted(ids)
    for i in range(0, len(ids), _BATCH):
        table.delete(f"id IN ({', '.join(_q(x) for x in ids[i:i + _BATCH])})")


def replace_files(table, repo: str, paths: list[str], rows: list[dict]) -> None:
    """Swap the stored chunks of `paths` for `rows` without ever leaving a file empty: the new rows are
    written first (rows with the same id are overwritten) and only the old rows that the new set does not
    contain are removed afterwards. A crash in between leaves old and new rows side by side, which
    get_file_hashes reports as a mismatch so the next run redoes the file. `rows` may be empty for a file
    that now has no chunks (its old rows are removed)."""
    if not paths and not rows:
        return
    existing: set[str] = set()
    for i in range(0, len(paths), _BATCH):
        in_list = ", ".join(_q(p) for p in paths[i:i + _BATCH])
        where = f"repo = {_q(repo)} AND path IN ({in_list})"
        n = table.count_rows(where)
        if n:
            existing.update(r["id"] for r in table.search().where(where).select(["id"]).limit(n).to_list())
    upsert_chunks(table, rows)
    delete_ids(table, existing - {r["id"] for r in rows})


def build_fts_index(table) -> None:
    """Keyword index over fts_text (symbol + path + code + split identifier words).

    Native FTS indexes one column only, so everything searchable is packed into
    fts_text. Stemming and stop words are off: they mangle code.
    """
    table.create_index(
        "fts_text",
        config=FTS(base_tokenizer="simple", lower_case=True, stem=False, remove_stop_words=False),
        replace=True,
    )


# ---------- reads (all take a repo, or an optional repo filter) ----------

MIXED_HASH = "<mixed>"


def get_file_hashes(table, repo: str) -> dict[str, str]:
    n = table.count_rows(f"repo = {_q(repo)}")
    if n == 0:
        return {}
    rows = (
        table.search()
        .where(f"repo = {_q(repo)}")
        .select(["path", "file_hash"])
        .limit(n)
        .to_list()
    )
    out: dict[str, str] = {}
    for r in rows:
        h = r["file_hash"]
        # old and new rows of one file side by side (a run was killed mid-swap): never equal to a real hash
        out[r["path"]] = h if out.get(r["path"], h) == h else MIXED_HASH
    return out


def get_summaries(table, repo: str, path: str) -> dict[str, str]:
    """Class-summary chunks of one file as {symbol: code} (used as context for method hits)."""
    rows = (
        table.search()
        .where(f"repo = {_q(repo)} AND path = {_q(path)} AND kind LIKE '%{config.SUMMARY_KIND_SUFFIX}'")
        .select(["symbol", "code"])
        .limit(200)
        .to_list()
    )
    return {r["symbol"]: r["code"] for r in rows}


def file_hash_of(table, repo: str, path: str) -> str | None:
    """Hash the indexer recorded for one file, or None if the file is not in the index."""
    rows = (
        table.search().where(f"repo = {_q(repo)} AND path = {_q(path)}")
        .select(["file_hash"]).limit(1).to_list()
    )
    return rows[0]["file_hash"] if rows else None


def file_outline(table, repo: str, path: str) -> list[dict]:
    """Every chunk of one file as {symbol, kind, start_line, end_line}, in file order."""
    rows = (
        table.search().where(f"repo = {_q(repo)} AND path = {_q(path)}")
        .select(["symbol", "kind", "start_line", "end_line"]).limit(5000).to_list()
    )
    return sorted(rows, key=lambda r: (r["start_line"], r["end_line"]))


def language_counts(table, repo: str) -> dict[str, int]:
    """Chunks per language for one repo (what a language filter can match)."""
    n = table.count_rows(f"repo = {_q(repo)}")
    if n == 0:
        return {}
    rows = table.search().where(f"repo = {_q(repo)}").select(["language"]).limit(n).to_list()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["language"]] = counts.get(r["language"], 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def chunk_keys(table) -> list[dict]:
    """repo/path/symbol/kind of every chunk (no code, no vectors): enough to ask what search
    could ever return."""
    return (
        table.search().select(["repo", "path", "symbol", "kind", "start_line", "end_line"])
        .limit(table.count_rows()).to_list()
    )


def count_chunks(table, repo: str | None = None) -> int:
    return table.count_rows(_where(repo=repo))


_RESULT_COLS = ["id", "repo", "path", "language", "symbol", "kind", "start_line", "end_line", "code"]


def vector_search(table, vector: list[float], limit: int, repo=None, language=None) -> list[dict]:
    q = table.search(vector).metric("cosine")
    w = _where(repo, language)
    if w:
        q = q.where(w, prefilter=True)
    # "_distance" is requested explicitly so LanceDB doesn't print a deprecation warning
    return q.select(_RESULT_COLS + ["_distance"]).limit(limit).to_list()


def keyword_search(table, text: str, limit: int, repo=None, language=None) -> list[dict]:
    q = table.search(text, query_type="fts")
    w = _where(repo, language)
    if w:
        q = q.where(w, prefilter=True)
    return q.select(_RESULT_COLS + ["_score"]).limit(limit).to_list()