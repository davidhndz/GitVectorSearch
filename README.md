# code-search

Semantic and keyword search over git repositories, built to answer questions like "where do we write the run
status to the database?" with the right function, its code, and a file and line citation.

Tree-sitter splits code into functions and classes, a local Ollama model (`qwen3-embedding:0.6b`) embeds them,
LanceDB stores the vectors and a keyword index, and an MCP server lets Claude (or another MCP client) search and
read the code. Indexing and embedding run on your machine. The code that search and read return **does** go into
the chat client's conversation.

Status as of 2026-12-07. This describes the `github-signin` branch unless another branch is named.

## Where we want to end up

A shared code search for a whole GitHub organization:

- A **GitHub App** on the organization tells us about repositories and pushes, with no files added to any repo.
- Repositories are **discovered and indexed automatically**, and stay current within minutes of a push.
- People **sign in with GitHub** and only ever see repos they can already open.
- Code is **read live from GitHub** with the person's own sign-in. Search runs on our protected index.
- The **embedding model is a choice**: local by default, with OpenAI as an option where policy allows it.

The index still holds each chunk's code and vectors, so it must be protected like source code. Reading from GitHub
removes the need to keep repository copies for *showing* code, not the need to protect the index.

## What works today

| Capability | State |
|---|---|
| Hybrid search over C#, Python, JavaScript, TypeScript | **Working**, measured |
| Incremental indexing of local checkouts | **Working**. Run by hand; nothing refreshes it |
| Several repos in one index | **Working**. 9 repos, 2,823 chunks, last indexed 2026-11-25 |
| MCP server over stdio (`search_code`, `read_code`, `get_outline`, `list_repos`) | **Working** |
| MCP server over HTTP | **Proof of concept**, no login, public code only |
| GitHub sign-in through a GitHub App (device flow) | **Proof of concept**, command line |
| List the repos of an organization or account that you can access | **Proof of concept**, command line |
| Read files and chunks from GitHub and check them against the index | **Proof of concept**, command line |
| Docker package for one colleague (`docker-package` branch) | **Built**, waiting for approval to share |
| Comparison with the GitHub plugin (`github-eval` branch) | **Done** |
| Access filtering and login inside the MCP server | Not built |
| `read_code` served from GitHub | Not built |
| Crawling an organization and indexing what it finds | Not built (planned) |
| Automatic indexing on push | Not built (planned) |
| OpenAI embeddings | Not built (planned) |

249 tests pass on this branch.

### GitHub: what has been shown, and its limits

- **Sign-in and listing.** Through the App on a personal account, and against the BobrickInc-BITDev organization
  through the GitHub CLI login (development only). The App is not installed on the organization yet.
- **Reading chunks.** As of 2026-12-02, 64 of 64 sampled files from 8 repos matched the index byte for byte
  (allowing for line endings). `mes-repo` matched 0 of 8 because it had been indexed from a commit that was never
  pushed. A shared index must be built from commits that exist on GitHub.
- **Not protected yet.** The MCP server asks nobody to sign in. `github-search` filters after searching, and both
  the server instructions and the "Unknown repo" error name every indexed repo.

Details: [docs/project-summary.md](docs/project-summary.md).

## Roadmap

Milestones are in suggested order. 1 and 2 need nothing from the organization, and so does the offline part of 4.

### 0. Tidy up
- [ ] Bring `main` up to date with `github-signin`, then decide on `docker-package` and `github-eval`
- [ ] Re-index from pushed commits (`mes-repo` in particular)

### 1. OpenAI embeddings (optional backend)
- [ ] Get approval first: this sends **all indexed code and every query** to OpenAI
- [ ] Add an `openai` profile in `config.py` and a backend in `embed.py`, next to `ollama` and `llama-server`
- [ ] API key from an environment variable or secret store, never from a file in git
- [ ] Handle rate limits, and split or truncate chunks over the model's input limit
- [ ] Its own index folder, since vectors from different models cannot be mixed
- [ ] Compare with Qwen3 on the same question sets (quality, speed, cost) before choosing a default
- [ ] Update the "code never leaves your machine" wording in the CLI help

*Done when:* switching `CODESEARCH_PROFILE` builds and searches a separate index, with a saved comparison run.

### 2. Access control in the MCP server
- [ ] Filter `search_code`, `read_code`, `get_outline` and `list_repos` by the person's GitHub access
- [ ] Filter inside the search, not after it
- [ ] Stop the instructions and error messages naming repos the person cannot see
- [ ] Cache permissions briefly (5 to 15 minutes) and fail closed

### 3. Shared server with sign-in
- [ ] Sign-in for remote clients: the server issues its own token and keeps the GitHub token to itself
- [ ] Secure token storage and refresh
- [ ] Serve `read_code` from GitHub

### 4. Crawl repositories and keep them indexed
- [ ] List every repo of an organization or account through the App
- [ ] Skip archived, forked, empty and oversized repos; support an opt-out topic
- [ ] Clone or fetch, index only what changed, delete the temporary copy
- [ ] Job queue and a single worker, with retries and crash recovery
- [ ] Honest freshness: do not advance the indexed commit when files failed
- [ ] React to pushes (App webhook), with a scheduled check for anything missed

Design: [docs/sync-implementation-plan.md](docs/sync-implementation-plan.md). It predates two decisions: it
describes an allowlist and an organization webhook, which are replaced by "index everything, through the App".
It also keeps checkouts on disk, where the newer idea is a temporary copy.

### 5. Pilot
- [ ] Secret scanning before anything is embedded
- [ ] Deploy with Docker Compose on an always-on server
- [ ] Measure embedding speed there (about 2 s per chunk on a CPU laptop today)
- [ ] Small group of users and repos, with monitoring and a runbook

### Later
- Repo routing, so search stays accurate across many repos when none is named
- SQL, HTML, CSS, Razor, Vue/Svelte and Markdown chunking
- Stop indexing config JSON noise
- Cross-encoder reranker; generated summaries for each function
- Unique chunk ids; a `find_symbol` tool
- Incremental keyword-index updates and table compaction
- More real questions from colleagues, to measure quality on our own code

## Decisions needed from others

| Who | Question |
|---|---|
| Organization owner | Install the GitHub App (read-only) on BobrickInc-BITDev? |
| Management / data governance | May all organization code be indexed and sent to Claude? To OpenAI for embeddings? |
| IT | Can we have an always-on server, reachable by users and by GitHub, ideally with a GPU? |
| Later | Move the App from a personal account to the organization |

## How it works

1. **Chunk.** One chunk per function, method or class (large classes also get a signature summary). Top-level code
   becomes `module` chunks. Languages without a grammar here are split into 60-line windows.
2. **Index.** Chunks are embedded and stored with a keyword index over split identifiers. Indexing is incremental
   by file hash and cached by text, and new vectors are made before old ones are replaced.
3. **Search.** Vector and keyword hits are fused (reciprocal rank fusion), with test code ranked lower. An agent
   can pass rewordings, guessed identifiers and a hypothetical snippet.
4. **Serve.** The MCP server returns compact text: hits with the top hit's code, then exact code by symbol.

| Language | Chunking | Measured on |
|---|---|---|
| C# | functions, methods, constructors, class summaries | 19 human questions, 2 real repos |
| Python | functions, methods, class summaries, module code | 90 blind questions, 3 public repos |
| JavaScript / TypeScript (incl. JSX/TSX) | functions, arrow bindings, classes, TS types, JSDoc, module code | 96 blind questions, 4 public repos |
| anything else | 60-line windows | not measured |

## Quick start

Prerequisites: Python 3.10+, git, and [Ollama](https://ollama.com) running locally.

```powershell
ollama pull qwen3-embedding:0.6b
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[mcp]"
```

List your repos in `repos.yaml` (name, local path, one-line description). The committed paths are one machine's, so
change them. Then index and search:

```powershell
.venv\Scripts\codesearch.exe index --all
.venv\Scripts\codesearch.exe search "where do we write the run status" --repo mes-repo
```

Use it from Claude Desktop: [docs/mcp.md](docs/mcp.md). Re-run `index --all` after pulling changes.

GitHub proof of concept (needs your GitHub App's client ID, or `--gh` for development):

```powershell
.venv\Scripts\codesearch.exe github-repos --org YOUR_ORG --client-id YOUR_CLIENT_ID
```

`github-fetch` reads part of a file from GitHub, and `github-search` searches and verifies the hits there.

Tests (no Ollama needed): `.venv\Scripts\python.exe -m pytest -q`

## Results in brief

Small samples. Treat a difference of one or two questions as noise.

**Against grep** (same model; the other agent searches and reads files itself):

| Trial | Correct: grep | Correct: code-search | Tokens read | Estimated cost |
|---|---|---|---|---|
| 8 QMS questions in one session, two orders | 13 / 16 | 14 / 16 | -38% | -26% |
| 19 human questions, fresh session each | 16 / 19 | 18 / 19 | -12% | about equal |
| 40 public Python questions, fresh session each | 38 / 40 | 40 / 40 | -8% | +22% |

The gain over grep is mainly efficiency in longer sessions, not accuracy.

**Against the GitHub plugin** (run on 2026-11-30, `github-eval` branch):

| Questions | code-search | GitHub plugin | Cost |
|---|---|---|---|
| 19 written by colleagues | 17 / 19 | 13 / 19 | $0.83 vs $2.86 |
| 40 generated | 40 / 40 | 31 / 40 | $1.40 vs $6.52 |

The 40 generated questions are our own set and settings were tuned on them, so the 19 human questions are the more
credible line. The two comparisons were graded in separate runs, so do not compare their numbers with each other.

**Retrieval alone** (one search, no rewrites): MRR 0.62 on 90 Python questions and 0.63 on 96 JS/TS questions.
Read [docs/HANDOFF.md](docs/HANDOFF.md) before quoting any of this.

## Layout and documents

```
src/codesearch/   chunker, embed, store, search, indexer, mcp_server, github_auth, github_access, evaluate, cli
tests/            unit tests
repos.yaml        the repos to index
evals/            question sets, prompts, saved results
scripts/          chunking checks, eval runners, agent trials, experiments
docs/             see below
```

| Document | What it covers |
|---|---|
| [docs/project-summary.md](docs/project-summary.md) | Presentation summary, GitHub sign-in in detail (2026-12-02) |
| [docs/sync-implementation-plan.md](docs/sync-implementation-plan.md) | Auto-indexing design |
| [docs/mcp.md](docs/mcp.md) | MCP server setup, stdio and HTTP |
| [docs/HANDOFF.md](docs/HANDOFF.md) | Engine internals and eval caveats (2026-11-23, older than the GitHub work) |
| [docs/eval-plan.md](docs/eval-plan.md) | How evaluation works |
| [docs/github-sync-plan.md](docs/github-sync-plan.md) | Superseded plan, kept for its search-quality ideas |

Branches: `main` (engine), `github-signin` (GitHub work and docs), `docker-package` (packaging), `github-eval`
(plugin comparison).
