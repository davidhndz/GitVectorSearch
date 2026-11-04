"""Write question texts (ids + text only: no labels, no code) in shards for blind rewriters.

    .venv/Scripts/python.exe scripts/rewrites_prepare.py [--shards 4]

Output: evals/rewrites/shards/in_<n>.jsonl. Rewriters write evals/rewrites/shards/out_<n>.jsonl;
`scripts/rewrite_eval.py` merges them.
"""
import argparse
import json
from pathlib import Path

from codesearch import config, evaluate

OUT = config.PROJECT_ROOT / "evals" / "rewrites" / "shards"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shards", type=int, default=4)
    n = ap.parse_args().shards

    questions = (evaluate.load_questions(config.EVAL_CONTRIBUTED_PATH)
                 + evaluate.load_questions(config.PROJECT_ROOT / "evals" / "synthetic.yaml"))
    OUT.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        rows = [{"id": q.id, "question": q.question} for q in questions[i::n]]   # round-robin: mixed sets
        path = OUT / f"in_{i + 1}.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        print(f"{path.relative_to(config.PROJECT_ROOT)}: {len(rows)} questions")


if __name__ == "__main__":
    main()
