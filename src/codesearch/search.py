import logging
import re
from dataclasses import dataclass

from codesearch import config, store
from codesearch.config import CANDIDATE_MULTIPLIER, DEFAULT_LIMIT, RRF_K, SNIPPET_LINES
from codesearch.embed import embed_query
from codesearch.registry import get_repo

log = logging.getLogger(__name__)

# Filler words dropped from the KEYWORD query only (the vector side understands them).
_STOP = {
    "a", "an", "the", "is", "are", "was", "were", "be", "do", "does", "did", "we", "i",
    "you", "it", "of", "in", "on", "at", "to", "for", "and", "or", "how", "what", "where",
    "when", "why", "which", "who", "this", "that", "with", "our", "my", "can", "show", "me",
}


@dataclass
class Result:
    repo: str
    path: str
    symbol: str
    kind: str
    language: str
    start_line: int
    end_line: int
    score: float
    snippet: str
    context: str = ""     # the enclosing class summary, for method hits


def _keyword_query(query: str) -> str:
    """Strip punctuation (which can break full-text query syntax) and filler words."""
    words = re.findall(r"[A-Za-z0-9_]+", query)
    kept = [w for w in words if w.lower() not in _STOP]
    return " ".join(kept or words)


def rrf_merge(rank_lists: list[list[dict]], k: int = RRF_K) -> list[tuple[dict, float]]:
    """Reciprocal Rank Fusion: each list gives a row 1/(k + rank). Rows found by
    both lists add up, so they float to the top."""
    scores: dict[str, float] = {}
    rows: dict[str, dict] = {}
    for hits in rank_lists:
        for rank, row in enumerate(hits, start=1):
            scores[row["id"]] = scores.get(row["id"], 0.0) + 1.0 / (k + rank)
            rows.setdefault(row["id"], row)
    ordered = sorted(scores, key=lambda i: scores[i], reverse=True)
    return [(rows[i], scores[i]) for i in ordered]


def _is_context(row: dict) -> bool:
    """Class summaries and interfaces: useful background, rarely the answer."""
    if row["kind"].endswith(config.SUMMARY_KIND_SUFFIX):
        return config.CONTEXT_ONLY_SUMMARIES
    return row["kind"] == "interface" and config.CONTEXT_ONLY_INTERFACES


def _named_in_query(row: dict, query: str) -> bool:
    """Asking for a class or interface by name still returns it."""
    words = {w.lower() for w in re.findall(r"[A-Za-z0-9_]+", query)}
    name = row["symbol"].rsplit(".", 1)[-1].lower()
    return len(name) > 2 and name in words


def search(
    query: str,
    repo: str | None = None,
    language: str | None = None,
    limit: int = DEFAULT_LIMIT,
    *,
    registry=None,
) -> list[Result]:
    if repo is not None:
        get_repo(repo, registry)          # raises UnknownRepoError listing known repos
    if not query.strip():
        return []

    table = store.open_table()
    n = limit * CANDIDATE_MULTIPLIER

    vector_hits = store.vector_search(table, embed_query(query), n, repo, language)

    keyword_hits: list[dict] = []
    kw = _keyword_query(query)
    if kw:
        try:
            keyword_hits = store.keyword_search(table, kw, n, repo, language)
        except Exception as e:            # keep working on vectors alone
            log.warning("keyword search failed (%s); using vector results only", e)

    merged = [
        (r, sc) for r, sc in rrf_merge([vector_hits, keyword_hits])
        if not _is_context(r) or _named_in_query(r, query)
    ][:limit]

    summaries: dict[tuple[str, str], dict[str, str]] = {}
    for r, _ in merged:
        if not _is_context(r) and "." in r["symbol"] and (r["repo"], r["path"]) not in summaries:
            summaries[(r["repo"], r["path"])] = store.get_summaries(table, r["repo"], r["path"])

    return [
        Result(
            repo=r["repo"],
            path=r["path"],
            symbol=r["symbol"],
            kind=r["kind"],
            language=r["language"],
            start_line=r["start_line"],
            end_line=r["end_line"],
            score=score,
            snippet="\n".join(r["code"].split("\n")[:SNIPPET_LINES]),
            context=summaries.get((r["repo"], r["path"]), {}).get(r["symbol"].rsplit(".", 1)[0], ""),
        )
        for r, score in merged
    ]


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--repo")
    ap.add_argument("--language")
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    a = ap.parse_args()

    results = search(a.query, a.repo, a.language, a.limit)
    if not results:
        print("No results.")
    for r in results:
        print(f"\n{r.repo}:{r.path}:{r.start_line}-{r.end_line}  {r.symbol or '(file)'}  ({r.score:.4f})")
        print("    " + r.snippet.replace("\n", "\n    "))