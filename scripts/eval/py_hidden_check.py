"""Rank of the chunk that CONTAINS each hidden definition (works before and after the chunker fix).

    python scripts/eval/py_hidden_check.py [TAG]

evals/questions/python/hidden.yaml holds 6 blind questions whose answers are defined inside a top-level
try/if block. Before the fix those definitions live in a mixed `module` chunk; after it they are
chunks of their own. For each question this prints the 1-based rank of the first result that covers
the definition's line ("covering") and the rank of a result carrying the exact label symbol
("strict", which cannot succeed before the fix).
Needs CODESEARCH_DATA_DIR=data-python CODESEARCH_REGISTRY=evals/registries/python.yaml.
"""
import sys
from pathlib import Path

from codesearch import evaluate
from codesearch.search import search

DEF_LINES = {  # question id -> [(path, line of the def)]  (from the writer's notes, verified)
    "ph001": [("boltons/cacheutils.py", 75), ("boltons/socketutils.py", 73)],
    "ph002": [("boltons/fileutils.py", 232)],
    "ph003": [("boltons/fileutils.py", 315)],
    "ph004": [("boltons/jsonutils.py", 238)],
    "ph005": [("boltons/urlutils.py", 835)],
    "ph006": [("boltons/urlutils.py", 825)],
}


def main():
    qs = evaluate.load_questions(Path("evals/questions/python/hidden.yaml"))
    cover_rr, strict_rr = [], []
    for q in qs:
        res = search(q.question, repo=q.repo, limit=20)
        cover = next((i for i, r in enumerate(res, 1)
                      if any(r.path == p and r.start_line <= ln <= r.end_line for p, ln in DEF_LINES[q.id])), None)
        strict = evaluate.rank_of_first_hit(res, q.expected, q.repo)
        hit = res[cover - 1] if cover else None
        what = f"{hit.kind}:{hit.symbol} ({hit.end_line - hit.start_line + 1} lines)" if hit else "-"
        print(f"{q.id} covering rank {cover}  strict rank {strict}  covering chunk = {what}")
        cover_rr.append(1 / cover if cover else 0.0)
        strict_rr.append(1 / strict if strict else 0.0)
    n = len(qs)
    print(f"MRR covering {sum(cover_rr)/n:.3f}  strict {sum(strict_rr)/n:.3f}  (n={n})")


if __name__ == "__main__":
    main()
