"""Paired before/after comparison of two Python eval tags.

    python scripts/eval/py_compare.py BEFORE_TAG AFTER_TAG

Tags are the TAG given to py_eval_all.py ("py" is the first baseline, which was made with
`codesearch eval --label py_<repo>`). The latest run of each tag per repo is used.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

from codesearch import config, evaluate

REPOS = ["fastapi-template", "sqlite-utils", "boltons"]


def load(tag):
    qs = {}
    for r in REPOS:
        runs = sorted(Path(config.RUNS_DIR).glob(f"*_{config.PROFILE}_{tag}_{r}.json"))
        if not runs:
            sys.exit(f"no run for tag {tag!r} repo {r}")
        for q in json.load(open(runs[-1], encoding="utf-8"))["questions"]:
            qs[q["id"]] = q
    return qs


def rr(q):
    return 1 / q["rank"] if q["rank"] else 0.0


def main(before, after, quiet=False):
    a, b = load(before), load(after)
    ids = [i for i in a if i in b]
    d = [rr(b[i]) - rr(a[i]) for i in ids]
    lo, hi = evaluate.bootstrap_ci(d)
    ma, mb = sum(rr(a[i]) for i in ids) / len(ids), sum(rr(b[i]) for i in ids) / len(ids)
    r1 = lambda s: sum(1 for i in ids if s[i]["rank"] == 1) / len(ids)
    r5 = lambda s: sum(1 for i in ids if s[i]["rank"] and s[i]["rank"] <= 5) / len(ids)
    print(f"{before} -> {after}  n={len(ids)}")
    print(f"  MRR {ma:.3f} -> {mb:.3f}  paired delta {sum(d)/len(d):+.3f}  95% CI [{lo:+.3f}, {hi:+.3f}]"
          f"  {'(excludes 0)' if lo > 0 or hi < 0 else '(includes 0)'}")
    print(f"  R@1 {r1(a):.2f} -> {r1(b):.2f}   R@5 {r5(a):.2f} -> {r5(b):.2f}")
    better = [i for i in ids if (b[i]["rank"] or 99) < (a[i]["rank"] or 99)]
    worse = [i for i in ids if (b[i]["rank"] or 99) > (a[i]["rank"] or 99)]
    print(f"  questions better {len(better)}, worse {len(worse)}, same {len(ids) - len(better) - len(worse)}")
    by = defaultdict(list)
    for i, x in zip(ids, d):
        by[a[i]["type"]].append(x)
    print("  delta by type: " + ", ".join(f"{t} {sum(v)/len(v):+.3f} (n={len(v)})" for t, v in sorted(by.items())))
    hold = [x for i, x in zip(ids, d) if a[i]["holdout"]]
    tune = [x for i, x in zip(ids, d) if not a[i]["holdout"]]
    print(f"  delta tuning {sum(tune)/max(1,len(tune)):+.3f} (n={len(tune)}), holdout {sum(hold)/max(1,len(hold)):+.3f} (n={len(hold)})")
    if not quiet:
        for i in sorted(ids, key=lambda i: (a[i]["rank"] or 99) - (b[i]["rank"] or 99)):
            ra, rb = a[i]["rank"], b[i]["rank"]
            if ra != rb and abs((ra or 99) - (rb or 99)) >= 2:
                print(f"    {i} [{a[i]['type']}] rank {ra} -> {rb}  {a[i]['question'][:70]}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
