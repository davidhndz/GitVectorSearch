# code-search: project summary

As of 2026-12-02. Written to support a presentation: what exists, what has been proven, what is only planned.

## 1. In one paragraph

code-search lets Claude answer questions about our source code with file and line citations. It indexes git
repos, searches them by meaning and by keyword, and gives the model four read-only tools: `search_code`,
`read_code`, `get_outline` and `list_repos`. Embeddings run locally (Ollama, `qwen3-embedding:0.6b`). On the
newest work we proved that **people can sign in with GitHub, we can see which organization repos they have
access to, and we can read the exact indexed code straight from GitHub with their sign-in**.

## 2. Proven vs. planned

| Capability | State |
|---|---|
| Semantic + keyword search over C#, Python, JavaScript, TypeScript | Working, measured |
| MCP server for Claude (local, stdio) | Working |
| HTTP mode for remote clients | Working proof of concept, no login |
| Docker package (stdio, 5 repos) for a colleague | Built and tested; waiting for approval to share |
| GitHub sign-in through a GitHub App | **Proven** (command line) |
| List the repos a signed-in person can access | **Proven** (App on a personal account; Bobrick via the GitHub CLI login) |
| Read files and chunks from GitHub and match them to the index | **Proven** (command line: Bobrick repos via the CLI login; a file read through the App on a personal repo) |
| Search filtered by access inside the MCP server | Not built |
| Login inside the MCP server (shared server) | Not built |
| Automatic indexing from GitHub pushes | Planned only |

## 3. GitHub sign-in (SSO) and authorization

"SSO" here means **Sign in with GitHub**: people use their GitHub account, and GitHub decides what they can see.
We have not tested an organization that enforces SAML single sign-on on top of GitHub.

### How it works

1. A GitHub App, **GitVectorSearchSSO** (https://github.com/apps/gitvectorsearchsso), is registered with
   **read-only** Contents and Metadata permissions, no webhook events, and Device Flow enabled.
   Client ID `Iv23liE10qIl8ZNtdhP6` (not a secret; no client secret or private key is used).
2. The program shows a short code. The person enters it at https://github.com/login/device and approves.
3. We receive a *user access token*, which can only do what **both the person and the App** are allowed to do.
4. We ask GitHub which repos that is, and match them to indexed repos by each checkout's GitHub remote.
5. Anything not on that list is not shown.

```
person ──► sign in with GitHub ──► user token (read only)
                                        │
                     which repos can this person access?
                                        │
     search the index ──► keep only those repos ──► read the code from GitHub with the same token
```

**Why this is good authorization:** there is no permission list to maintain. Someone who loses access on GitHub
loses it here, and reading a file with the person's own token means GitHub itself refuses what they may not see.

### Results

- **Real App sign-in:** signed in as `davidhndzBR`; the App listed exactly the 2 repos it can reach on that
  personal account (`Bobrick-MCP`, `GitVectorSearch`).
- **Bobrick organization** (through the GitHub CLI login, development only, because the App is not installed
  there yet): 12 repos accessible, 9 of them matched to indexed repos.

| Repository (BobrickInc-BITDev) | Access | Indexed as |
|---|---|---|
| AI-Assisted-Coding-Templates | write | ai-coding-templates |
| Bobrick-MCP | write | not indexed |
| DrawingRenderer | read | drawing-renderer |
| DrawingRendererContent | read | not indexed |
| InteGr8_CSI_DataProvider | write | not indexed |
| InteGr8_MES | write | mes-repo |
| InteGr8_QMS | write | qms-repo |
| material_tracking | write | material-tracking |
| ReCollect | write | recollect |
| SoftCo-Integration | write | softco-integration |
| THRS_Customer_Portal | write | thrs-customer-portal |
| Zendesk_COShipments | read | zendesk-co-shipments |

### Limits of what exists today

- It is a **command-line proof**. The MCP server Claude talks to does not ask anyone to sign in and does not
  filter yet.
- The proof command filters results *after* searching. The real version must filter inside the search.
- Two places would leak repo names and must be fixed: the tool instructions list every indexed repo, and the
  "Unknown repo" error lists all known ones.
- Tokens are kept in memory only, so each run signs in again. A server needs secure token storage and refresh.
- Bobrick repos through the App need an **organization owner to install it** on BobrickInc-BITDev.
- The `--gh` shortcut uses a token that can also *write*; it is for development only.

## 4. Reading files and chunks from GitHub

Goal: show that we do not have to serve code from our own copies of repositories.

**How:** search the index, take each hit's file path, line range and indexed commit, fetch that file from GitHub
at that commit with the signed-in token, cut out the lines, and compare with what was indexed.

### Results (2026-12-02)

- **Through the GitHub App sign-in:** signed in as `davidhndzBR` and read lines 54-73 of
  `src/codesearch/store.py` from the personal repo `davidhndzBR/GitVectorSearch` straight from GitHub.
- Search hits fetched from GitHub for `qms-repo` and `zendesk-co-shipments`: file identical and chunk lines
  identical.
- Sample of 8 indexed files per repo, compared byte for byte (allowing for Windows/Unix line endings):

| Indexed repo | Identical |
|---|---|
| ai-coding-templates, drawing-renderer, material-tracking, qms-repo, recollect, softco-integration, thrs-customer-portal, zendesk-co-shipments | 8 / 8 each (64 / 64) |
| mes-repo | 0 / 8 |

- **Why mes-repo failed:** it was indexed from a local commit (`3d469ac`) that was never pushed; the local
  `main` is 2 commits ahead of GitHub. Lesson: a shared index must be built from commits that exist on GitHub,
  which the auto-indexing design does by construction.
- **A GitHub quirk found and handled:** GitHub's file endpoint silently converted one file containing an old
  Windows-style apostrophe, so it no longer matched. We now check every file against git's own fingerprint and,
  if it differs, read the exact bytes from GitHub's blob endpoint.

**What GitHub cannot replace:** search itself. The index still stores each chunk's code (and text derived from
it) plus vectors. The honest claim is "we do not need to keep copies of repositories to show code", not "we store
no source".

## 5. How good is the search?

Small samples; treat differences of a few questions as noise. Details in `evals/results/`.

### Against the GitHub plugin (headless Claude, same model and prompt)

From `evals/results/github_compare.md` (run 2026-11-30 outside the main work log; totals re-counted from the raw
results for this summary).

| | code-search | GitHub plugin |
|---|---|---|
| 19 questions written by colleagues: correct | **17 / 19** | 13 / 19 |
| cost | $0.83 | $2.86 |
| 40 generated questions: correct | **40 / 40** | 31 / 40 |
| cost | $1.40 | $6.52 |

Read with care: the 40-question set is this project's own and the settings were tuned on it, so the 19 human
questions are the more credible number, and that set alone is too small to be statistically significant. The
GitHub runs also hit search rate limits.

### Against grep (agent reads and searches files itself)

- 8 QMS questions in a continuous session: correct 14/16 vs 13/16 (code-search vs grep), 38% fewer tokens read,
  26% lower estimated cost, 51% fewer tool calls.
- 19 human questions, fresh sessions: correct 18/19 vs 16/19 (code-search vs grep), 12% fewer tokens, about equal cost.

So against grep the gain is mainly **efficiency**, not accuracy.

### New repos compared with MES/QMS (one search, no rewrites)

| Repo | MRR | Verdict |
|---|---|---|
| mes-repo + qms-repo (baseline) | 0.81 | |
| zendesk-co-shipments | 0.83 | as good |
| thrs-customer-portal | 0.74 (0.86 after chunking fix) | as good |
| material-tracking | 0.38 (0.44 after chunking fix) | weaker; with an agent 18/21 correct |

Naming the repo matters: searching all repos at once lost up to 0.45 MRR on some of them.

## 6. What was built, in order

1. **New repos indexed** (9 total in `repos.yaml`) and evaluated against MES/QMS (80 frozen questions).
2. **Chunking improvement:** large top-level blocks (settings files, route tables) are split; fixed the weakest
   configuration questions without changing C# chunks.
3. **Indexer data-safety fix:** a failed or interrupted indexing run can no longer make a file unsearchable.
4. **HTTP mode** with read-only tool markers, tested through a public tunnel on public code. ChatGPT could not be
   used because custom MCP servers are disabled for our organization.
5. **Docker package** (`scripts/package_beta.py`, `docker/`): MES, QMS, THRS, Zendesk and SoftCo as a
   self-contained folder for Claude Desktop, with a setup README and a `cleanup.cmd`. Needs about 11 GB of disk.
   The output folder contains company source and is not to be shared without approval.
6. **Auto-indexing plan** (`docs/sync-implementation-plan.md`).
7. **GitHub sign-in, access listing and GitHub file reading** (`github_auth.py`, `github_access.py`,
   `github-repos` / `github-fetch` / `github-search` commands).

Automated tests: 251 passing.

## 7. Target design (proposal)

- A **GitHub App** installed on the organization with all repositories: it notifies us of every push to a default
  branch, including for new repos, with no files added to any repo.
- **Index everything**, with automatic exclusions (archived, forks, empty, oversized) and an opt-out topic.
- A worker clones the new commit into a temporary folder, indexes only what changed, and deletes the copy.
- A **central server**; people **sign in with GitHub** and only ever see repos they can already open.
- File reads come **live from GitHub** with the person's token; search runs on our protected index.

Note: `docs/sync-implementation-plan.md` was written before the last two decisions. It describes an allowlist and
an organization webhook; the App-based, index-everything version above replaces those parts. The rest (receiver,
queue, worker, safety, phases) still applies.

## 8. Risks and open points

| Risk | What to do |
|---|---|
| Access control exists only as a proof | Build filtering and login into the server before sharing it |
| Secrets committed to a repo would become searchable | Secret scanning before indexing |
| Code is sent into Claude conversations | Approval for Claude as a destination, for every indexed repo |
| First indexing of a large org is slow (about 2 s per chunk on a laptop CPU) | Measure on server hardware; likely a GPU |
| Search quality drops with many repos if none is named | Repo routing before indexing hundreds |
| Permission changes take effect with a delay if cached | Short cache (5 to 15 minutes), fail closed |

## 9. Decisions and asks

1. **Organization owner:** install GitVectorSearchSSO on BobrickInc-BITDev (read-only). The App may first need to
   be set to installable by **Any account** (App settings, Advanced).

   > Could you install the GitVectorSearchSSO GitHub App on BobrickInc-BITDev? It only has read access to code and
   > repository metadata, and lets our code search show each person only the repos they can already open.

2. **Management:** may all organization code be indexed, and may it be sent to Claude?
3. **IT:** an always-on server (ideally with a GPU), reachable by users, and by GitHub for push notifications.
4. **Long term:** the App should belong to the organization rather than a personal account.

## 10. Suggested next steps

1. Filter search, `read_code`, `get_outline` and `list_repos` by the signed-in person's access.
2. Add sign-in to the server (the server issues its own token to Claude and keeps the GitHub token itself).
3. Serve `read_code` from GitHub.
4. Build the sync worker (phases 1 and 2 of the plan need no organization access).
5. Secret scanning, then a small pilot.

## 11. Showing it live

Needs the project's `.venv`, Ollama running, and `gh auth login`.

Repos you can access in the organization:

```powershell
.venv\Scripts\python.exe -m codesearch.cli github-repos --org BobrickInc-BITDev --gh
```

Search, then read the hits from GitHub and verify them:

```powershell
.venv\Scripts\python.exe -m codesearch.cli github-search "how are bulk upserts to ComplianceQuest batched" --org BobrickInc-BITDev --repo qms-repo --gh -n 2
```

Real sign-in through the GitHub App (personal account until the org installs it):

```powershell
.venv\Scripts\python.exe -m codesearch.cli github-repos --org davidhndzBR --client-id Iv23liE10qIl8ZNtdhP6
```

Read a file through the App sign-in:

```powershell
.venv\Scripts\python.exe -m codesearch.cli github-fetch davidhndzBR/GitVectorSearch src/codesearch/store.py --lines 54-73 --client-id Iv23liE10qIl8ZNtdhP6
```

## 12. Where the work lives

- `main`: search engine, MCP server, evaluations, chunking fix, indexer safety fix.
- `http-transport` (not merged): HTTP mode. The three branches below are built on it.
- `github-signin`: GitHub sign-in, access listing, GitHub file reading, the sync plan and this summary.
- `docker-package`: the Docker packaging (`docker/`, `scripts/package_beta.py`).
- `github-eval`: the comparison against the GitHub plugin (`evals/results/github_compare.md`, its runner and raw
  summaries).
- Other documents: `docs/HANDOFF.md` (engine details), `docs/mcp.md`, `docs/eval-plan.md`,
  `docs/sync-implementation-plan.md`, `evals/results/`.
