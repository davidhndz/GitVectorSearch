"""Write question texts (ids + text only: no labels, no code) in shards for blind rewriters.

    .venv/Scripts/python.exe scripts/experiments/rewrites_prepare.py [--shards 4]

Output: evals/experiments/rewrites/shards/in_<n>.jsonl. Rewriters write evals/experiments/rewrites/shards/out_<n>.jsonl;
`scripts/experiments/rewrite_eval.py` merges them.
"""
import argparse
import json
from pathlib import Path

from codesearch import config, evaluate

OUT = config.PROJECT_ROOT / "evals" / "experiments" / "rewrites" / "shards"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shards", type=int, default=4)
    ap.add_argument("--missing", action="store_true",
                    help="only questions with no rewrite yet, written to NEW shard numbers (existing shards untouched)")
    args = ap.parse_args()

    questions = (evaluate.load_questions(config.EVAL_CONTRIBUTED_PATH)
                 + evaluate.load_questions(config.PROJECT_ROOT / "evals" / "questions" / "synthetic.yaml"))
    OUT.mkdir(parents=True, exist_ok=True)
    first = 1
    if args.missing:
        done = {json.loads(line)["id"] for p in OUT.glob("out_*.jsonl")
                for line in p.read_text(encoding="utf-8").splitlines() if line.strip()}
        questions = [q for q in questions if q.id not in done]
        first = 1 + max((int(p.stem.split("_")[1]) for p in OUT.glob("in_*.jsonl")), default=0)
        if not questions:
            print("every question already has rewrites")
            return
    n = min(args.shards, len(questions)) if args.missing else args.shards
    for i in range(n):
        rows = [{"id": q.id, "question": q.question} for q in questions[i::n]]   # round-robin: mixed sets
        path = OUT / f"in_{first + i}.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        print(f"{path.relative_to(config.PROJECT_ROOT)}: {len(rows)} questions")


if __name__ == "__main__":
    main()
