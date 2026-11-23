# Retrieval Eval Plan

A fixed set of questions with known answers, scored automatically, so every change to chunking,
FTS, ranking or embeddings gets a before/after number instead of a guess.

## Files

| File | Purpose |
|------|---------|
| `evals/questions/questions.yaml` | The question set (draft for `mes-repo`; review it). |
| `src/codesearch/evaluate.py` | Loader, scorer, report. |
| `codesearch eval` | CLI entry point. |
| `tests/test_evaluate.py` | Unit tests for the scorer (no Ollama needed). |

## Question format

```yaml
- id: q001
  question: "how does the app get an access token for ProManage?"
  type: natural          # natural | identifier | config | vague
  holdout: false         # true = never look at these while tuning
  repo: mes-repo         # optional filter
  expected:              # a hit on ANY entry counts
    - symbol: "ProManageAuthClient.GetAccessTokenAsync"
    - path: "MES Post/Clients/ProManageAuthClient.cs"
```

- `path` is repo-relative with forward slashes, matched case-insensitively.
- `symbol` is exact, as the chunker emits it: `Class.Method` (namespaces are not included).
- An entry with both `path` and `symbol` requires both.
- Do not use line numbers; they drift.

## Running

Index first, with the real embedder (Ollama running):

```bash
codesearch index mes-repo
```

Baseline, before changing anything:

```bash
codesearch eval --json evals/results/baseline.json --label baseline
```

Useful options: `--limit 20`, `--type identifier`, `--no-misses`, `--file other.yaml`.

Output is recall@k (share of questions with a correct result in the top k), MRR (mean of
1/rank of the first correct result), per question type, and tuning vs holdout. Misses are listed
with what came back instead.

## Rules

1. Write questions and expected answers before tuning. Do not edit them to make numbers look better.
2. Keep at least 10 questions as `holdout`. Compare tuning vs holdout: a gap means overfitting.
3. Mix types. Identifier lookups mostly exercise keyword search, natural and vague questions
   exercise vectors, and config questions exercise the non-C# fallback chunking.
4. Always use the real embedder. The unit-test fake embedder says nothing about quality.
5. Change one thing per run and save each run's JSON with a `--label`.
6. A miss is not always a search failure: first check the expected file was actually indexed
   (`codesearch repos`, file filters in `config.py`).

## Collecting questions from colleagues

1. Send them `evals/template/question_template.csv` and `evals/template/HOW_TO_CONTRIBUTE.md`.
2. Check what comes back (writes nothing): `codesearch eval-import their.csv`
3. Fix or ask about rows marked ERROR (name not found, too vague, unknown repo), then
   `codesearch eval-import their.csv --write`. Usable rows go to `evals/questions/contributed.yaml`
   (ids `c001`, ...), skipping questions already present, so re-importing is safe.
4. About 1 in 5 imported questions is marked `holdout` by a hash of the text, so the choice is
   not made by whoever is tuning.

`codesearch eval` loads `questions.yaml` and `contributed.yaml` together.

## Multi-repo evaluation

- Per-repo rows appear in the report once questions cover more than one repo.
- `codesearch eval --no-repo-filter` searches all repos for every question but still requires
  the answer to come from the expected repo. Compare it with the filtered run: the gap is the
  cost of searching across repos.
- Leave `repo` blank in the CSV when the contributor does not know which repo holds the answer.

## Question sets and how to read a run

| File | What it is | Use it for |
|------|------------|------------|
| `evals/questions/contributed.yaml` | Human questions (the truth, currently 16) | The number you quote. Confirm every change here. |
| `evals/questions/synthetic.yaml` | 84 paraphrase-adversarial questions written by Claude, ~25% holdout | Telling apart changes that the 16 cannot (one question = ~1 point instead of 6). Not human truth: never mix its numbers into the human headline. |
| `evals/questions/questions.yaml` | 31 drafts that reuse the code's vocabulary | Smoke test only; it overstates quality (MRR ~0.77 vs ~0.55 for humans). |

Every `codesearch eval` run is now saved automatically to `evals/results/runs/` (use `--no-save`
for a throwaway run) with the git sha, every ranking setting and a hash of the question files, so
a number in a hand-off can be traced to a file. Reports show:

- **MRR 95% interval** (bootstrap over questions). On 16 questions it is about +-0.2: a gap
  smaller than that is not evidence. Qwen3 vs Jina v2 (0.54 vs 0.60) was inside it.
- **UNREACHABLE LABELS**: questions whose expected answer is only in chunks search never returns
  (context-only summaries/interfaces, or nothing indexed). c003 is one. A "reachable only" row
  shows the score without them.
- **R@20** (use `--limit 20`): for an agent that reads the list, this matters more than R@1.

Compare two runs question by question, with a paired interval, instead of eyeballing aggregates:

```bash
codesearch eval-diff evals/results/runs/<before>.json evals/results/runs/<after>.json
```

Check a question set before trusting it (answer names leaked into questions, duplicates, labels
no search can hit, average reuse of the answer's vocabulary; synthetic is ~10%):

```bash
codesearch eval-lint --file evals/questions/synthetic.yaml --verbose
```

## Fast experiments

Embedding dominates every rebuild and this machine is CPU-only (i7-10510U, ~60 tokens/s, one
Ollama slot, so batching does not help): ~22 min for 219 chunks is the hardware, not a bug.

- `embed_cache.sqlite` (next to each index, git-ignored) stores vectors by hash of
  model + exact text. A forced rebuild after a chunker change only embeds chunks whose text
  changed, and re-running an eval costs no query embeddings.
- `CODESEARCH_DATA_DIR=<folder>` builds an experiment in its own index; `CODESEARCH_REGISTRY=<file>`
  swaps the repo list. `evals/registries/stress.yaml` adds unrelated distractor repos to test ranking at a
  more realistic size (`--no-repo-filter` then measures cross-repo confusion). Nothing in it is
  indexed until you run `codesearch index --all` with those variables set.

## Search defaults and the weight sweep (2026-11-04)

`search.search` takes `alternatives`, `identifiers` and `hypothetical_code` (what an agent writes
when it rewrites a question) and a `Ranking` of weights. Defaults changed from the unweighted
search to **keyword lists at 0.5 and test-folder chunks at 0.5**. Runs saved before this date
used the unweighted search; compare across the change only with `Ranking(keyword_weight=1.0,
test_weight=1.0)`. Every run now records `ranking_defaults` in its metadata.

| Setup | Human MRR | Synthetic MRR |
|-------|-----------|---------------|
| Unweighted search (old runs) | 0.551 | 0.607 |
| New defaults, no rewrites | 0.643 | 0.648 |
| Unweighted + blind rewrites (R3) | 0.732 | 0.745 |
| New defaults + rewrites + symbol boost 0.5 (experiment, not default) | 0.769 | 0.806 |

Findings from `scripts/experiments/boost_eval.py` (table in `evals/results/boost_sweep.csv`): summaries and
interfaces stay hidden (full weight costs 0.05-0.09 MRR; at 0.5 or less they never reach the top
20); raising keyword weight to 2-4 costs the human set 0.08-0.17; the symbol-match list helps only
when identifier guesses are supplied and badly hurts without them; unstructured files and the
rewrite weight showed no consistent effect. The human gains are within the +-0.2 interval at
n=16; the synthetic gains are significant. Blind rewrites and the rerank ceiling: `scripts/experiments/rewrite_eval.py`,
`scripts/experiments/rerank_eval.py` (prompts in `evals/experiments/rewrites/`; rerank candidates contain source code and
live in git-ignored `data-rerank/`).

## Languages

| Language | Chunking | Measured on questions? |
|----------|----------|------------------------|
| C# | structural (tree-sitter): one chunk per method/constructor, class summaries for big classes | yes, the scores above |
| Python | structural: functions, methods (decorators and the comment above stay attached), class summaries for classes over 60 lines, plus `module` chunks for top-level code (docstring, constants, routes, `__main__` block). Import-only files use the line fallback | yes: 90 blind questions on three public repos, MRR 0.62, R@5 0.82, R@20 1.00 (`evals/questions/python/`) |
| JavaScript / TypeScript (JSX and TSX too) | structural: function declarations, arrow-function and function-expression bindings (`const f = () => ...`, `memo(...)`, class fields), `X.prototype.f = function`, classes and methods with their decorators, TS interfaces, types and enums (kind `type`), JSDoc kept with the definition, plus `module` chunks for top-level code. `require`/`import`/re-export-only files use the line fallback | yes: 96 blind questions on four public repos, MRR 0.63, R@5 0.81, R@20 0.97 (`evals/questions/js/`, line-range labels) |
| everything else | 60-line windows | no |

A language is "supported" only once it has a measured score. To add one: a `LanguageConfig` in
`languages.py` (node types, wrapper nodes such as decorators, block style, whether top-level code
gets chunks), a pip-pinned grammar package in `pyproject.toml`, fixture tests in
`tests/test_chunker.py` (or a `test_chunker_<lang>.py`), and a before/after snapshot of the existing chunks to prove nothing else
moved (`scripts/chunking/snap_chunks.py`: chunk every registered repo, hash each chunk, diff). Python came with the C# chunks
byte-identical (220 of 220), and JS/TS with C# (185 of 185) and Python (2,910 of 2,910) identical.
Not yet supported: HTML, CSS, SQL, Razor, and `.vue`/`.svelte` (an embedded-language approach is sketched in `docs/HANDOFF.md`).

## Growing the set

Target 30-50 questions, and add one whenever someone asks "where is X?" or an agent gets a bad
answer. Good sources: support tickets, chat threads, onboarding questions. Replace the drafted
questions with real ones as they come in.

## Next experiments (measure each)

1. FTS over `symbol` + `path` + `code` instead of `embed_text`.
2. Identifier splitting (camelCase / snake_case) in the FTS text.
3. Unique chunk ids; full-chunk results instead of 15-line snippets.
4. Cross-encoder reranker on the top 30-50 candidates.
5. LLM-generated per-symbol summaries embedded with the code.
