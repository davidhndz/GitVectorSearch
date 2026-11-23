"""Sweep Ranking knobs (summary/interface/test/file weights, keyword vs vector, symbol match,
rewrite weight) against the live index, read-only. Candidate lists are cached in memory, so a
config costs seconds.

    .venv/Scripts/python.exe scripts/experiments/boost_eval.py                      # one-at-a-time sweep
    .venv/Scripts/python.exe scripts/experiments/boost_eval.py --combo summary_weight=0.5 symbol_weight=2

Protocol (fixed before looking at numbers):
  * Groups: synthetic-tuning (non-holdout), synthetic-holdout, human (the 16 colleague questions).
  * Modes: orig = the question alone (an agent that does not rewrite); r3 = with the blind
    rewrites (alternatives + identifiers + hypothetical code) from evals/experiments/rewrites/.
  * A knob value is a candidate only if it beats the baseline on synthetic-tuning MRR by >= 0.01.
    It is kept only if synthetic-holdout and human do not drop by more than 0.02 each. Candidates
    are combined once (--combo), and that single combination is the reported result.
  * Never pick a value because it wins on human alone: 16 questions cannot support that.
"""
import argparse
import csv
import sys
from dataclasses import fields, replace
from functools import lru_cache

from codesearch import config, evaluate, search as S, store
from codesearch.search import Ranking

import rewrite_eval as RE

LEGACY = Ranking(keyword_weight=1.0, test_weight=1.0)   # the unweighted search the sweep started from

SWEEP = {
    "summary_weight": [0.1, 0.25, 0.5, 1.0],
    "interface_weight": [0.25, 0.5, 1.0],
    "test_weight": [0.0, 0.25, 0.5],
    "file_weight": [0.0, 0.25, 0.5],
    "keyword_weight": [0.25, 0.5, 2.0, 4.0],
    "symbol_weight": [0.5, 1.0, 2.0, 4.0],
    "rewrite_weight": [0.5, 2.0],          # only meaningful in r3 mode
}


def install_caches() -> None:
    """Same inputs give the same candidate lists, whatever the Ranking: compute them once."""
    S.embed_query = lru_cache(maxsize=None)(S.embed_query)       # same list object per text
    v, k, g = store.vector_search, store.keyword_search, store.get_summaries
    vc, kc, gc = {}, {}, {}

    def vector_search(table, vector, limit, repo=None, language=None):
        key = (id(vector), limit, repo, language)
        if key not in vc:
            vc[key] = v(table, vector, limit, repo, language)
        return vc[key]

    def keyword_search(table, text, limit, repo=None, language=None):
        key = (text, limit, repo, language)
        if key not in kc:
            kc[key] = k(table, text, limit, repo, language)
        return kc[key]

    def get_summaries(table, repo, path):
        if (repo, path) not in gc:
            gc[(repo, path)] = g(table, repo, path)
        return gc[(repo, path)]

    store.vector_search, store.keyword_search, store.get_summaries = vector_search, keyword_search, get_summaries


def load_questions():
    human = [q for q in evaluate.load_questions(config.EVAL_CONTRIBUTED_PATH)]
    synth = evaluate.load_questions(RE.SETS["synthetic"][0])
    return human, synth


def run(ranking: Ranking, mode: str, questions, rewrites, keys):
    by_text = {q.question: rewrites.get(q.id) for q in questions}
    opts = RE.VARIANTS["R3"] if mode == "r3" else {}
    fn = lambda text, repo, lang, limit: RE.fused(text, repo, lang, limit, by_text.get(text),
                                                  ranking=ranking, **opts)
    return evaluate.run_eval(questions, 20, search_fn=fn, chunk_keys=keys)


def score(report, human, synth):
    groups = {
        "tune": [o for o in report.outcomes if o.question.id in {q.id for q in synth if not q.holdout}],
        "hold": [o for o in report.outcomes if o.question.id in {q.id for q in synth if q.holdout}],
        "human": [o for o in report.outcomes if o.question.id in {q.id for q in human}],
    }
    out = {}
    for name, outs in groups.items():
        m = evaluate.metrics(outs, 20)
        out[name] = (m["mrr"], m["recall"][10], m["n"])
    return out


def parse_combo(items):
    kw = {}
    for it in items:
        k, v = it.split("=")
        assert k in {f.name for f in fields(Ranking)}, k
        kw[k] = None if v == "None" else float(v)
    return replace(LEGACY, **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", nargs="*", default=["orig", "r3"], choices=["orig", "r3"])
    ap.add_argument("--combo", nargs="*", help="knob=value ... : evaluate this one config and save runs")
    ap.add_argument("--csv", default=str(config.PROJECT_ROOT / "evals" / "results" / "boost_sweep.csv"))
    args = ap.parse_args()

    install_caches()
    human, synth = load_questions()
    questions = human + synth
    rewrites = RE.load_rewrites()
    keys = store.chunk_keys(store.open_table())

    if args.combo is not None:
        ranking = parse_combo(args.combo)
        label = "_".join(args.combo) or "default"
        for mode in args.modes:
            for tag, rk in (("base", LEGACY), ("combo", ranking)):
                report = run(rk, mode, questions, rewrites, keys)
                s = score(report, human, synth)
                for set_name, qs in (("human", human), ("synthetic", synth)):
                    sub = evaluate.Report(report.limit, report.repo_filter)
                    sub.outcomes = [o for o in report.outcomes if o.question.id in {q.id for q in qs}]
                    sub.unreachable = report.unreachable
                    name = f"boost_{mode}_{tag}_{set_name}"
                    evaluate.save_report(sub, evaluate.default_run_path(name),
                                         name + ("" if tag == "base" else f"__{label}"), RE.SETS[set_name])
                print(f"{mode:<5}{tag:<6}" + "  ".join(
                    f"{g} {m:.3f}/R10 {r:.2f}" for g, (m, r, _) in s.items()))
        # Guard: the 31 drafted questions reuse the code's own words (names, identifiers). A
        # keyword down-weight must not break exact-name lookups, which the paraphrased sets cannot show.
        draft = evaluate.load_questions(config.EVAL_QUESTIONS_PATH)
        for tag, rk in (("base", LEGACY), ("combo", ranking)):
            rep = run(rk, "orig", draft, rewrites, keys)
            for name, outs in (("all", rep.outcomes),
                               ("identifier", [o for o in rep.outcomes if o.question.type == "identifier"])):
                m = evaluate.metrics(outs, 20)
                print(f"guard {tag:<6}{name:<11} n={m['n']:<3} MRR {m['mrr']:.3f}  R@1 {m['recall'][1]:.2f}  "
                      f"R@10 {m['recall'][10]:.2f}")
        return 0

    rows = []
    print(f"{'mode':<5}{'knob':<18}{'value':>6}   {'tune MRR':>9} {'d':>7}   {'hold MRR':>9} {'d':>7}   "
          f"{'human MRR':>9} {'d':>7}   {'tune R@10':>9}")
    for mode in args.modes:
        base = score(run(LEGACY, mode, questions, rewrites, keys), human, synth)
        print(f"{mode:<5}{'(baseline)':<18}{'':>6}   {base['tune'][0]:>9.3f} {'':>7}   "
              f"{base['hold'][0]:>9.3f} {'':>7}   {base['human'][0]:>9.3f} {'':>7}   {base['tune'][1]:>9.2f}")
        rows.append([mode, "baseline", "", *[round(base[g][i], 4) for g in ("tune", "hold", "human") for i in (0, 1)]])
        for knob, values in SWEEP.items():
            if knob == "rewrite_weight" and mode != "r3":
                continue
            for v in values:
                s = score(run(replace(LEGACY, **{knob: v}), mode, questions, rewrites, keys), human, synth)
                d = {g: s[g][0] - base[g][0] for g in s}
                print(f"{mode:<5}{knob:<18}{v:>6}   {s['tune'][0]:>9.3f} {d['tune']:>+7.3f}   "
                      f"{s['hold'][0]:>9.3f} {d['hold']:>+7.3f}   {s['human'][0]:>9.3f} {d['human']:>+7.3f}   "
                      f"{s['tune'][1]:>9.2f}")
                rows.append([mode, knob, v, *[round(s[g][i], 4) for g in ("tune", "hold", "human") for i in (0, 1)]])
    with open(args.csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["mode", "knob", "value", "tune_mrr", "tune_r10", "hold_mrr", "hold_r10", "human_mrr", "human_r10"])
        w.writerows(rows)
    print(f"\nwrote {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
