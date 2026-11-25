import logging
import re
from dataclasses import dataclass
from typing import Sequence

from codesearch import config, store
from codesearch.config import (
    CANDIDATE_MULTIPLIER,
    DEFAULT_LIMIT,
    MAX_ALTERNATIVES,
    MAX_HYPOTHETICAL_CHARS,
    MAX_IDENTIFIERS,
    RRF_K,
)
from codesearch.embed import embed_query
from codesearch.registry import get_repo
from codesearch.tokens import identifier_words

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
    code: str = ""        # the whole chunk (snippet is only its first lines); the MCP server shows it for the top hit


@dataclass(frozen=True)
class Ranking:
    """How candidate lists are weighted and merged.

    Defaults come from the weight sweep in evals/results/boost_sweep.csv (scripts/experiments/boost_eval.py):
    keyword lists at half weight and test-folder chunks at half weight both beat 1.0 on the
    tuning and holdout synthetic sets and on the human set. Ranking(keyword_weight=1.0,
    test_weight=1.0) is the earlier, unweighted search that older saved runs measured.

    Category weights multiply a row's fused score. 0 hides the category unless the query
    names the row (asking for a class or interface by name still returns it). None means
    "decided by config.CONTEXT_ONLY_*" for summaries and interfaces, which stay hidden: at
    full weight they cost 0.05-0.09 MRR, and at 0.5 or less they never reach the top 20 anyway.
    """
    vector_weight: float = 1.0       # the dense (meaning) lists
    keyword_weight: float = 0.5      # the BM25 lists
    rewrite_weight: float = 1.0      # extra weight for lists made from alternatives/identifiers/hypothetical code
    symbol_weight: float = 0.0       # extra list: candidates ranked by query words found in symbol + file name
    summary_weight: float | None = None
    interface_weight: float | None = None
    test_weight: float = 0.5         # chunks under test folders / Test*.cs files
    file_weight: float = 1.0         # unstructured chunks: json, yaml, md, non-C# files

    def category_weight(self, category: str) -> float:
        if category == "summary":
            w, hidden = self.summary_weight, config.CONTEXT_ONLY_SUMMARIES
        elif category == "interface":
            w, hidden = self.interface_weight, config.CONTEXT_ONLY_INTERFACES
        else:
            return {"test": self.test_weight, "file": self.file_weight}.get(category, 1.0)
        return w if w is not None else (0.0 if hidden else 1.0)


def _keyword_query(query: str) -> str:
    """Strip punctuation (which can break full-text query syntax) and filler words."""
    words = re.findall(r"[A-Za-z0-9_]+", query)
    kept = [w for w in words if w.lower() not in _STOP]
    return " ".join(kept or words)


def rrf_merge(rank_lists: list[list[dict]], k: int = RRF_K,
              weights: Sequence[float] | None = None) -> list[tuple[dict, float]]:
    """Reciprocal Rank Fusion: each list gives a row weight/(k + rank). Rows found by
    several lists add up, so they float to the top."""
    scores: dict[str, float] = {}
    rows: dict[str, dict] = {}
    for n, hits in enumerate(rank_lists):
        w = 1.0 if weights is None else weights[n]
        if w <= 0:
            continue
        for rank, row in enumerate(hits, start=1):
            scores[row["id"]] = scores.get(row["id"], 0.0) + w / (k + rank)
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


_TEST_DIR = re.compile(r"(?i)tests?|testfunctions?|__tests__|specs?|conftest|e2e|cypress|__mocks__")
_TEST_PREFIX = re.compile(r"Test[A-Z]|test_")          # TestFoo.cs, test_foo.py
_TEST_SUFFIX = re.compile(r"Tests?$|_tests?$|\.(?:test|spec)s?$")   # FooTests.cs, foo_test.py, foo.test.ts, foo.spec.tsx


def _is_test_path(path: str) -> bool:
    parts = path.split("/")
    segments = parts[:-1] + [parts[-1].rsplit(".", 1)[0]]
    return any(_TEST_DIR.fullmatch(s) or _TEST_PREFIX.match(s) or _TEST_SUFFIX.search(s) for s in segments)


def category_of(row: dict) -> str:
    """summary | interface | test | file | code: the buckets Ranking can re-weight."""
    kind = row["kind"]
    if kind.endswith(config.SUMMARY_KIND_SUFFIX):
        return "summary"
    if kind == "interface":
        return "interface"
    if _is_test_path(row["path"]):
        return "test"
    return "file" if kind == "file" else "code"


def _plural(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _symbol_ranked(pool: list[dict], texts: list[str]) -> list[dict]:
    """Candidates whose symbol or file name shares words with the query, most shared first.
    Only a re-ordering of rows the other lists already found."""
    wanted = {_plural(w) for t in texts for w in identifier_words(t) if w not in _STOP and len(w) > 2}
    scored = []
    for row in pool:
        stem = row["path"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        have = {_plural(w) for w in identifier_words(f"{row['symbol']} {stem}")}
        if hits := len(wanted & have):
            scored.append((hits, row))
    scored.sort(key=lambda t: -t[0])          # stable: ties keep pool order
    return [row for _, row in scored]


def _identifier_query(names: Sequence[str]) -> str:
    """Guessed identifiers as keyword terms: each name whole, plus its split words."""
    words: list[str] = []
    for name in names:
        words.append(name)
        words += re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)
    return " ".join(words)


def _collapse_parts(table, scored: list[tuple[dict, float]]) -> list[tuple[dict, float]]:
    """A sub-chunk of a very long function ("_part") stands for the whole function: show the parent,
    keep the best score, and list each chunk once."""
    if not any(r["kind"].endswith(config.PART_KIND_SUFFIX) for r, _ in scored):
        return scored
    parents: dict[tuple, list[dict]] = {}
    out, seen = [], set()
    for row, score in scored:
        if row["kind"].endswith(config.PART_KIND_SUFFIX):
            key = (row["repo"], row["path"], row["symbol"])
            if key not in parents:
                parents[key] = store.get_parents(table, *key)
            row = next((p for p in parents[key] if p["start_line"] <= row["start_line"] <= p["end_line"]), row)
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        out.append((row, score))
    return out


def search(
    query: str,
    repo: str | None = None,
    language: str | None = None,
    limit: int = DEFAULT_LIMIT,
    *,
    alternatives: Sequence[str] = (),
    identifiers: Sequence[str] = (),
    hypothetical_code: str = "",
    ranking: Ranking | None = None,
    registry=None,
) -> list[Result]:
    """Hybrid search (vectors + keywords, merged by RRF).

    The extra arguments are for a caller that can rewrite the question (an agent):
      alternatives       rewordings in the words code uses; each searched by meaning and by keyword
      identifiers        guessed method/class/table names; searched by keyword
      hypothetical_code  a short invented snippet of what the answer might look like; searched by meaning
    Every list is merged with the original question's lists (see Ranking for the weights).
    """
    if repo is not None:
        get_repo(repo, registry)          # raises UnknownRepoError listing known repos
    if not query.strip():
        return []
    ranking = ranking or Ranking()

    alternatives = [a for a in alternatives if a.strip()][:MAX_ALTERNATIVES]
    identifiers = [i for i in identifiers if i.strip()][:MAX_IDENTIFIERS]
    hypothetical_code = hypothetical_code.strip()[:MAX_HYPOTHETICAL_CHARS]

    table = store.open_table()
    n = limit * CANDIDATE_MULTIPLIER
    rw = ranking.rewrite_weight

    lists: list[list[dict]] = []
    weights: list[float] = []

    def add(rows: list[dict], weight: float) -> None:
        lists.append(rows)
        weights.append(weight)

    def keywords(text: str) -> list[dict]:
        kw = _keyword_query(text)
        if not kw:
            return []
        try:
            return store.keyword_search(table, kw, n, repo, language)
        except Exception as e:            # keep working on vectors alone
            log.warning("keyword search failed (%s); using the other lists only", e)
            return []

    add(store.vector_search(table, embed_query(query), n, repo, language), ranking.vector_weight)
    add(keywords(query), ranking.keyword_weight)
    for alt in alternatives:
        add(store.vector_search(table, embed_query(alt), n, repo, language), ranking.vector_weight * rw)
        add(keywords(alt), ranking.keyword_weight * rw)
    if identifiers:
        add(keywords(_identifier_query(identifiers)), ranking.keyword_weight * rw)
    if hypothetical_code:
        add(store.vector_search(table, embed_query(hypothetical_code), n, repo, language),
            ranking.vector_weight * rw)

    names = [query, *alternatives, " ".join(identifiers)]    # what counts as "naming" a class
    if ranking.symbol_weight > 0:
        pool = list({r["id"]: r for hits in lists for r in hits}.values())
        add(_symbol_ranked(pool, names), ranking.symbol_weight)

    scored: list[tuple[dict, float]] = []
    for row, score in rrf_merge(lists, weights=weights):
        w = ranking.category_weight(category_of(row))
        if w <= 0:
            if not any(_named_in_query(row, q) for q in names):
                continue
            w = 1.0
        scored.append((row, score * w))
    scored.sort(key=lambda t: -t[1])
    merged = _collapse_parts(table, scored)[:limit]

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
            snippet="\n".join(r["code"].split("\n")[:config.SNIPPET_LINES]),
            context=summaries.get((r["repo"], r["path"]), {}).get(r["symbol"].rsplit(".", 1)[0], ""),
            code=r["code"],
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
