"""Run the Python question sets (default: the 90 in evals/questions/python/*.yaml), one saved run per file.

    python scripts/eval/py_eval_all.py TAG [file.yaml ...]

Saves evals/results/runs/<time>_<profile>_<TAG>_<repo>.json, exactly like `codesearch eval`.
Needs CODESEARCH_DATA_DIR=data-python CODESEARCH_REGISTRY=evals/registries/python.yaml.
"""
import sys
from pathlib import Path

from codesearch import evaluate, store
from codesearch.search import search

REPOS = ["fastapi-template", "sqlite-utils", "boltons"]


def main(tag, files):
    files = [Path(f) for f in files] or [Path(f"evals/questions/python/{r}.yaml") for r in REPOS]
    keys = store.chunk_keys(store.open_table())
    for f in files:
        qs = evaluate.load_questions(f)
        report = evaluate.run_eval(qs, 20, search_fn=search, use_repo_filter=True, chunk_keys=keys)
        name = f.stem.removeprefix("python_")
        out = evaluate.default_run_path(f"{tag}_{name}")
        evaluate.save_report(report, out, f"{tag}_{name}", [f])
        m = evaluate.metrics(report.outcomes, 20)
        print(f"{name}: n={m['n']} MRR {m['mrr']:.3f} R@1 {m['recall'][1]:.2f} R@5 {m['recall'][5]:.2f} "
              f"R@20 {m['recall'][20]:.2f} unreachable={len(report.unreachable)} -> {out.name}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
