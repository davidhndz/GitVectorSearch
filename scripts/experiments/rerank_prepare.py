"""Dump the top-N candidates of a rewrite variant, shuffled and unlabelled, for blind LLM rerankers.

    .venv/Scripts/python.exe scripts/experiments/rerank_prepare.py --set human --variant R3 --top 20 --shards 4

Writes data-rerank/in_<n>.jsonl (git-ignored: it contains source code). Candidates carry no
rank, score or label; their order and their keys (k01..) are shuffled with a fixed seed.
Also writes data-rerank/truth_<set>.json (candidate key -> original position) for the scorer.
"""
import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import rewrite_eval as RE                      # noqa: E402

from codesearch import config, evaluate, store   # noqa: E402

OUT = config.PROJECT_ROOT / "data-rerank"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="human", choices=list(RE.SETS))
    ap.add_argument("--variant", default="R3")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--shards", type=int, default=4)
    args = ap.parse_args()

    config.SNIPPET_LINES = 80                      # fused() reads this at call time: full chunks
    RE.TABLE = store.open_table()
    rewrites = RE.load_rewrites()
    questions = [q for f in RE.SETS[args.set] for q in evaluate.load_questions(f)]
    opts = RE.VARIANTS[args.variant]

    rows, truth = [], {}
    for q in questions:
        results = RE.fused(q.question, q.repo, q.language, args.top, rewrites.get(q.id), **opts)
        cands = [{"key": "", "orig": i, "repo": r.repo, "path": r.path, "symbol": r.symbol,
                  "kind": r.kind, "code": r.snippet, "class_context": "\n".join(r.context.split("\n")[:40])}
                 for i, r in enumerate(results, 1)]
        random.Random(q.id).shuffle(cands)
        for n, c in enumerate(cands, 1):
            c["key"] = f"k{n:02d}"
        truth[q.id] = {c["key"]: c["orig"] for c in cands}
        rows.append({"id": q.id, "question": q.question,
                     "candidates": [{k: v for k, v in c.items() if k != "orig"} for c in cands]})

    OUT.mkdir(exist_ok=True)
    for i in range(args.shards):
        part = rows[i::args.shards]
        (OUT / f"in_{i + 1}.jsonl").write_text("\n".join(json.dumps(r) for r in part) + "\n", encoding="utf-8")
        print(f"data-rerank/in_{i + 1}.jsonl: {len(part)} questions, "
              f"{sum(len(r['candidates']) for r in part)} candidates")
    (OUT / f"truth_{args.set}.json").write_text(json.dumps(truth), encoding="utf-8")


if __name__ == "__main__":
    main()
