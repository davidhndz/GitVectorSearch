# Auto-indexing plan: org webhook to a fresh index

Status: plan, nothing built yet. Written 2026-11-30. Supersedes the "Phase 1 to 4" part of
`docs/github-sync-plan.md` (that file stays for its notes on search-quality work).

Assumption this plan is built on: **an organization owner will let us register an org-level webhook (or install a
GitHub App) that receives `push` events for every repo in the org.** If that is refused, jump to section 12
(fallback: polling only). Everything except section 5 (the receiver) works the same either way.

---

## 1. Goal, scope and non-goals

**Goal.** When code lands on the default branch of an approved repo, the shared search index reflects it within
a few minutes, with no per-repo setup, no human steps, and no way for a failed run to make a file unsearchable.

**In scope**
- Receiving GitHub events, keeping local checkouts current, re-indexing what changed, reporting freshness.
- Deciding which repos are indexed (allowlist now, opt-in by topic later).
- Safe operation: locking, retries, crash recovery, secrets, monitoring, runbooks.
- A deployable server-side package (Docker Compose) for a VM.

**Not in scope (separate work, but this plan depends on them; see section 13)**
- How people connect to a shared server (remote MCP with authentication). HTTP mode exists but has no login.
- Per-user or per-group visibility of repos.
- Repo routing for hundreds of repos (search loses 0.1 to 0.45 MRR when no repo is named).
- Indexing pull-request branches. Default branch only.

**Design principles**
1. The indexer keeps working from a local git checkout (`git ls-files`, file hashes). We add a layer that
   maintains checkouts; we never fetch file contents through the GitHub API.
2. The webhook is a **hint, not the source of truth**. A missed or duplicated event must never corrupt or
   stall anything: a scheduled reconcile compares real commit ids and fixes drift.
3. One writer. All index writes go through a single worker process, one repo at a time.
4. Fail closed on authenticity (bad signature = reject), fail open on freshness (stale is better than down).

---

## 2. What the current code gives us, and what is missing

Read from the code on 2026-11-30:

| Piece | Today | Consequence for this plan |
|---|---|---|
| `indexer.index_repo(name, registry)` | hashes every collected file, compares with stored hashes, embeds only new/changed files, swaps chunks safely (`store.replace_files`), then rebuilds the keyword index and writes repo metadata | Reuse as is for v1. It is already incremental and crash-safe. |
| `files.collect_files` | `git ls-files` in `repo.path` | Needs a real working tree at the target commit, not a bare repo. |
| `store.build_fts_index` | rebuilds the keyword index over the **whole table** on every run that changed anything (`replace=True`) | Cost grows with the whole org, and a push storm means many rebuilds. Must be batched (section 7.4). |
| `store.get_file_hashes` | scans every chunk row of the repo | Fine to start; replace with a `files` table at scale (section 7.6). |
| `store.write_repo_meta` | `commit_sha`, time, counts. The commit and time advance **even when some files failed** | Freshness over-reports. Needs status and a success-only commit (section 7.2). |
| `embedcache` (SQLite) | text hash to vector, shared across runs | A re-seed after a chunker change only pays for changed text. Keep. |
| MCP server | opens the table on every call | It sees new data as soon as a write commits; no restart needed. Verify during the pilot (spike S3). |
| Embedding speed | about 2 s per chunk on the CPU laptop; THRS (118 chunks) took about 5 minutes uncached | The first seeding of an org is the real cost. Needs a throughput test and probably a GPU (section 9). |
| `registry.load_registry` | every entry needs an existing local `path` | Needs a GitHub-backed entry type (section 4.2). |

Missing entirely: webhook receiver, job queue, git sync, per-repo status, discovery, secret scanning, monitoring,
scheduled reconcile, server deployment.

---

## 3. Architecture

```
 GitHub org
   │  push / repository events (HMAC-signed HTTPS POST)
   ▼
 reverse proxy (TLS) ──► [ receiver ]  verify signature, dedupe, filter, enqueue, reply 202 fast
                              │
                              ▼
                        state.db (SQLite): repos, jobs, deliveries
                              ▲                        ▲
                              │                        │
 [ reconciler ] every 30 min: compares GitHub's head commit with our indexed commit,
                enqueues drift; nightly: discovery, compaction, integrity checks
                              │
                              ▼
                        [ worker ]  ONE process, one job at a time
                          1. git sync  checkouts/<org>__<repo>  (fetch, reset to origin/default)
                          2. secret scan on changed files
                          3. index_repo  (embed first, then swap)  ◄── Ollama (GPU if possible)
                          4. status + metadata, then "FTS rebuild due" flag
                              │
                              ▼
                        data/lancedb  (read by the MCP server)
```

Processes on the server, all in Docker Compose: `receiver`, `worker` (also runs the reconciler loop), `ollama`,
`mcp` (serving, covered elsewhere), `proxy` (Caddy or the company's gateway). Receiver and worker share
`state.db` and the `data/` and `checkouts/` volumes. The receiver never touches the index or git.

---

## 4. Data and configuration

### 4.1 `state.db` (SQLite, WAL mode; small, so it can live next to the index)

```
repos
  full_name        text primary key      -- 'acme/qms-api'
  name             text unique           -- short name used as the `repo` argument, see 4.3
  default_branch   text
  source           text                  -- 'allowlist' | 'topic'
  active           integer               -- 0 when archived, deleted, removed from allowlist
  indexed_sha      text                  -- last commit fully indexed with no failed files
  seen_sha         text                  -- newest commit we know exists on the default branch
  status           text                  -- 'ok' | 'partial' | 'failed' | 'indexing' | 'never'
  last_ok_at       text
  last_attempt_at  text
  fail_count       integer
  last_error       text
  failed_files     text                  -- JSON list from the last run

jobs
  id               integer primary key
  repo             text
  reason           text                  -- 'push' | 'reconcile' | 'manual' | 'seed' | 'discovery'
  target_sha       text                  -- what we expect to reach (informational)
  state            text                  -- 'queued' | 'running' | 'done' | 'failed'
  priority         integer               -- push 10, manual 8, reconcile 5, seed 1
  not_before       text                  -- debounce / backoff
  attempts         integer
  created_at, started_at, finished_at, error

deliveries                                -- dedupe and audit, pruned after 30 days
  delivery_id      text primary key      -- X-GitHub-Delivery
  received_at, event, action, repo, outcome
```

### 4.2 Registry changes (`repos.yaml` stays the human-edited allowlist)

```yaml
org: acme                      # GitHub org (or several orgs under `orgs:`)
defaults:
  branch: default              # use the repo's default branch
  exclude: []
repos:
  - github: acme/qms-api       # new: GitHub-backed entry; checkout path is derived
    name: qms-repo             # optional short name; defaults to the repo name
    description: "..."
  - name: scratch-local        # old style still works for local experiments
    path: 'C:\work\scratch'
discovery:                     # phase 5, off by default
  topic: code-search           # a repo with this topic opts itself in
  skip_archived: true
  skip_forks: true
  max_files: 20000
```

Checkouts live under `CODESEARCH_CHECKOUTS` (default `checkouts/`), one folder per repo named `<org>__<repo>`.
`load_registry` must stop requiring a pre-existing path for GitHub entries (the worker creates it).

### 4.3 Names

The `repo` argument agents use must be unique, short and stable. Default is the repo name; collisions across orgs
get `org-name`. A repo that is **renamed on GitHub keeps its indexed name** (changing it breaks saved prompts and
eval labels); the `repository.renamed` event only updates `full_name`.

---

## 5. Webhook receiver

One small Starlette/FastAPI app (Starlette is already a dependency of the MCP SDK).

**Endpoint:** `POST /github/webhook`. Everything else returns 404. Also `GET /healthz`.

**Per request, in this order**
1. Read the **raw body** (do not parse first). Compute `HMAC-SHA256(secret, body)` and compare with
   `X-Hub-Signature-256` using a constant-time compare. Mismatch or missing header: 401, log, stop. The secret is
   32+ random bytes from an environment variable or Docker secret, never in git.
2. Reject bodies over 1 MB (413) before parsing.
3. Check `X-GitHub-Delivery` against `deliveries`. Seen: 200, do nothing (GitHub retries and humans redeliver).
4. Dispatch on `X-GitHub-Event`:

| Event | Action |
|---|---|
| `ping` | 200. Sent when the webhook is created. |
| `push` | If `deleted` is true, or `ref` is not `refs/heads/<repository.default_branch>`: record and ignore. If the repo is not on the allowlist or inactive: ignore. Else upsert `seen_sha = after` and enqueue a `push` job (coalescing rules in 6.2). |
| `repository` | `archived` / `deleted` / `privatized`: mark inactive (purge after a grace period, 6.6). `unarchived`: reactivate and enqueue. `renamed` / `transferred`: update `full_name`, keep `name`, enqueue a git remote fix. `created`: only matters with topic discovery. |
| `create`, `delete`, `pull_request`, others | If the hook was created with more events than needed: 200 and ignore. Subscribe only to `push` and `repository`. |

5. Reply **202 within a second or two**. GitHub gives up on slow responses (about 10 seconds; verify, spike S1),
   so the receiver only writes to SQLite. Never index or fetch inside the request.

**Rules for the payload.** Trust only `ref`, `after`, `deleted`, `repository.full_name`, `repository.default_branch`
and `repository.archived`. Never use `commits[]` to decide what to index (GitHub truncates it, and the real source
of truth is the checkout). Never build a shell command from payload strings; repo names are validated against
`^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$` and must match the allowlist.

**Exposure.** The endpoint is the only thing reachable from outside. Put it behind TLS. Optionally restrict the
source to GitHub's published webhook IP ranges (the `hooks` list from `GET /meta`), but the signature is the real
control. Rate-limit at the proxy. If the VM cannot accept inbound traffic at all, see section 12.

---

## 6. Queue and worker

### 6.1 Why a single worker

Embedding is CPU/GPU bound with one Ollama slot, the vector table is written by one process, and the embedding
cache is a single SQLite file. Parallel workers would fight for the same resources and risk LanceDB commit
conflicts. Throughput comes from batching and a faster embedder, not from concurrency.

### 6.2 Coalescing and debounce

- At most **one queued job per repo**. A second push while one is queued only updates `target_sha` and keeps the
  earliest `not_before`.
- A push to a repo whose job is **running** sets a `rerun` flag; when the job finishes, one more job is queued.
- `not_before = now + 60 s` for push jobs, so a burst of pushes (merge queue, release train) becomes one run.
- Job selection: highest priority first, then oldest `not_before`; a repo cannot be picked twice in a row while
  others are waiting (fairness during the initial seed).

### 6.3 One job, step by step

1. Mark `running`, `status = 'indexing'`, take the file lock `state/worker.lock`. A second worker exits.
2. **Git sync** (section 8). Returns the checked-out commit `sha`.
3. If `sha == indexed_sha` and the job is not `manual --force`: mark done, done. (Most reconcile jobs end here.)
4. **Secret scan** the changed files (section 10.2). Files with findings are excluded from this run and listed.
5. `index_repo(...)` with the checkout path. It embeds first, then swaps, so a failure keeps old chunks.
6. Write status:
   - no failed files: `indexed_sha = sha`, `status = 'ok'`, `fail_count = 0`, `last_ok_at = now`.
   - some failed files: `status = 'partial'`, **`indexed_sha` unchanged**, `failed_files` recorded, job retried.
   - exception: `status = 'failed'`, `fail_count += 1`, `last_error`, retry with backoff.
7. Mark `fts_due = true` (7.4). Release the lock. Pick the next job.

### 6.4 Retries

Backoff 1, 5, 15, 60 minutes, then every 6 hours; after 5 consecutive failures the repo is flagged in `/status`
and alerts fire. Errors are classified: *transient* (Ollama down, network, GitHub 5xx, rate limit) retry
indefinitely; *permanent* (auth revoked, repo gone, checkout corrupt) stop and alert; *corrupt checkout* is
fixed by deleting the checkout folder and re-cloning once.

### 6.5 Crash recovery

The worker may be killed at any point (reboot, OOM, `docker compose down`). On start it: sets every `running` job
back to `queued`, and relies on the existing safe swap (old chunks survive, mixed rows repaired on the next run,
tested in `tests/test_indexer_safe_swap.py`). A half-finished git fetch is harmless: sync always ends with a hard
reset to the fetched commit.

### 6.6 Removing repos

When a repo goes inactive (archived, deleted, removed from the allowlist, made private if policy says so), keep
its chunks for 7 days, then `store.delete_by_repo` (new) and delete its checkout and `repos` row. A manual
`codesearch forget <repo>` does it immediately. This grace period protects against an accidental allowlist edit.

---

## 7. Indexer changes

### 7.1 Interface

`index_repo(name, registry, progress, force)` stays. Add: `commit` override (the sha the worker checked out, so
we do not shell out to `git rev-parse` twice), `exclude_paths` (secret-scan hits), and return failed files and
the commit in `IndexSummary`.

### 7.2 Honest freshness (fixes an open issue)

Today `write_repo_meta` advances `commit_sha` and the time even when files failed. Change: write metadata with
`status` and `indexed_sha`, where `indexed_sha` only advances when `failed` is empty; otherwise record
`attempted_sha`, `failed_count` and `status = partial`. `list_repos` and the MCP instructions then say
"indexed at abc123, 2 files failed" instead of overclaiming.

### 7.3 Deleted and renamed files

Already handled: files missing from `git ls-files` are deleted from the index; a rename is a delete plus an add.
The embedding cache means moved but unchanged text is not re-embedded.

### 7.4 Keyword index rebuild: do it once per batch, not per repo

`build_fts_index` re-creates the index over the whole table. With 100 repos and a busy day that is hundreds of
full rebuilds. Plan:
- Remove the call from `index_repo`; it returns `needs_fts=True`.
- The worker rebuilds the keyword index when `fts_due` is set **and** the queue has been quiet for 2 minutes, or
  at least every 30 minutes, whichever comes first. Between a write and the rebuild, new chunks are found by
  vector search only and the old keyword index still serves the rest. That is acceptable and must be tested (S3).
- Spike S2: check whether LanceDB can update the full-text index incrementally (`table.optimize()`), which
  would remove the need for full rebuilds. If it works, use it and keep full rebuild as the nightly repair.

### 7.5 Compaction

Many small merge-inserts and deletes fragment the table. Nightly (and after a big seed): `table.optimize()` /
compaction and old-version cleanup, run by the worker when idle. Monitor table size on disk.

### 7.6 Later: a `files` table

`get_file_hashes` reads every chunk row of a repo to learn file hashes. At 50k chunks per repo this is slow. Add a
small `files(repo, path, hash, chunk_count)` table maintained inside `replace_files`. Do it only when profiling
shows the cost; it needs a one-time backfill.

---

## 8. Git sync

Layout: `checkouts/<org>__<repo>`, a normal (non-bare) clone, because the indexer uses `git ls-files` and reads
working-tree files.

**First clone:** `git clone --no-tags --single-branch --branch <default> <url> <dir>`. **Not shallow**: the MCP
`read_code` falls back to `git show <commit>:<path>` and the fast path below uses `git diff old..new`, both need
history. If a repo is huge, use `--filter=blob:none` (partial clone) instead and accept slower first reads.

**Every sync**
```
git -C <dir> fetch --no-tags --prune origin <default>
git -C <dir> reset --hard FETCH_HEAD
git -C <dir> clean -fdx
```
Hard reset makes force-pushes and rewritten history a non-event. No merges, no local changes ever.

**Settings on every checkout:** `core.autocrlf=false` and `core.safecrlf=false` (hashes must not depend on the
server's OS), `GIT_LFS_SKIP_SMUDGE=1` (do not download LFS blobs), submodules are **not** initialised, `gc.auto`
left on, `core.hooksPath` pointed at an empty folder so a repo's own hooks can never run.

**Authentication.** Preferred: a **GitHub App** installed on the org with *read-only* Contents and Metadata
permissions. The worker creates a short-lived installation token (valid about an hour) and passes it to git with
`-c http.extraheader="Authorization: Bearer ..."` for that single command. The token is never written to
`.git/config`, never logged, never put in the remote URL. Fallback: a fine-grained personal access token with the
same read-only scope, from a secret store. The App's private key lives in a Docker secret.

**Fast path (optional, later).** `git diff --name-status -z -M <indexed_sha> <sha>` lists changed files so we
could skip hashing the whole tree. Hashing a tree is cheap compared with embedding, so this is only worth doing
after profiling. If `indexed_sha` is not an ancestor (force-push) fall back to the full hash scan, which is the
current behaviour anyway.

**Default branch changes.** The `repository` event or the reconcile notices a different `default_branch`; the
worker re-points the checkout (`fetch` the new branch, `reset`) and runs a normal job. Files that exist only on
the old branch are removed by the usual delete logic.

**Disk.** Checkouts and the index can be large. Monitor free space; the worker refuses to start a clone below a
free-space floor (default 10 GB) and alerts instead. (Docker already crashed once on this team's laptop because the
disk was full.)

---

## 9. Embedding capacity: the real constraint

Measured: about 2 s per chunk on the CPU-only laptop. Our five repos total 503 chunks (about 17 minutes
uncached). A normal org repo is probably 1,000 to 10,000 chunks.

| Org size (chunks) | CPU-only at 2 s/chunk | If a GPU gives 20x (unmeasured) |
|---|---|---|
| 5,000 | 2.8 hours | 8 minutes |
| 50,000 | 28 hours | 1.4 hours |
| 250,000 | 6 days | 7 hours |

Consequences:
- **Seeding must be unattended and resumable.** It is: each file is stored as soon as it is embedded, and the
  embedding cache survives restarts.
- **Measure first (spike S4):** chunks/second for `qwen3-embedding:0.6b` on the intended server with and without
  GPU, and with `EMBED_BATCH_SIZE` 16 vs 64. Decide the hardware from that number, not from guesses.
- Incremental updates are cheap: a typical push touches a few files, tens of chunks, under a minute.
- Seed in priority order (most-used repos first), at low priority so live pushes still jump the queue.
- Changing the chunker or model means re-embedding everything; the cache absorbs unchanged text only for the same
  model. Plan any such change as a maintenance event, not a deploy.

---

## 10. Security

### 10.1 What an attacker could try, and the control

| Threat | Control |
|---|---|
| Forged webhook triggers indexing of attacker-chosen content or a flood | HMAC verification on the raw body, constant-time; allowlist of repos; coalescing; proxy rate limit |
| Replayed old delivery | Delivery id dedupe; reconcile ignores `after` anyway and compares real commits |
| Payload used to inject shell/path | Names validated by regex and allowlist; commands built as argument lists, never strings |
| Malicious repo content runs on our server | Git hooks disabled; no submodules; no LFS; we only read files, never execute or build anything |
| Token theft | Short-lived App tokens, read-only; secrets as Docker secrets; token never in files or logs |
| Index leaks code to people without GitHub access | **Open decision (section 13).** Today everyone with the tool can search every indexed repo. |
| Secrets committed to a repo get embedded and served to an agent | 10.2 |
| Index and checkouts on disk contain all source | Encrypted disk, restricted OS account, no copy to laptops, backups treated as source code |

### 10.2 Secret scanning

Chunks are returned verbatim to a chat client, so a committed API key becomes searchable. Before embedding, run
a scanner (gitleaks, or a small built-in rule set) on the files about to be indexed:
- default skip list: `.env*`, `*.pem`, `*.pfx`, `*.key`, `id_rsa*`, `*.p12`, `secrets.*`, `appsettings.*.json` when
  it matches a connection-string pattern;
- findings: the file is **excluded from the index** and the finding is recorded (path and rule, **never the value**)
  in `state.db` and reported in `/status`, so someone can rotate the key;
- the scan runs only on changed files, so cost is small.
This is a safety net, not a replacement for secret hygiene. Start in report-only mode for the pilot to see the
false-positive rate, then enforce.

### 10.3 Operational security
- Rotate the webhook secret and the App key on a schedule and on staff changes; document how (section 17).
- Log request metadata (delivery id, event, repo, outcome), never bodies and never code.
- The receiver container has no access to `data/` or `checkouts/` (read-only state.db only).

---

## 11. Discovery and governance

**Phase 1 (pilot): explicit allowlist in `repos.yaml`.** A pull request to add a repo is the approval record.
Anything not listed is ignored by the receiver even though the org webhook sends it.

**Phase 2: topic opt-in.** A repo gets the GitHub topic `code-search` (an owner can set this themselves) and
the nightly discovery picks it up; `repository` events with action `edited`/`created` can speed it up. A repo
that drops the topic goes inactive (6.6). Guard rails for both modes: skip archived and forks, skip repos over
`max_files`, skip empty repos, require a human-reviewed `description` (it appears in the tool instructions that
every agent sees, so it must be accurate; drafts can be generated from the README but need review).

**Phase 3 (needs explicit sign-off): whole org by default** with a deny list. Do not enable this without the
data-governance owner, see 13.

**Instruction size.** `list_repos` text is placed in the server instructions; with many repos it becomes large and
hurts routing. Past roughly 20 repos, switch to a short summary plus on-demand `list_repos`, and add repo
routing (section 13). Track this as a gate before Phase 2.

---

## 12. Fallback if the org will not allow an inbound webhook

The worker, queue, git sync and indexer are identical. Only how jobs are created changes:
- **Polling reconcile** every 5 to 10 minutes: one GraphQL query returns the default branch head commit of up
  to 100 repos at a time; repos whose head differs from `seen_sha` are enqueued. No inbound traffic, no webhook
  secret. Freshness: 5 to 10 minutes instead of about 1 to 2 minutes.
- **Outbound relay** if the VM is internal but webhooks are wanted: a small relay in a reachable place receives
  GitHub's POST and the VM pulls from it over an outbound connection. More moving parts; only if polling
  latency is a problem.

The reconcile loop is built in Phase 2 anyway, so this fallback costs nothing extra.

---

## 13. Dependencies and decisions needed from people

| # | Decision / dependency | Owner | Needed by |
|---|---|---|---|
| D1 | Org owner approves a webhook (or GitHub App) for `push` + `repository` events, and who holds the secret | GitHub org admin | Phase 3 |
| D2 | GitHub App vs personal access token for cloning | Org admin / security | Phase 1 |
| D3 | Where the server runs (VM, OS, network, inbound path for the webhook, disk) | IT | Phase 4 |
| D4 | Is code leaving the repos into this index allowed, for which repos, and is Claude (the chat client) an approved destination? | Data-governance owner (your boss) | Before any real repo beyond the pilot five |
| D5 | Who may see which repos' code through the tool (all users see all indexed repos today) | Governance + us | Before Phase 5 |
| D6 | GPU or CPU-only embedding hardware | IT, decided by spike S4 | Phase 4 |
| D7 | How users connect to a shared server (remote MCP with login), since ChatGPT MCP is disabled and the Docker package is per-person | Us + IT | Before sharing beyond the pilot |
| D8 | Alert destination (email, Teams channel) | Team | Phase 4 |

---

## 14. Phased implementation

Effort figures are rough, for one developer working with Claude, and exclude waiting on other people.

### Phase 0: spikes and decisions (2 to 3 days, can start now)
- **S1** Confirm GitHub specifics from the docs and a test hook on the personal repo `davidhndzBR/GitVectorSearch`:
  response timeout, headers, `push` and `repository` payload fields, redelivery behaviour, org-hook vs repo-hook
  payload parity, and the `hooks` IP ranges.
- **S2** LanceDB: can the full-text index update incrementally (`optimize`) after merge-inserts and deletes? What
  does a full rebuild cost at 10k, 50k, 200k chunks?
- **S3** Do queries keep working, and what do they return, while the keyword index is being rebuilt or a writer
  commits? Test the MCP server against a table under concurrent writes.
- **S4** Embedding throughput on the candidate server hardware, batch sizes, GPU vs CPU.
- **S5** Create a GitHub App in a personal test org; mint an installation token; clone with the header method.
- Start decisions D1 to D4 in parallel; they are the long poles.

### Phase 1: sync core, offline (4 to 5 days). No GitHub needed
- Registry: GitHub entries, `CODESEARCH_CHECKOUTS`, name rules (4.2, 4.3).
- `codesearch/gitsync.py`: clone/fetch/reset, settings in section 8, auth hook, error classes. Tested against
  **local bare repos used as remotes** (a `file://` URL), including force-push, deleted branch, renamed default
  branch, corrupt checkout, history rewrite.
- Index metadata: `status`, `indexed_sha`, `attempted_sha`, failed files (7.2); `list_repos` shows them.
- `index_repo` changes (7.1); FTS call moved out (7.4).
- CLI: `codesearch sync <repo>`, `codesearch sync --all`, `codesearch status`.
- **Done when:** `codesearch sync --all` against local remotes brings 3 repos up to date, a second run does
  nothing, and killing it mid-run then re-running reaches the same index as an uninterrupted run (compare chunk
  ids and counts).

### Phase 2: queue, worker, reconcile (4 to 5 days)
- `state.db` and its migrations (4.1); enqueue/coalesce/debounce (6.2); worker loop, lock, retries, crash
  recovery (6.3 to 6.5); fairness for seeding.
- Reconciler: polling by GraphQL or `git ls-remote`; nightly maintenance job (compaction, orphan purge,
  integrity check = row counts per repo vs. metadata).
- `/status` JSON and `codesearch status --json`.
- **Done when:** with polling alone (no webhook) 5 test repos stay fresh within 10 minutes of a push to their
  local remotes, with Ollama killed mid-run and restarted, and with two workers started at once.

### Phase 3: webhook receiver (3 to 4 days)
- Receiver (section 5) with signature check, dedupe, filters, enqueue. Replay tests from recorded payloads in
  `tests/fixtures/github/`.
- Dev loop: repo-level webhook on `davidhndzBR/GitVectorSearch` through the ngrok tunnel already used for the
  ChatGPT experiment.
- **Done when:** a push to the test repo is indexed in under 3 minutes; a tampered body gets 401; a redelivery is
  ignored; a push to a feature branch does nothing; 50 rapid pushes cause 1 to 2 index runs.

### Phase 4: deploy and pilot (4 to 5 days + approvals)
- Compose file for `receiver`, `worker`, `ollama`, `proxy`, volumes, Docker secrets, restart policies, disk
  alarm, log rotation. Reuse the Dockerfile from the beta package.
- Create the **org webhook** (or App) pointing at the VM; subscribe only to `push` and `repository`.
- Pilot with the five approved repos, then 15 to 20 more, tracking: delivery success rate in GitHub's webhook
  "Recent deliveries", time from push to searchable, failures, secret-scan findings.
- Runbook (section 17) written and exercised once (kill the worker, rotate the secret, restore from nothing).
- **Done when:** two weeks with no manual intervention, p95 push-to-searchable under 10 minutes for normal
  pushes, zero data-loss incidents, all alerts tested.

### Phase 5: discovery and secret scanning enforced (3 to 4 days)
- Topic opt-in, inactive/grace-period handling, description review workflow.
- Secret scanning moves from report-only to enforcing.
- Gate: instruction size and repo routing (section 11) are solved first.

### Phase 6: scale (as needed)
- `files` table (7.6), incremental FTS (S2 result), per-repo concurrency limits, multi-org, repo routing,
  group-based visibility (D5), query audit log, backups of `state.db` (the index itself can be rebuilt).

---

## 15. Tests

**Unit**
- Signature: valid, wrong secret, missing header, truncated body, same body re-encoded (must fail).
- Dedupe by delivery id; non-default branch ignored; branch delete ignored; unknown repo ignored; archived repo.
- Coalescing: 100 pushes to one repo make one queued job; push during a running job sets a rerun; fairness.
- Name validation and path-traversal attempts in repo names and file paths.
- Status rules: partial runs never advance `indexed_sha`.

**Integration (local bare repos as remotes, fake embedder as in `tests/test_indexer_safe_swap.py`)**
- First clone, no-op sync, normal push, file added/modified/deleted/renamed, force-push, branch rename,
  history rewrite, repo deleted upstream, corrupt checkout, disk-full simulated, fetch failure then success.
- Crash tests: kill the worker at each step of 6.3 and verify the index equals the uninterrupted result.
- Concurrency: queries running while the worker writes and while FTS rebuilds (S3).

**End to end (pilot)**
- Push a known function to a test repo; search for it by natural language; assert it is found, with the new
  commit shown by `list_repos`.
- Delete it; assert it disappears.
- Take Ollama down for an hour during pushes; assert everything catches up afterwards.
- Flood: 200 pushes across 30 repos in 5 minutes; assert the queue drains and the keyword rebuild happens once.

---

## 16. Monitoring and alerts

`/status` and `codesearch status` show, per repo: status, `indexed_sha` vs `seen_sha`, minutes behind, last ok,
fail count, last error, failed files, secret findings. Globally: queue depth, oldest queued job age, last
webhook received, last reconcile, free disk, Ollama reachable, table size, worker heartbeat.

Alerts (to D8): worker heartbeat missing 10 minutes; no successful job in 24 hours while pushes exist; any repo
failed 5 times; any repo more than 2 hours behind; queue depth over 100; disk under 15 percent; webhook
deliveries failing (GitHub shows these; also alert if no delivery arrived for 24 hours on a weekday); secret
findings (new).

---

## 17. Runbook (to be written during Phase 4)

- **A repo looks stale:** `codesearch status <repo>`; compare `seen_sha` with GitHub; `codesearch sync <repo> --force`.
- **Webhook stopped arriving:** check the org webhook's Recent deliveries (redeliver from there), the proxy, the
  certificate. The reconcile loop keeps data fresh meanwhile.
- **Rotate the webhook secret:** add the new secret to the receiver (accept old and new for an overlap), update the
  org webhook, remove the old secret.
- **Rotate the App key / token expired:** replace the Docker secret, restart the worker.
- **Disk full:** stop the worker, free space (old Docker images, checkouts of inactive repos), run compaction.
- **Index corrupt or model changed:** delete `data/`, re-seed from checkouts with the embedding cache kept; plan a
  maintenance window sized from section 9.
- **A key was found in the index:** exclude the file, re-index the repo, **rotate the key** (removal from the
  index does not make it safe).
- **Start from nothing on a new VM:** compose up, restore `state.db` backup (or let discovery rebuild it),
  seed from scratch.

---

## 18. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Org admin refuses the webhook | medium | slower freshness | Section 12 polling fallback, same code |
| Embedding too slow for the org | high on CPU | seeding takes days | Spike S4, GPU, priority seeding, cache |
| Full keyword-index rebuild too slow at scale | medium | search stale or blocked | Batching (7.4), spike S2, nightly repair only |
| Governance blocks org-wide indexing | medium | pilot stays small | Allowlist-first design needs no org-wide approval |
| Users see code they cannot see on GitHub | certain today | policy breach | D5 before widening beyond the pilot |
| A leaked secret becomes searchable | medium | security incident | 10.2, report-only first, rotate on finding |
| Instruction/routing quality degrades with many repos | high past ~20 repos | worse answers | Gate before Phase 5; routing work |
| LanceDB concurrency behaves badly under write+read | low-medium | failed queries | Spike S3, single writer |
| One person owns all of it | high | bus factor | Runbook, alerts, compose-based deploy |

---

## 19. Things this plan assumes but has not verified

Check these in Phase 0 before relying on them: GitHub's webhook response timeout and retry behaviour; exact event
and action names for repository events; org-level webhook payloads matching repo-level ones; the shape of the
GraphQL query for default-branch heads of many repos; GitHub App installation-token flow with `http.extraheader`;
whether LanceDB's `optimize()` updates a full-text index incrementally; behaviour of queries during a keyword
index rebuild; real embedding throughput on the target server.
