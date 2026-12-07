# Beta repos vs the mes/qms baseline (2026-11-25)

Question: do the new repos (thrs-customer-portal, material-tracking, zendesk-co-shipments) retrieve as well
as mes-repo and qms-repo, the repos the tool has been used on with agents?

Method: 80 questions written to one frozen prompt (`evals/prompts/blind_v1.md`) for all five repos, labels
as line ranges, holdout by hash, committed before any search (`e0b16cf`). One search per question, no
rewrites, 9-repo index, qwen3-embedding:0.6b, top 20. mes and qms are the control: same writer, same rules.
Saved runs: `evals/results/runs/*_beta_*.json`. Questions: `evals/questions/beta/`.

## Results (repo named / filtered)

| Repo | n | MRR (95% CI) | R@1 | R@5 | R@20 | vs control |
|---|---|---|---|---|---|---|
| mes-repo (control) | 17 | 0.70 [0.56-0.84] | 0.47 | 0.94 | 1.00 | |
| qms-repo (control) | 15 | 0.93 [0.83-1.00] | 0.87 | 1.00 | 1.00 | |
| **control pooled** | 32 | **0.81** [0.71-0.90] | | | | |
| zendesk-co-shipments | 10 | 0.83 [0.65-1.00] | 0.70 | 1.00 | 1.00 | +0.02 [-0.18, +0.20] |
| thrs-customer-portal | 17 | 0.74 [0.56-0.91] | 0.65 | 0.88 | 1.00 | -0.07 [-0.28, +0.12] |
| material-tracking | 21 | 0.38 [0.21-0.57] | 0.29 | 0.52 | 0.67 | **-0.43 [-0.62, -0.22]** |

Zendesk and THRS are statistically indistinguishable from the control (small n: Zendesk has 20 chunks).
Material Tracking is clearly worse.

## Results (all 9 repos searched, no repo named)

| Repo | MRR filtered | MRR all repos | change |
|---|---|---|---|
| mes-repo | 0.70 | 0.56 | -0.14 |
| qms-repo | 0.93 | 0.75 | -0.18 |
| zendesk-co-shipments | 0.83 | 0.38 | **-0.45** (R@20 1.00 -> 0.60) |
| thrs-customer-portal | 0.74 | 0.67 | -0.07 |
| material-tracking | 0.38 | 0.41 | +0.03 |

The existing 19 human questions (`contributed.yaml`) on the 9-repo index: MRR 0.60 filtered (was 0.64 at
n=16 on 2 repos, R@10 0.89 vs 0.88: no regression) and 0.48 with no filter.

## Why material-tracking is lower (diagnosed, not fixed)

- **Constants in one huge chunk.** `config.py` is a single 7.8k-character `module` chunk of ~30 settings, so a
  question about one setting is diluted. The 3 config questions scored MRR 0.09 (the other repos' config
  questions are small validator methods). Two of the 7 misses are this.
- **Dense, overlapping vocabulary.** Almost every function mentions antenna, tag, station, session or dwell,
  so near neighbours crowd the top 5 (e.g. a filter question returned `_group_reads`, `ingest_batch`).
- **Very large chunks.** api.py has analytics functions of 10-13k characters.
- Not chunking errors: the missed hook (`useLiveSocket`), component (`DwellTimer`) and parser
  (`parse_zone_message`) are each their own clean chunk; they simply ranked below 20 for the question wording.
- sim/ scripts and the README are 13% of top-5 hits, so they are not the main cause.

## Caveats

- Not a blind writer: the questions were written by the session that had read the engine's source, so numbers
  are optimistic. On qms the human questions score 0.43 against 0.93 here. Compare repos with each other, not
  with the human set, and do not quote these as absolute accuracy.
- Small n; intervals are wide (Zendesk n=10). Question types are not balanced across repos.
- This measures one search with no rewrites. Agents rewrite and retry, which on earlier trials lifted results
  to near-saturation; the agent-vs-grep comparison on these repos has not been run.

## Addendum: material-tracking with an agent that rewrites (run `mt21`, 2026-11-25)

Headless Claude Code (Sonnet), only the four code-search tools, a fresh session per question, the 21 questions
above (three config labels changed to symbol `config` first so the grader accepts the file; retrieval scores are
unaffected). Per-question telemetry: `evals/results/agent/mt21/summary.jsonl`.

| | Result |
|---|---|
| Correct (citation matches label) | **18 / 21 (86%)** |
| Answered in one tool call | 14 / 21 (median 1 call) |
| Cost | $1.21 total, $0.057 per question (range $0.037 to $0.156) |
| Used rewrites on the first search | alternatives 21/21, identifiers 21/21, hypothetical code 0/21; repo named 19/21 |
| Questions that searched more than once | 3 (27 searches in all); the other extra calls were `read_code` |

Reference (different questions, so only indicative): earlier trials scored 18/19 (human2, mes+qms) and 14/16
(qms8) for the same tool set.

### Did the rewrites help? Replaying the agent's first search without any LLM

Same search function, same 21 labels, rank of the right chunk:

| | MRR | R@1 | R@5 | in top 7 | R@20 |
|---|---|---|---|---|---|
| No rewrites (original wording) | 0.384 | 0.29 | 0.52 | 11 / 21 | 0.67 |
| Agent's first search (with rewrites) | 0.448 | 0.33 | 0.48 | 14 / 21 | 0.90 |

Rewrites make more answers reachable (R@20 0.67 to 0.90; top 7 is what the agent sees by default) but do not
sharpen the ranking: the MRR gain is +0.06 with a paired interval of [-0.06, +0.19], i.e. not distinguishable
from zero. Most of the jump from 0.38 to 86% comes from the agent reading code and choosing between candidates.
Of the 7 questions that plain search missed in the top 20, the agent got 6 right, but they cost more (mean 2.7
calls; the config question bk004 took 8 calls and $0.156).

### The three misses (graded strictly, not re-labelled)

- bk002 (filter weak antenna reads): the agent cited `tracking/storage.py` (`_valid_rssi`, `_epc_matches_filter`,
  `ingest_batch`). The same filtering exists there as well as in the labelled `tracking/listener.py`, so the
  question has two defensible answers. The label is incomplete.
- bk006 (station to percent complete): the agent cited `api.py::_station_progress_index` and
  `station_specs.position_progress`; both also map alias station names to progress. The labelled chunk was rank 1
  but the agent preferred the others. Defensible alternatives, again duplicated logic in the repo.
- bk014 (position update message): the agent cited the dispatcher `_handle_message` and `record_position`
  instead of `parse_position_message` (rank 6). A real near-miss.

Takeaway: with an agent, material-tracking performs close to what mes/qms human trials showed. Retrieval is
still the weaker part: the raw ranking is poor, duplicated logic in the repo creates ambiguous answers, and
config questions cost several times more than average because the constants sit in one 7.8k-character chunk.
Not yet tested: the grep arm on these repos, and a run with a different question writer.
