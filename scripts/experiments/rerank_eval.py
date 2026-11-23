"""Score the LLM rerank ceiling: reorder the top-N of a rewrite variant by the blind rankings.

    .venv/Scripts/python.exe scripts/experiments/rerank_eval.py --set human --variant R3 --top 20

Reads data-rerank/out_*.jsonl and truth_<set>.json (from rerank_prepare.py). Candidates a ranker
left out keep their original relative order after the ranked ones. Saves a normal run JSON
(label rr_<variant>_<set>), so `codesearch eval-diff` works against rw_<variant>_<set>.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import rewrite_eval as RE                      # noqa: E402

from codesearch import config, evaluate, store   # noqa: E402

DIR = config.PROJECT_ROOT / "data-rerank"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="human", choices=list(RE.SETS))
    ap.add_argument("--variant", default="R3")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()

    truth = json.loads((DIR / f"truth_{args.set}.json").read_text(encoding="utf-8"))
    rankings, bad = {}, []
    for path in sorted(DIR.glob("out_*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                keys = row["ranking"]
                if len(keys) != len(set(keys)) or not set(keys) <= set(truth[row["id"]]):
                    bad.append(row["id"])
                rankings[row["id"]] = keys
    print(f"rankings for {len(rankings)} questions; malformed: {bad or 'none'}")

    RE.TABLE = store.open_table()
    rewrites = RE.load_rewrites()
    opts = RE.VARIANTS[args.variant]
    questions = [q for f in RE.SETS[args.set] for q in evaluate.load_questions(f) if q.id in rankings]
    by_text = {q.question: q for q in questions}

    def search_fn(text, repo, language, limit):
        q = by_text[text]
        base = RE.fused(text, repo, language, args.top, rewrites.get(q.id), **opts)
        order = [truth[q.id][k] for k in rankings[q.id] if k in truth[q.id]]
        order += [i for i in range(1, len(base) + 1) if i not in order]
        return [base[i - 1] for i in order]

    report = evaluate.run_eval(questions, args.limit, search_fn=search_fn,
                               chunk_keys=store.chunk_keys(RE.TABLE))
    label = f"rr_{args.variant}_{args.set}"
    path = evaluate.default_run_path(label)
    evaluate.save_report(report, path, label, RE.SETS[args.set])
    m = evaluate.metrics(report.outcomes, args.limit)
    lo, hi = m["mrr_ci"]
    print(f"{label:<22} n={m['n']:<3} MRR {m['mrr']:.3f} [{lo:.2f}-{hi:.2f}]  R@1 {m['recall'][1]:.2f}  "
          f"R@5 {m['recall'][5]:.2f}  R@10 {m['recall'][10]:.2f}  R@20 {m['recall'][20]:.2f}   {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
