# code-search

Semantic and keyword search over your own git repositories, built to answer questions like
"where do we write the run status to the database?" with the right function and its code.
Everything runs locally: Tree-sitter splits code into functions and classes, Ollama embeds them
(`qwen3-embedding:0.6b`), LanceDB stores vectors and a keyword index, and a local MCP server lets Claude
Desktop (or any MCP client) search and read the code. No code leaves the machine through this tool.

## How it works

1. **Chunk.** Each source file is split by Tree-sitter into one chunk per function, method or class
   (large classes also get a signature summary). Top-level code becomes a `module` chunk. Languages without
   a grammar here are split into 60-line windows.
2. **Index.** Chunks are embedded and stored with a keyword index over split identifiers. Indexing is
   incremental by file hash and cached by text, so a re-index only embeds what changed.
3. **Search.** Vector and keyword hits are fused (reciprocal rank fusion), with test code ranked lower and
   class summaries used only as context for their methods. An agent can pass rewordings, guessed
   identifiers and a hypothetical snippet to improve recall.
4. **Serve.** The MCP server (`search_code`, `read_code`, `get_outline`, `list_repos`) returns compact text:
   hits with the top hit's code, then exact code by symbol on request.

## Languages

| Language | Chunking | Measured |
|---|---|---|
| C# | functions, methods, constructors, class summaries | human questions on two real repos (n = 19) |
| Python | functions, methods, class summaries, module code | 90 blind questions, 3 public repos |
| JavaScript / TypeScript (incl. JSX/TSX) | functions, arrow-function bindings, classes, TS types, JSDoc, module code | 96 blind questions, 4 public repos |
| anything else | 60-line windows | no |

HTML, CSS, SQL, Razor and Vue/Svelte files are not chunked structurally yet.

## Quick start

Prerequisites: Python 3.10+, [Ollama](https://ollama.com) running locally, and git.

```powershell
ollama pull qwen3-embedding:0.6b
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[mcp]"

# 1. list your repos in repos.yaml (name, local path, one-line description)
# 2. index them (embedding is CPU-bound: expect roughly 2 s per chunk without a GPU)
.venv\Scripts\codesearch.exe index --all
# 3. search
.venv\Scripts\codesearch.exe search "where do we write the run status" --repo mes-repo
```

Use it from Claude Desktop: see [docs/mcp.md](docs/mcp.md). Re-run `codesearch index --all` after pulling
changes; the index records the commit it was built from and does not refresh itself.

Tests (no Ollama needed, they use a fake embedder): `.venv\Scripts\python.exe -m pytest -q`

## Layout

```
src/codesearch/     the package: chunker, languages, embed, store, search, indexer, mcp_server, evaluate, cli
tests/              unit tests
repos.yaml          the repos to index (live registry)
docs/               HANDOFF.md (start here), eval-plan.md, mcp.md, github-sync-plan.md
evals/
  questions/        question sets: real (contributed), synthetic, python/, js/
  prompts/          frozen prompts used by the blind question writers and the agent trial
  registries/       repo lists for the experiment indexes (python, js, stress)
  experiments/      query-rewrite and rerank experiment inputs
  template/         CSV template for colleagues to contribute questions
  corpus.md         the public repos used for the Python and JS/TS evals, with commits
  results/          saved eval runs and agent-trial reports
scripts/
  chunking/         dry runs and the chunk snapshot/diff used to prove a change moved nothing else
  eval/             build question sets, run them, compare runs
  agent/            the headless-agent MCP trial and its reports
  experiments/      ranking-weight, rewrite, rerank and cross-encoder experiments
  mcp_smoke.py      end-to-end MCP check over real stdio
```

## Results in brief

### Lower token use: Claude with the MCP tools vs Claude with grep

One continuous chat per arm, the way the tool is used day to day: the same model (Sonnet) was asked 8
qms-repo questions one after another in a single session, in two different orders (16 answers per arm).
The grep arm had Grep, Glob and Read over the checked-out repo. The MCP arm had only this tool's four
tools. An answer counts only if the cited file and symbol match the labeled one.

| | grep + read | code-search MCP | change |
|---|---|---|---|
| Correct answers | 13 / 16 (81%) | 14 / 16 (88%) | +1 |
| Tokens read | 1.53M | 0.94M | **-38%** |
| Estimated cost | $1.15 | $0.86 | **-26%** |
| Tool calls | 43 | 21 | **-51%** |
| Agent time | 220 s | 174 s | -21% |

- **Session start.** A session pays the repo-list call once, not per question. Trials that open a fresh
  session for every question pay it each time, so they show a smaller gap: -8% tokens on 40 public Python
  questions and -12% on 19 mes/qms questions.
- **Context stays smaller.** Search returns the top hit's code in one reply, so there are fewer and smaller
  tool results. By the 8th question the MCP session started with about 16% less context on average.
- **Accuracy.** The MCP arm was as accurate or better in every trial, but a one-question difference is
  within noise.
- **Caveats.** Eight questions is a short session and one model was used. Cost is Claude Code's
  API-equivalent estimate. Per-query reports: `evals/results/agent/qms8/report.html` (this trial),
  `py40/` and `human2/` (fresh session per question).

With an agent writing its own query rewrites, 40 of 40 JS/TS questions were answered correctly in 1 to 2
tool calls (about $0.04 each); see `evals/results/agent/js40final/report.html`.

### Retrieval quality without an agent

Blind questions (written by a model that saw the code but not the search system, about 25% held out by
hash), one search per question, no query rewrites:

| Set | Questions | MRR | R@1 | R@5 | R@20 |
|---|---|---|---|---|---|
| Python (3 repos) | 90 | 0.62 | 0.49 | 0.82 | 1.00 |
| JavaScript/TypeScript (4 repos) | 96 | 0.63 | 0.50 | 0.81 | 0.97 |

Read [docs/HANDOFF.md](docs/HANDOFF.md) for the caveats before quoting any of these.
