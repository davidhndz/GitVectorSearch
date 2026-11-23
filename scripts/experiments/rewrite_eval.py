"""Score multi-query search (the agent's rewrites, precomputed) against the live index, read-only.

    .venv/Scripts/python.exe scripts/experiments/rewrite_eval.py                    # all variants, both sets
    .venv/Scripts/python.exe scripts/experiments/rewrite_eval.py --variants R1 R3 --sets human

Rewrites come from evals/experiments/rewrites/shards/out_*.jsonl (blind subagents, prompt_v1.md) and are fed
to the production `search.search(alternatives=, identifiers=, hypothetical_code=)`. Runs are saved
as normal run JSONs (label rw_<variant>_<set>), so `codesearch eval-diff` works on them.
(The earlier R4 variant, rewrites without the original question, was dropped when this moved
into search(): it scored about the same as R3 and the original always belongs in the merge.)
"""
import argparse
import json
import sys

from codesearch import config, evaluate, search, store

SHARDS = config.PROJECT_ROOT / "evals" / "experiments" / "rewrites" / "shards"
SETS = {
    "human": [config.EVAL_CONTRIBUTED_PATH],
    "synthetic": [config.PROJECT_ROOT / "evals" / "questions" / "synthetic.yaml"],
}
# variant -> which rewrites are passed to search()
VARIANTS = {
    "R0": dict(),
    "R1": dict(paraphrases=True),
    "R2": dict(paraphrases=True, identifiers=True),
    "R3": dict(paraphrases=True, identifiers=True, hyde=True),
    "R5": dict(identifiers=True),
    "R6": dict(hyde=True),
}
TABLE = None   # kept for the rerank scripts that set it; search() opens its own handle


def load_rewrites() -> dict[str, dict]:
    out = {}
    for path in sorted(SHARDS.glob("out_*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                out[row["id"]] = row
    return out


def fused(text, repo, language, limit, rw, *, paraphrases=False, identifiers=False, hyde=False,
          ranking=None):
    """search.search with the chosen kinds of rewrite for one question (rw may be None)."""
    kw = {}
    if rw:
        if paraphrases:
            kw["alternatives"] = rw["paraphrases"]
        if identifiers:
            kw["identifiers"] = rw["identifiers"]
        if hyde:
            kw["hypothetical_code"] = rw["hyde"]
    return search.search(text, repo, language, limit, ranking=ranking, **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", nargs="*", default=list(VARIANTS), choices=list(VARIANTS))
    ap.add_argument("--sets", nargs="*", default=list(SETS), choices=list(SETS))
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()

    rewrites = load_rewrites()
    keys = store.chunk_keys(store.open_table())

    for set_name in args.sets:
        questions = [q for f in SETS[set_name] for q in evaluate.load_questions(f)]
        by_text = {q.question: rewrites.get(q.id) for q in questions}
        for name in args.variants:
            opts = VARIANTS[name]
            rows = [q for q in questions if q.id in rewrites or name == "R0"]
            fn = lambda text, repo, lang, limit, o=opts: fused(text, repo, lang, limit, by_text.get(text), **o)
            report = evaluate.run_eval(rows, args.limit, search_fn=fn, chunk_keys=keys)
            label = f"rw_{name}_{set_name}"
            path = evaluate.default_run_path(label)
            evaluate.save_report(report, path, label, SETS[set_name])
            m = evaluate.metrics(report.outcomes, args.limit)
            lo, hi = m["mrr_ci"]
            print(f"{label:<22} n={m['n']:<3} MRR {m['mrr']:.3f} [{lo:.2f}-{hi:.2f}]  "
                  f"R@1 {m['recall'][1]:.2f}  R@5 {m['recall'][5]:.2f}  R@10 {m['recall'][10]:.2f}  "
                  f"R@20 {m['recall'][20]:.2f}   {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
