"""Combine the three Python eval runs into one report.

    python scripts/eval/py_report.py RUN1.json RUN2.json RUN3.json [--detail N]

Prints overall and per-repo/type/tuning-holdout metrics, then every question that was not rank 1:
ranks 2-5 as one line (what outranked it), ranks > 5 in detail.
"""
import json
import sys
from collections import defaultdict
from types import SimpleNamespace

from codesearch import evaluate
from codesearch.search import _is_test_path


def load(paths):
    qs = []
    for p in paths:
        d = json.load(open(p, encoding="utf-8"))
        qs += d["questions"]
    return qs


def outcomes(qs):
    return [SimpleNamespace(rank=q["rank"], question=SimpleNamespace(**{k: q[k] for k in ("id", "type", "holdout", "repo")}))
            for q in qs]


def row(name, qs):
    m = evaluate.metrics(outcomes(qs), 20)
    lo, hi = m["mrr_ci"]
    r = m["recall"]
    return (f"{name:<22}{m['n']:>4}{r[1]:>7.2f}{r[3]:>7.2f}{r[5]:>7.2f}{r[10]:>7.2f}{r[20]:>7.2f}"
            f"{m['mrr']:>8.3f}  [{lo:.2f}-{hi:.2f}]")


def main(paths, detail_from=6):
    qs = load(paths)
    print(f"{'GROUP':<22}{'N':>4}{'R@1':>7}{'R@3':>7}{'R@5':>7}{'R@10':>7}{'R@20':>7}{'MRR':>8}  95% CI")
    print(row("ALL", qs))
    for repo in sorted({q["repo"] for q in qs}):
        print(row(f"repo={repo}", [q for q in qs if q["repo"] == repo]))
    for t in sorted({q["type"] for q in qs}):
        print(row(f"type={t}", [q for q in qs if q["type"] == t]))
    print(row("tuning", [q for q in qs if not q["holdout"]]))
    print(row("holdout", [q for q in qs if q["holdout"]]))
    for repo in sorted({q["repo"] for q in qs}):
        for h, name in ((False, "tuning"), (True, "holdout")):
            print(row(f"  {repo[:10]} {name}", [q for q in qs if q["repo"] == repo and q["holdout"] == h]))
    miss = [q for q in qs if not q["rank"]]
    print(f"\nnot found in top 20: {len(miss)}; rank 1: {sum(q['rank'] == 1 for q in qs)}; "
          f"rank 2-5: {sum(q['rank'] and 2 <= q['rank'] <= 5 for q in qs)}; "
          f"rank 6-20: {sum(q['rank'] and q['rank'] > 5 for q in qs)}")

    def short(t):
        repo_path, sym = t.split(" :: ", 1)
        path = repo_path.split(":", 1)[1]
        return f"{path.rsplit('/', 1)[-1]}::{sym}" + ("[T]" if _is_test_path(path) else "")

    print("\n--- rank 2-5 (what came first)  [T]=test path")
    for q in qs:
        if q["rank"] and 2 <= q["rank"] <= 5:
            above = ", ".join(short(t) for t in q["top"][: q["rank"] - 1])
            exp = ", ".join(f"{e['path'].rsplit('/', 1)[-1]}::{e['symbol']}" for e in q["expected"])
            print(f"{q['id']} {q['type'][:6]} r{q['rank']} H={int(q['holdout'])} want {exp} | above: {above}")
    print("\n--- rank > 5")
    for q in qs:
        if q["rank"] and q["rank"] > 5:
            exp = ", ".join(f"{e['path']}::{e['symbol']}" for e in q["expected"])
            print(f"\n{q['id']} [{q['type']}] rank {q['rank']} holdout={q['holdout']}\n  Q: {q['question']}\n  want: {exp}")
            for t in q["top"][:5]:
                print("   got:", short(t))


if __name__ == "__main__":
    main(sys.argv[1:4])
