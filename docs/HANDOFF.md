# code-search: hand-off and analysis

Written 2026-11-02 for whoever picks this up next (human or another Claude instance).
Read this first, then `docs/eval-plan.md` and `docs/github-sync-plan.md`.

## 1. What this is

A local hybrid (vector + keyword) code search over production git repos, built to become one
tool inside a larger MCP server: an agent asks a question in plain language, the tool returns
code chunks, the agent answers. Code never leaves the machine (embeddings via Ollama).

Currently indexed: `mes-repo` (InteGr8_MES, 100 chunks) and `qms-repo` (InteGr8_QMS, 119 chunks),
both C# Azure Functions that sync Infor CSI (SyteLine) data to other systems. They are
near-siblings (shared class names such as `SytelineRepository`, `BulkUpsertOnDemand`).

## 2. Architecture (src/codesearch)

| Module | Role |
|---|---|
| `config.py` | All constants. Embedding **profiles** (`qwen3`, `jina-code`, `jina-v2-code`) chosen with env var `CODESEARCH_PROFILE`; each has its own prompt prefixes and its own index folder (`data/`, `data-jina-code/`, `data-jina-v2-code/`). Also the context-only switches. |
| `registry.py` | Reads `repos.yaml` (name, local path, excludes). |
| `files.py` | Lists indexable files via `git ls-files`, applies extension/dir/glob/size filters. |
| `chunker.py` + `languages.py` | Tree-sitter C# chunking: one chunk per method/constructor; classes under 60 lines stay whole; bigger classes become a **summary** chunk (header, fields, properties, method signatures) plus method chunks. Other file types: 60-line windows with 10 overlap. |
| `embed.py` | Ollama (or llama-server) embeddings, batching, retries, profile prefixes. |
| `store.py` | LanceDB table `chunks`, JSON metadata, merge-insert, FTS index over `fts_text`. |
| `tokens.py` | Splits identifiers (camelCase/snake_case) to build `fts_text`. |
| `indexer.py` | Incremental indexing by file hash; `--force` rebuilds everything. |
| `search.py` | Vector top-N + keyword top-N, Reciprocal Rank Fusion, context-only filtering, parent-class context. |
| `evaluate.py`, `eval_import.py` | Retrieval eval: recall@k, MRR, per type/repo/holdout; CSV import of colleague questions. |
| `cli.py` | `repos`, `index [--all] [--force]`, `search [--context]`, `eval [--no-repo-filter]`, `eval-import`. |

Storage notes: `data*/` folders are git-ignored (they hold chunks of production code). Schema has
`fts_text` (migrated in place for old tables). Chunk id is `repo:path:start_line`.

## 3. How to run

```bash
codesearch index --all            # incremental; add --force after chunker changes (slow: ~9-22 min per model)
codesearch search "how do we get a token" --repo mes-repo --context
codesearch eval --json evals/results/<name>.json --label <name>
codesearch eval --file evals/contributed.yaml --no-repo-filter
codesearch eval-import their.csv [--write]
```

Switch model: `$env:CODESEARCH_PROFILE = "jina-v2-code"` (PowerShell), `ollama pull ordis/jina-embeddings-v2-base-code`.
Tests: `.venv/Scripts/python.exe -m pytest -q` (68 pass; they use a fake embedder, no Ollama needed).

## 4. Evaluation set

- `evals/questions.yaml`: 31 questions for mes-repo **written by the assistant while reading the code**.
  They reuse the code's vocabulary, so they overstate quality. Use them as a smoke test only.
- `evals/contributed.yaml`: 16 human questions (11 David, 5 Matilda), imported with `eval-import`.
  This is the more credible set. About 1 in 5 is auto-marked holdout (currently only 1 holdout).
- Template and guide for colleagues: `evals/template/`.
- Metrics: recall@1/3/5/10 and MRR of the first expected hit. Labels are single answers; several
  questions have more than one reasonable answer (e.g. c005, c014).
- Results of every run: `evals/results/*.json` (label, model, mode recorded).

## 5. Results history (what was tried)

| Step | Set | R@1 | R@3 | R@10 | MRR | Outcome |
|---|---|---|---|---|---|---|
| Baseline, Qwen3, FTS over embed_text | drafts (31) | 0.58 | 0.77 | 0.97 | 0.704 | start |
| FTS over symbol+path+code + split identifiers | drafts | 0.58 | 0.84 | 1.00 | 0.724 | **kept** |
| x0.6 score multiplier on interfaces/summaries | drafts | 0.68 | 0.94 | 1.00 | 0.808 | **rolled back** (tuned on a tiny model-written set; overfitting risk) |
| Qwen3 | human (16) | 0.38 | 0.44 | 0.81 | 0.475 | honest baseline |
| Jina v2 code | human | 0.25 | 0.50 | 0.88 | 0.430 | lower MRR, better recall |
| Qwen3, summaries+interfaces context-only | human | 0.44 | 0.62 | 0.81 | 0.544 | **kept (default on)** |
| Jina v2, summaries+interfaces context-only | human | 0.50 | 0.69 | 0.81 | **0.604** | best so far |
| same, all repos searched (no filter) | human | Qwen3 0.38 / Jina 0.44 | | | 0.496 / 0.558 | cross-repo costs ~0.05 MRR |

Caveats that matter: the context-only change was designed after looking at the human set, so its
gain on that set is optimistic. 16 questions means one question = 6 points of recall. Index
size is tiny (219 chunks), so ranking is easier than it will be at scale. Index-wide statistics
shift scores a little between rebuilds (drafts/Qwen3 baseline moved 0.724 -> 0.769 after adding
qms-repo), so only compare numbers from the same run.

Dead ends: `jina-code-embeddings-0.5b` GGUF cannot be served by Ollama as an embedding model
(HTTP 501) and is CC BY-NC; a llama-server backend was started in `config.py`/`embed.py` (not by
the assistant) but is untested. `jina-embeddings-v2-base-code` is Apache-2.0 but is a community
upload on Ollama (`ordis/`), trained at 512 tokens, and deprecated by Jina.

## 6. What is wrong or weak right now (with evidence)

Measured on the live Qwen3 index (219 chunks; `chunk_stats` analysis):

1. **Fields, properties and constants are unsearchable.** 12% of non-blank C# lines (757 of
   6,459) are in no result chunk. Large classes keep their fields/properties only inside the
   class-summary chunk, and summaries are now context-only. Worst files: `SytelineRepository.cs`
   (67 of 380 lines), `SalesforceBulkClient.cs` (36 of 378). Anything defined as a constant,
   field list, endpoint string or property is invisible to search results.
2. **Chunks are often too long for the embedder.** 72 of 219 chunks (33%) exceed ~500 tokens,
   the longest methods are 200-250 lines (7-9 KB). One vector for a 200-line method is diluted,
   and Jina v2 was trained at 512 tokens.
3. **Noise files are indexed.** 12+ chunks are ARM deployment profile JSON
   (`profile.arm.json`), plus `launchSettings.json`, `serviceDependencies*.json`. They match
   config-style questions and add nothing.
4. **Sibling repos compete.** `mes-repo` and `qms-repo` share class and method names. Unfiltered
   search loses ~0.05 MRR and pushes right answers out of the top 10. The question text often
   names the repo ("QMS ...") but search ignores it.
5. **Vocabulary mismatch is unsolved.** Failures like "contract" vs `IAzureRepository`,
   "manipulated" vs `BuildJobs`, "station mappings" vs `GetStationsAsync` need either a reranker
   or natural-language descriptions of each chunk.
6. **Results are truncated.** `search()` returns only the first 15 lines (`SNIPPET_LINES`) of
   each chunk, so the agent often cannot see the answer. Context is only the class summary.
7. **Scoring is crude.** Unweighted RRF (k=60) over two lists of 30; no score threshold, no
   per-file diversity, no reranker, no use of the repo named in the query.
8. **Keyword side is thin.** Query is stop-word-stripped but not identifier-split or expanded;
   no synonyms; stemming off.
9. **The eval itself is the biggest weakness.** Small, mostly one contributor, single-answer
   labels, no graded relevance, no end-to-end "did the agent answer correctly" test.

Smaller correctness/scale issues (from the first code review, still open): chunk ids can collide
(`repo:path:start_line`); indexer deletes old chunks before new ones are embedded (an Ollama
failure leaves files unsearchable); `get_file_hashes` scans every row; full FTS rebuild on every
change; failed files are not retried; namespaces are not part of symbols.

## 7. Roadmap (priority order, each step measured against the eval)

1. **Eval first.** 40+ human questions from 5+ people; allow multiple accepted answers; keep a
   real holdout; report bootstrap confidence intervals; add an end-to-end answer check later.
2. **Fix searchability of members.** Emit fields/constants/properties as their own small
   "members" chunk per class (kind `members`, a normal result), keep the summary context-only.
3. **Chunk size.** Cap embedded text (~400-500 tokens); split long methods on statement/block
   boundaries, keep a header with symbol + signature in every piece; or embed a signature+doc
   "stub" per method plus body pieces, deduplicated to one result per method.
4. **Better chunk text.** Add namespace and class to the header, drop `repo:`/`language:` lines
   from the embedded text if they hurt, include a short natural-language description (below).
5. **Generated descriptions.** One local-LLM sentence per method/class ("Writes the run status
   to the MES table"), embedded and keyword-indexed. Targets the vocabulary-mismatch misses.
6. **Reranker.** Cross-encoder on the top 30-50 candidates (sentence-transformers or ONNX;
   Ollama has no native rerank endpoint). Target: natural-language R@1.
7. **Repo-aware routing.** Aliases in `repos.yaml` ("QMS", "MES"); if the query names one,
   filter or strongly prefer it; always return `repo` in results; expose a repo filter in the
   MCP tool.
8. **Result shaping for agents.** Return whole chunks (cap), parent summary as context, a
   "get neighbors / expand" tool, per-file result cap.
9. **Index hygiene.** Exclude ARM/launchSettings/serviceDependencies JSON by default; add
   grammars for other languages in the repos (TypeScript, SQL, Python) and heading-aware
   Markdown.
10. **Model decision.** Qwen3-0.6B vs Jina v2 is not settled (0.544 vs 0.604 MRR on 16
    questions). Also consider Qwen3-Embedding-4B/8B (Apache-2.0). Decide only after step 1.
11. **GitHub sync** (see `docs/github-sync-plan.md`): clone manager, diff-based incremental
    updates, webhooks + scheduled reconcile, safe swap, freshness metadata.

## 8. Operational notes

- Branch `DHernandez_Dev`; local commits only, nothing pushed. Remote `origin` is a personal
  GitHub repo (`davidhndzBR/GitVectorSearch`). `data/` was committed earlier and is still in
  earlier history; untracked since commit `0ce03bd`. History not rewritten.
- `evals/template/david.csv`, `matilda.csv` (real colleague input) are committed.
- Forced re-index timings: Qwen3 ~22 min for both repos, Jina v2 ~7 min.
- Ollama models in use: `qwen3-embedding:0.6b`, `ordis/jina-embeddings-v2-base-code`;
  `hf.co/jinaai/jina-code-embeddings-0.5b-GGUF:Q8_0` is installed but unusable in Ollama.
- Licenses: Qwen3-Embedding and Jina v2 code are Apache-2.0; jina-code-embeddings-0.5b is CC BY-NC.

## 9. Update 2026-11-02 (retrieval review + phase 1 tooling)

Review findings and what changed on branch `feat/eval-hygiene-fast-loop` (nothing committed yet;
the working tree also still holds the earlier uncommitted work listed by `git status`).

Corrections to section 6/8 and the review:
- The ~22 min Qwen3 rebuild is **hardware, not a bug**: i7-10510U laptop, no GPU, one Ollama
  slot, ~60 tokens/s (measured: a 427-token chunk takes ~7 s, and a batch of 16 takes 16x one).
  Batching and `num_ctx` do not help. The answer is to embed less, which is the new cache.
  Consequence for phase 2: local-LLM chunk descriptions will also be slow on this machine
  (a 7B model on this CPU is a few tokens/s); plan for a GPU box, a small model, or an
  in-tenant Azure endpoint (policy question for the owner).
- The two headline results (Qwen3 0.544, Jina v2 0.604 MRR, context-only) have no saved JSON.
  `evals/results/human_*` are the **pre**-context-only runs (0.475 / 0.430). Re-run and diff with
  `eval-diff`; do not compare an old run to a new one across a settings change (the first
  `eval-diff` example, Jina 0.430 -> Qwen3 0.551, mixes the model change with context-only).
- c003 (expects `IAzureRepository.cs`) can never pass while interfaces are context-only. It is now
  reported as an UNREACHABLE LABEL; excluding it, human R@10 is 0.93 (not 0.88).

New tooling (see `docs/eval-plan.md`): auto-saved runs with git sha/settings/question hashes,
MRR bootstrap intervals, R@20, `eval-diff` (paired), `eval-lint`, unreachable-label detection,
`evals/synthetic.yaml` (84 paraphrase-adversarial questions, 19 holdout), embedding cache,
`CODESEARCH_DATA_DIR` / `CODESEARCH_REGISTRY` overrides, `repos.stress.yaml`.

Reference numbers on the live Qwen3 index (limit 20, repo-filtered, saved under
`evals/results/runs/`): synthetic MRR 0.607 [0.53-0.70], R@10 0.90; human MRR 0.551
[0.35-0.75], R@10 0.88. The synthetic set lands close to the human difficulty (drafts were ~0.77),
so it is usable as a more sensitive stand-in, still not a replacement for human questions.
