# GitHub Sync Plan

> **Superseded 2026-11-30:** the sync design (phases 1 to 4 below) is replaced by the detailed plan in
> `docs/sync-implementation-plan.md`. The "Related search-quality work" section further down is still the
> list of ideas it was; it is not part of the new plan.

How `code-search` will crawl production GitHub repos and keep the vector/FTS index up to date.

## Principle

The indexer already works from a local git checkout (`git ls-files`, file hashes, incremental
merge-insert). Keep it that way. Add a layer that **maintains the checkouts**; do not fetch file
contents through the GitHub API.

## Phase 1: Clone manager and pull-based sync

- Extend `repos.yaml` with `url`, `branch`, and an optional `path` override. Checkouts live under
  `data/checkouts/<name>` (shallow clone or bare mirror + worktree).
- Add `codesearch sync <repo>`: `git fetch` -> fast-forward to `origin/<branch>` -> incremental index.
- Auth: GitHub App (preferred for org repos, read-only Contents permission) or fine-grained PAT.
  Read the credential from an env var or secret store. Never store it in `repos.yaml`.
- Fast path: `git diff --name-status <last_indexed_sha>..HEAD` to find changed/renamed/deleted
  files instead of hashing the whole tree. Fall back to a full hash scan when the last SHA is
  unknown or no longer reachable (force-push).

## Phase 2: Triggering updates

Run both; each covers the other's failure mode.

1. **Webhooks (latency).** Small FastAPI endpoint receives GitHub `push` events, verifies the HMAC
   signature, ignores non-default branches, and enqueues `sync <repo>`.
2. **Scheduled reconcile (correctness).** Every 1-6 hours, cron / Windows Task Scheduler runs
   `codesearch sync --all`. Catches dropped webhooks.

If no public endpoint is possible: poll `git ls-remote` per repo every few minutes and only fetch
when the SHA changed.

## Phase 3: Safe updates

- Per-repo lock so webhook and cron runs cannot index the same repo concurrently.
- ~~Embed first, then swap per file~~ Done 2026-11-25 (`store.replace_files`): a failed or interrupted run keeps
  each file's old chunks, and a crash mid-swap is detected by `get_file_hashes` and repaired next run.
- Store indexed SHA, status (indexing / ok / failed) and timestamp per repo so the MCP server can
  report freshness ("indexed 12 min ago at `abc123`").
- Run LanceDB `optimize()` / compaction periodically (many small merge-inserts fragment the table).
- Embedding cache keyed by `sha256(embed_text)` so reformatting or moving code does not re-embed
  unchanged chunks.
- Replace `get_file_hashes` (scans every chunk row) with a small `files` table.
- Update the FTS index incrementally instead of a full rebuild.

## Phase 4: Scale and operations

- Index the default branch only. If PR branches are ever needed, key chunks by `(repo, ref)`.
- Auto-discover repos: list an org through the API, filter by topic (e.g. `indexed`), skip
  archived repos and forks.
- Secrets: skip `.env`, key files, etc.; consider a secret scanner before embedding, since chunks
  are returned to an agent.
- Permissions: if some repos are restricted, the MCP layer filters on the `repo` column by caller
  identity.
- MCP tools: `search_code`, `get_chunk` (with context expansion), `list_repos` (with freshness),
  `find_symbol` (exact lookup).

## Related search-quality work (tracked separately)

Measure each against the eval set (`docs/eval-plan.md`) before and after.

- FTS currently indexes `embed_text`, whose `repo:/path:/symbol:/language:` header matches every
  chunk. Index `symbol` + `path` + `code` instead.
- Split identifiers (camelCase, snake_case, dotted) into extra FTS tokens.
- Chunk ids (`repo:path:start_line`) can collide; include symbol/kind or a content hash.
- Return full chunks (not 15 lines) plus parent-class/neighbor context.
- Cross-encoder reranker on the top 30-50 RRF candidates.
- LLM-generated one-line summary per class/method, embedded with the code.
- Per-file result cap / MMR; drop weak tail results.
- More tree-sitter grammars (TS/JS, Python, SQL), heading-aware Markdown, C# property accessors.

## Suggested order

1. Eval set (baseline numbers).
2. FTS text + identifier splitting, chunk ids, snippet size; re-measure.
3. Phase 1 (clone + sync) and safe-swap indexing.
4. Scheduled reconcile, then webhooks.
5. Reranker and generated summaries; measure each.
