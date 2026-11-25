# code-search: hand-off

Rewritten 2026-11-23 for whoever picks this up next. Read the README first, then this file; details are in
`docs/eval-plan.md` (how evals work), `docs/mcp.md` (the MCP server) and `docs/github-sync-plan.md` (not built).

## 1. What this is

A local hybrid (vector + keyword) code search over git repos, exposed to Claude Desktop (or any MCP
client) as four tools. A model asks a question in plain language, gets back ranked code chunks, reads
the code it needs and answers with file and line citations. Embeddings run in local Ollama
(`qwen3-embedding:0.6b`); the MCP client is the only place code goes, and that is a policy question (section 6).

Indexed live (`repos.yaml`): `mes-repo` (InteGr8_MES) and `qms-repo` (InteGr8_QMS), both C# Azure Functions
that sync Infor CSI (SyteLine) data to other systems. 219 chunks in total.
Public repos used to test Python and JS/TS are listed in `evals/corpus.md`.

## 2. Architecture (`src/codesearch`)

| Module | Role |
|---|---|
| `config.py` | All constants, embedding profiles (`CODESEARCH_PROFILE`), and the `CODESEARCH_DATA_DIR` / `CODESEARCH_REGISTRY` overrides used by every experiment index. Only `qwen3` is in use; the Jina profiles remain as options. |
| `registry.py`, `files.py` | Read `repos.yaml`; list indexable files via `git ls-files` with extension, directory, glob, size and minified-file filters. |
| `languages.py`, `chunker.py` | Tree-sitter chunking driven by one `LanguageConfig` per language: C#, Python, JavaScript, TypeScript (and TSX). Everything else is 60-line windows. |
| `embed.py`, `embedcache.py` | Ollama embeddings; a SQLite cache keyed by model + exact text, so a re-index only embeds changed chunks. |
| `store.py`, `tokens.py` | LanceDB table and keyword index over identifier-split text. |
| `indexer.py` | Incremental indexing by file hash (`--force` rebuilds). |
| `search.py` | Vector + keyword lists fused by reciprocal rank fusion; test-path demotion; class summaries and interfaces are context only; multi-query search from rewrites. |
| `mcp_server.py` | stdio MCP server: `search_code`, `read_code`, `get_outline`, `list_repos`. The repos are listed in the server instructions so a model skips a `list_repos` call. |
| `evaluate.py`, `eval_import.py`, `agent_eval.py` | Retrieval eval (recall@k, MRR with bootstrap intervals, unreachable-label detection), colleague CSV import, and the scoring and telemetry for the headless-agent trial. |
| `cli.py` | `repos`, `index`, `search`, `eval`, `eval-lint`, `eval-diff`, `eval-import`. |

`data*/` folders are git-ignored (they hold chunks of source code). Chunk ids are `repo:path:start_line`.

## 3. How to run

See the README for setup. Common tasks:

```powershell
.venv\Scripts\codesearch.exe index --all            # incremental; --force after a chunker change
.venv\Scripts\codesearch.exe search "how do we get a token" --repo mes-repo
.venv\Scripts\python.exe -m pytest -q               # 213 tests, no Ollama needed
.venv\Scripts\python.exe scripts\mcp_smoke.py "your question"   # real stdio MCP round trip
```

Experiment indexes (never touch the live `data/`):

```powershell
$env:CODESEARCH_DATA_DIR="data-js"; $env:CODESEARCH_REGISTRY="evals/registries/js.yaml"
codesearch index --all --force          # ~2,000 chunks took over an hour on this laptop
python scripts\eval\js_eval_all.py TAG  # saves one run per question file under evals/results/runs/
```

Agent trial (needs `claude auth login` once; spends your Claude usage, about $0.04 per question):
`python scripts\agent\agent_trial.py run --label NAME --questions evals\questions\js\agent40.yaml --arms mcp`,
then `scripts\agent\js_agent_report.py NAME` for a per-query HTML report.

Changing a chunker? Prove nothing else moved: `scripts\chunking\snap_chunks.py` snapshots every chunk
(and the text that would be embedded) before and after; `--diff` must report the other languages identical.

## 4. Evaluation: what exists and what it proves

| Set | Where | Size | What it is |
|---|---|---|---|
| Human questions | `evals/questions/contributed.yaml` | 19 (11 David, 8 Matilda) on mes/qms | The credible set for the real repos, still small. |
| Synthetic | `evals/questions/synthetic.yaml` | 84 | Paraphrase-adversarial, model-written, for telling changes apart. |
| Python blind | `evals/questions/python/` | 90 + 6 hidden | Three public repos; blind writers under a frozen prompt (`evals/prompts/`). |
| JS/TS blind | `evals/questions/js/` | 96 | Four public repos; labels are line ranges so they hold while the chunker changes. |

Headline numbers (one search per question, no rewrites, repo-filtered; not comparable across rows
because the sets and labels differ):

| Set | MRR | R@1 | R@5 | R@20 |
|---|---|---|---|---|
| C# human (n=16, earlier; 0.55 before the ranking defaults, 0.64 after) | 0.64 | | | R@10 0.88 |
| Python (90) | 0.62 | 0.49 | 0.82 | 1.00 |
| JS/TS (96) | 0.63 | 0.50 | 0.81 | 0.97 |

JS/TS by repo (MRR): express 0.79, axios 0.69, bulletproof-react 0.58, angular-realworld 0.47.

Agent trials (headless Claude Code using only the MCP tools, each question in a fresh session), reports in
`evals/results/agent/<label>/report.html`:
- `js40final`: 40 JS/TS questions, 40 correct, median 1 tool call, about $0.04 each. 21 of 42 first
  attempts had been rejected because `alternatives`/`identifiers` were sent as strings; rewording the tool
  descriptions (per-argument "JSON array of strings" text) took that to 0 of 22 (`js40` vs `js40b`).
- Grep-and-read agent vs the MCP tools, same model and prompt (`evals/results/agent/<label>/report.html`):
  - `qms8` (qms-repo, 8 questions in one continuous session per arm, two orders): correct 13/16 vs 14/16;
    tokens read -38%, est. cost -26%, tool calls -51%. The headline, since it is how the tool is really used.
  - `human2` (mes + qms, 19 questions, a fresh session per question): correct 16/19 vs 18/19; tokens -12%,
    cost about equal, tool calls -31%.
  - `py40` (3 public Python repos, 40 questions, fresh sessions): correct 38/40 vs 40/40; tokens -8%, est. cost +22%.
  - Fresh-session trials understate the gap: the MCP agent called `list_repos` at the start of 32 of 40 (py40)
    and 18 of 19 (human2) sessions even though the repos are in the server instructions, and those runs read
    about 9k more tokens. A continuous session pays that once.
  - In `qms8` the saving was front-loaded (grep explored with many calls on the first questions) and
    the conversation context at question 8 was about 16% smaller with MCP (42k vs 50k, mean of both orders; one
    order showed no difference). Eight questions cannot show whether the saving compounds in a long session.
  - `human1` is not used: its grep arm had extra tools attached mid-run, which inflated its token counts.

What the numbers do not prove: the public-repo questions are model-written and the agent trial saturates (an
agent that retries and reads code gets almost everything), so ranking quality is better judged by the
no-rewrite recall above. Only 19 questions exist on your own repos, from two people; one question is
about 5 points. Do not quote a gain smaller than the bootstrap interval (about plus or minus 0.2 at n=16).

## 5. Decisions already made (do not redo without new evidence)

- **Model:** Qwen3-Embedding-0.6B. Jina v2 code was not clearly better within the noise at n=16 and is a
  community upload; `jina-code-embeddings-0.5b` cannot be served by Ollama and is non-commercial.
- **Class summaries and interfaces are context only** (full weight cost 0.05 to 0.09 MRR); TS interfaces are
  emitted as kind `type` so they stay searchable.
- **Ranking defaults:** keyword lists at 0.5, test-folder chunks at 0.5. Keyword weight above 1 hurt;
  a symbol boost only helped when identifier guesses were supplied (kept out of the defaults).
- **No LLM and no reranker in the server.** The chat model is the query rewriter. A cross-encoder rerank
  experiment exists (`scripts/experiments/ce_eval.py`, plus the LLM-rerank ceiling in `rerank_eval.py`) but
  nothing from it is in `search.py` and its outcome was never written down; to revisit it, re-download the
  reranker model (the old local copy was deleted in the cleanup) and regenerate the candidates.
- **JS/TS first-class idioms** (arrow-function bindings, `X.prototype.f = function`, wrapper calls such as
  `memo(...)`, JSDoc, decorators) are handled generally, not per framework; `*.d.ts` is not excluded
  because some libraries' public API lives there.
- **Oversized module code is cut into ~1.5k-character blocks** (Python and JS/TS, `CODESEARCH_SPLIT_MODULES=0`
  turns it off): it fixed the Material Tracking config questions (0.08 to 0.46 MRR) and lifted THRS, with C# and
  all other chunks byte-identical. Sub-chunks for very long functions were tried and rejected (no gain over
  modules alone, worse when no repo is named). See `evals/results/chunk_split.md`.
- Tuning-run results from these experiments were deleted in the 2026-11 cleanup (they are in git history);
  the table in `docs/eval-plan.md` and `evals/results/boost_sweep.csv` keep the conclusions.

## 6. Open problems, most important first

1. **The live index is stale and nothing refreshes it.** Built 2026-11-02 at mes `bd0bb3f5`; mes has moved
   since. Re-run `codesearch index --all`. The sync design is only written down (`docs/github-sync-plan.md`).
2. **Single user, local only.** Needs Ollama and a local index per person; embedding is about 2 s per chunk on
   the CPU laptop (a large repo takes hours). There is no shared server or access control.
3. **Data governance is unchecked.** The MCP tools return source into the chat client's context. Get sign-off
   from whoever owns that policy before anyone else uses it, and decide who may index which repos.
4. **Thin evidence on your own code.** Two repos, 219 chunks, 19 questions from two people. Collect 15 to 20 more
   real questions (`evals/template/`), run `codesearch eval-import`, then repeat an agent trial on mes/qms.
5. **Coverage gaps.** SQL (the MES repo has stored procedures), HTML, CSS, Razor, Vue/Svelte and Markdown are
   not chunked structurally. Config JSON (ARM profiles, `launchSettings.json`) is still indexed as noise
   (37 of 119 qms chunks are line-window fallbacks, mostly JSON).
6. **Carried from the 2026-11-02 review, not re-checked since:** fields and constants inside large C# classes are
   only in context-only summaries; many chunks exceed 500 tokens; chunk ids can collide; namespaces are not part
   of symbols. (Fixed 2026-11-25: the indexer used to delete a changed file's chunks before embedding the new
   ones, so an Ollama failure left it unsearchable. It now embeds first and only then swaps, see
   `store.replace_files`; a failed file keeps its old chunks and is retried next run.) Still open: the repo's
   "last indexed" time and commit advance even when some files failed, so freshness can over-report.

## 7. Suggested next steps

1. Re-index mes and qms; add the questions in 6.4 and report the MCP trial on real code.
2. Governance sign-off (6.3), then a shared or scheduled index (6.1, 6.2).
3. SQL grammar for the stored procedures, then HTML/CSS and `.vue`/`.svelte` via the HTML grammar and
   `Parser.included_ranges` (embedded script and style ranges).
4. Exclude config JSON by default; add repo-name routing ("QMS ..." in the question prefers `qms-repo`).

## 8. Operational notes

- Remote `origin` is a personal GitHub repo (`davidhndzBR/GitVectorSearch`); `main` is the integration branch.
- `evals/template/david.csv` and `matilda.csv` are real colleague input and are committed.
- Raw agent-trial event streams (`evals/results/agent/**/*.jsonl` except `summary.jsonl`) contain source code and
  are git-ignored; `report.html`, `runs.csv` and `summary.jsonl` are tracked and contain no code.
- Ollama model in use: `qwen3-embedding:0.6b` (Apache-2.0). Machine: CPU only, about 60 tokens/s, one Ollama slot,
  so batching does not help; the embed cache is what makes re-indexing cheap.
