# code-search MCP vs the GitHub plugin (agent trial, 2026-11-30)

Raw data: `evals/results/agent/gh_eval/` (summary.jsonl + one event stream per run). Harness: `scripts/agent/run_github_eval.ps1`,
`scripts/agent/agent_trial.py --arms mcp,github`. Same model (Sonnet), same frozen prompt (`evals/prompts/agent_v1.md`, github
location line added), fresh session per question, one run per question per arm.

**Setup.** 40 blind beta questions, 10 each from mes-repo, qms-repo, material-tracking, thrs-customer-portal (first 10 per repo whose label
exists on the repo's default branch; 6 THRS questions dropped because the answer is only on the local `DHernandez_Dev` branch, which GitHub search
cannot see). github arm = the GitHub plugin's MCP server (`api.githubcopilot.com/mcp/`), only `search_code`, `get_file_contents`,
`search_repositories` allowed, token from `gh auth token`. Both arms were told the same 9 org repos.

| | code-search MCP | GitHub plugin |
|---|---|---|
| Correct (strict: repo + path + symbol) | **40 / 40** | 31 / 40 (29 / 38 on valid runs) |
| Right file and repo (symbol ignored) | 40 / 40 | 33 / 40 |
| Cost, 40 questions | $1.40 | $6.52 (4.7x) |
| Mean cost per question | $0.035 | $0.163 (median $0.118, max $0.76) |
| Median tokens read per question | 17.6k | 124k (7x) |
| Tool calls, median / total | 1 / 52 | 4 / 282 |
| Median time per question | 9.2 s | 19.1 s |

Questions where only code-search was right: 9 (bm002, bm007, bq001, bq009, bq010, bk003, bk007, bt001, bt010). Only the GitHub plugin: 0.
Exact sign test on those 9 vs 0: p = 0.004 (8 vs 0 if the ambiguous bt010 is dropped: p = 0.008).

By repo, strict: mes 10 vs 8, qms 10 vs 7, material-tracking 10 vs 8, thrs 10 vs 8 (code-search vs GitHub).

## What the GitHub arm ran into
- **Rate limits**: GitHub code search returned "API rate limit exceeded" repeatedly (13 errors in one qms question, 30 calls). Of 38
  tool errors most are rate limits; the agent retried and paid for it in time and tokens.
- **Cross-repo confusion**: MES and QMS contain near-twin code (`AzureRepository.InsertLogAsync` exists in both). GitHub's `org:` search
  returned the wrong repo for bm007, bq001, bq009; bt001 landed in the `ai-coding-templates` repo and bq010 in `softco-integration`.
- **Paraphrased questions**: the beta questions avoid the code's own words ("permission token" for access token). GitHub search is
  keyword-only, so it needed more searches and more whole-file reads. This favours the semantic index; real questions that use code
  vocabulary would narrow the gap.
- **File-sized reads**: `get_file_contents` returns whole files, which is where most of the 7x token difference comes from. The server
  also advertises about 40 tool definitions on every request.

## Caveats (read before quoting)
- The 40 questions are this project's own evaluation set, written under a prompt that is not fully blind (`evals/prompts/blind_v1.md`),
  and the search settings were tuned on them. code-search is at ceiling (40/40) so this set cannot show how much better it really is.
- One run per question; n = 10 per repo. Per-repo differences are not significant, the pooled 9 vs 0 is.
- 2 GitHub runs (bk008, bk009) are marked invalid because the model tried the built-in `Read` tool, which this arm does not have. Both
  answered correctly afterwards. Counted as strict 31/40 with them, 29/38 without.
- bt010 is ambiguous: `getMonday` exists in both `src/utils/dateHelpers.js` (the label) and `server/utils/dateHelpers.js` (what the
  GitHub arm cited).
- The 19 human questions (`contributed.yaml`) were run separately; see the second section below.
- Grader change made for this run: a bare symbol label (`GetStatusAsync`) now also accepts `Class.GetStatusAsync`; runs that end in an error
  are invalid. Without the first change every row of the beta set scores as a miss for both arms.

# Second run: the 19 human questions (`contributed.yaml`: 11 mes, 8 qms)

Raw data: `evals/results/agent/gh_human/`. Same arms, prompt and model. All 19 labels were checked to exist on the default branches (they are
mostly symbol-only, so the check searched for the symbol). No invalid or errored runs.

| | code-search MCP | GitHub plugin |
|---|---|---|
| Correct (strict) | **17 / 19** | 13 / 19 |
| mes / qms | 10 / 11, 7 / 8 | 7 / 11, 6 / 8 |
| Cost, 19 questions | $0.83 | $2.86 (3.4x) |
| Median tokens read | 27k | 96k (3.5x) |
| Median tool calls / time | 2 / 12.6 s | 2 / 13.7 s |
| Tool errors (rate limits) | 0 | 8 (all in one question: 35 calls, still wrong) |

Only code-search right: c001, c006, c007, c018. Only the GitHub plugin right: none. Neither: c008, c019.

- **c019 is a grader artefact that hits both arms equally**: the label is the class `PartCsvBuilder`, both arms cited the right file and
  `PartCsvBuilder.Build`. Counting it correct for both gives 18 / 19 vs 14 / 19.
- **c008**: code-search cited the wrong repo (material-tracking); the GitHub plugin cited the interface method
  `IAzureRepository.GetStationsAsync`, one step from the labelled implementation.
- **c006** is the twin-code problem again: the plugin answered from qms-repo for a mes-repo question. **c001 and c018**: right file, but the
  plugin cited the class instead of the method.
- The cost and speed gap is smaller here than on the paraphrased set (3.4x cost vs 4.7x, equal time vs 2x). These questions use more of the
  code's own words, which suits keyword search better, as predicted in the caveats above. The accuracy gap remains.

## Both runs together (59 questions)
Strict correct: code-search 57 / 59, GitHub plugin 44 / 59. Questions only code-search got right: 13; only the plugin: 0 (exact sign test
p = 0.0002). Spend: $2.23 vs $9.38 (4.2x). The human set alone (4 vs 0, p = 0.125) is too small to be significant by itself; the pooled
result is, but the 40 beta questions are this project's own tuned set, so the human 17 / 19 vs 13 / 19 is the more credible single number.
