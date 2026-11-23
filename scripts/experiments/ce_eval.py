"""Cross-encoder rerank experiment (gte-reranker-modernbert-base via onnxruntime, local CPU).

    .venv/Scripts/python.exe scripts/experiments/ce_eval.py --smoke
    .venv/Scripts/python.exe scripts/experiments/ce_eval.py --modes legacy_r3 new_r3 new_orig --sets human synthetic

For each question: take the top K candidates of a search configuration, score (question, chunk)
pairs with the cross-encoder, reorder. Reported against the SAME candidates with no rerank, so the
delta is the reranker alone. `legacy_r3` uses the candidates the LLM-rerank ceiling (MRR 0.859 on
the human set) was measured on, so the two rerankers are directly comparable.

Pre-registered gate (human n=16 primary, synthetic n=84 secondary; the cross-encoder did not
write either set, so synthetic is not circular here): worth integrating if pure rerank gains
>= +0.05 human MRR with at least 2x as many questions better as worse, the synthetic paired
interval excludes zero, and latency fits the budget (measured and reported, not assumed).
"""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import rewrite_eval as RE                                  # noqa: E402

from codesearch import config, evaluate, store              # noqa: E402
from codesearch.search import Ranking                       # noqa: E402

MODEL_DIR = config.PROJECT_ROOT / "data-models" / "gte-reranker-modernbert-base"
CACHE = config.PROJECT_ROOT / "data-rerank" / "ce_cache.json"
MODELS = {"fp32": "onnx/model.onnx", "int8": "onnx/model_int8.onnx"}

MODES = {   # candidate source: (Ranking, which rewrites are passed to search)
    "legacy_r3": (Ranking(keyword_weight=1.0, test_weight=1.0), RE.VARIANTS["R3"]),
    "new_r3": (Ranking(), RE.VARIANTS["R3"]),
    "best_r3": (Ranking(symbol_weight=0.5), RE.VARIANTS["R3"]),
    "new_orig": (Ranking(), {}),
}


class CrossEncoder:
    def __init__(self, model: str = "int8", max_length: int = 512, threads: int = 4, batch: int = 4):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.name, self.max_length, self.batch = model, max_length, batch
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.session = ort.InferenceSession(str(MODEL_DIR / MODELS[model]), opts,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}
        self.tok = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
        self.tok.enable_truncation(max_length=max_length, strategy="only_second")
        self.tok.enable_padding(pad_id=self.tok.token_to_id("[PAD]"), pad_token="[PAD]")
        self.cache: dict[str, float] = json.loads(CACHE.read_text()) if CACHE.exists() else {}
        self.pairs_scored = 0
        self.seconds = 0.0

    def _key(self, q: str, d: str) -> str:
        return hashlib.sha1(f"{self.name}|{self.max_length}|{q}\0{d}".encode()).hexdigest()

    def score(self, query: str, docs: list[str]) -> list[float]:
        keys = [self._key(query, d) for d in docs]
        todo = [i for i, k in enumerate(keys) if k not in self.cache]
        # similar lengths together keeps padding (and wasted compute) small
        todo.sort(key=lambda i: len(docs[i]))
        for s in range(0, len(todo), self.batch):
            part = todo[s : s + self.batch]
            t0 = time.perf_counter()
            enc = self.tok.encode_batch([(query, docs[i]) for i in part])
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            logits = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            self.seconds += time.perf_counter() - t0
            self.pairs_scored += len(part)
            for i, v in zip(part, logits.reshape(-1)):
                self.cache[keys[i]] = float(v)
        return [self.cache[k] for k in keys]

    def save(self) -> None:
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(self.cache))


def doc_text(r, variant: str) -> str:
    base = f"{r.symbol}\n{r.path}\n{r.snippet}" if r.symbol else f"{r.path}\n{r.snippet}"
    if variant == "ctx" and r.context:
        return "\n".join(r.context.split("\n")[:12]) + "\n\n" + base
    return base


def reorder(cands, scores, blend):
    ce_order = sorted(range(len(cands)), key=lambda i: -scores[i])            # stable on ties
    if blend is None:
        return [cands[i] for i in ce_order]
    ce_rank = {i: r for r, i in enumerate(ce_order, 1)}
    fused = sorted(((1 / (60 + i + 1) + blend / (60 + ce_rank[i]), i) for i in range(len(cands))),
                   key=lambda t: -t[0])
    return [cands[i] for _, i in fused]


def smoke() -> None:
    pairs = [("what is the capital of China?", "Beijing"),
             ("how to implement quick sort in python?", "Introduction of quick sort"),
             ("how to implement quick sort in python?", "The weather is nice today")]
    print("model card (fp16, torch): 2.1387, 2.4609, -1.6729")
    for m in MODELS:
        ce = CrossEncoder(m)
        ce.cache = {}
        print(m, [round(ce.score(q, [d])[0], 4) for q, d in pairs])
        docs = ["public async Task<string> GetAccessTokenAsync() { " + "var x = 1; " * 120 + "}"] * 8
        t0 = time.perf_counter()
        ce.cache = {}
        ce.score("how do we get an access token?", [d + str(i) for i, d in enumerate(docs)])
        print(f"  {m}: {(time.perf_counter() - t0) / 8 * 1000:.0f} ms per ~512-token pair "
              f"(batch {ce.batch}, 4 threads)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--modes", nargs="*", default=["legacy_r3"], choices=list(MODES))
    ap.add_argument("--sets", nargs="*", default=["human"], choices=list(RE.SETS))
    ap.add_argument("--model", default="int8", choices=list(MODELS))
    ap.add_argument("--docs", nargs="*", default=["code"], choices=["code", "ctx"])
    ap.add_argument("--k", nargs="*", type=int, default=[20])
    ap.add_argument("--max-length", type=int, default=512)
    ap.add_argument("--blend", nargs="*", type=float, default=[], help="also report RRF blends with the original order")
    ap.add_argument("--save", action="store_true", help="save run JSONs for eval-diff")
    args = ap.parse_args()
    if args.smoke:
        smoke()
        return 0

    config.SNIPPET_LINES = 400                      # whole chunks (MAX_CHUNK_LINES is 300)
    ce = CrossEncoder(args.model, args.max_length)
    rewrites = RE.load_rewrites()
    keys = store.chunk_keys(store.open_table())

    for set_name in args.sets:
        questions = [q for f in RE.SETS[set_name] for q in evaluate.load_questions(f)]
        for mode in args.modes:
            ranking, opts = MODES[mode]
            for k in args.k:
                t0 = time.perf_counter()
                cands = {q.question: RE.fused(q.question, q.repo, q.language, k, rewrites.get(q.id),
                                              ranking=ranking, **opts) for q in questions}
                for variant in args.docs:
                    scores = {}
                    s0, p0 = ce.seconds, ce.pairs_scored
                    for n, q in enumerate(questions, 1):
                        scores[q.question] = ce.score(q.question, [doc_text(r, variant) for r in cands[q.question]])
                        if n % 20 == 0:
                            ce.save()
                            print(f"  ..{set_name}/{mode}/{variant}: {n}/{len(questions)} questions, "
                                  f"{ce.pairs_scored - p0} new pairs, {ce.seconds - s0:.0f}s", file=sys.stderr)
                    ce.save()
                    newp = ce.pairs_scored - p0
                    variants = [("base", None)] + [("ce", None)] + [(f"blend{b:g}", b) for b in args.blend]
                    for tag, blend in variants:
                        if tag == "base":
                            fn = lambda text, repo, lang, limit: cands[text]
                        else:
                            fn = lambda text, repo, lang, limit, b=blend: reorder(cands[text], scores[text], b)
                        report = evaluate.run_eval(questions, 20, search_fn=fn, chunk_keys=keys)
                        m = evaluate.metrics(report.outcomes, 20)
                        lo, hi = m["mrr_ci"]
                        label = f"ce_{mode}_{variant}_{args.model}_K{k}_{tag}_{set_name}"
                        if args.save:
                            evaluate.save_report(report, evaluate.default_run_path(label), label, RE.SETS[set_name])
                        print(f"{set_name:<9}{mode:<10}{variant:<5}K={k:<3}{tag:<9} n={m['n']:<3} "
                              f"MRR {m['mrr']:.3f} [{lo:.2f}-{hi:.2f}]  R@1 {m['recall'][1]:.2f}  "
                              f"R@5 {m['recall'][5]:.2f}  R@10 {m['recall'][10]:.2f}  R@20 {m['recall'][20]:.2f}")
                    per_q = ce.seconds / max(ce.pairs_scored, 1) * k
                    print(f"          scored {newp} new pairs in {ce.seconds - s0:.0f}s "
                          f"(~{per_q:.1f}s per query of {k} candidates, {args.model}, {args.max_length} tokens)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
