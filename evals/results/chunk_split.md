# Splitting oversized chunks (2026-11-25)

**Adopted: module blocks. Rejected: sub-chunks for long functions.**

The Material Tracking config questions scored 0.09 MRR because `config.py` was one 7.8k-character `module`
chunk holding about 30 settings. Two changes were tried on branch `chunk-split-oversized`, Python and JS/TS only
(`src/codesearch/chunker.py`, constants in `config.py`):

- **A, module blocks (adopted).** Top-level code over 2,200 characters is cut at blank-line and comment
  boundaries into blocks of about 1,500 characters, each with the usual header. Smaller module chunks are
  unchanged. Switch: `CODESEARCH_SPLIT_MODULES=0`.
- **B, function parts (rejected, code removed).** A function over 4,000 characters kept its whole-function chunk
  and also got `_part` sub-chunks carrying its signature; search showed a part as its parent. It is in git history
  as commit `58bc103` if anyone wants to revisit it.

## Proof that nothing else moved

`scripts/chunking/snap_chunks.py --diff` over all 9 registered repos (2,794 chunks before, 2,823 after):
C#, JSON, Markdown, XML and YAML **0 chunks differ** (code and embedded text); Python 30 and JS/TS 13 differ,
29 chunks added net. The final code was also diffed against the A-only experiment: 2,823 of 2,823 identical.
Material Tracking 695 to 716 chunks, THRS 97 to 105. 198 tests pass.

## Evals

The 80 frozen questions (`evals/questions/beta/`) plus the 19 human questions, same settings as the baseline (one
search, no rewrites, top 20, qwen3). Experiment indexes were built from a copy of `data/`. Saved runs:
`evals/results/runs/*split*` (A and B) and `*final_*` (A re-run with the final code: identical to A).

### Repo named (filtered), MRR

| Set | n | Baseline | A modules | B modules + parts |
|---|---|---|---|---|
| mes-repo | 17 | 0.702 | 0.692 | 0.692 |
| qms-repo | 15 | 0.933 | 0.933 | 0.933 |
| zendesk-co-shipments | 10 | 0.833 | 0.833 | 0.833 |
| thrs-customer-portal | 17 | 0.738 | **0.858** | **0.860** |
| material-tracking | 21 | 0.384 | **0.442** | 0.402 |
| human questions (mes + qms) | 19 | 0.597 | 0.571 | 0.571 |
| **80 beta questions pooled** | 80 | 0.686 | **0.724** | 0.714 |
| paired change vs baseline | | | +0.039 [+0.007, +0.080] | +0.028 [-0.002, +0.065] |

R@20 on the 80: 0.91 baseline, 0.95 A, 0.96 B. The four repos other than Material Tracking pool to 0.793, 0.825 (A).

### Config (the reason for the change)

| Material Tracking | abandon timeout (bk004) | minimum reads (bk005) | antenna ports (bk016) | config MRR |
|---|---|---|---|---|
| baseline | not in top 20 | not in top 20 | rank 4 | 0.083 |
| A | rank 8 | rank 1 | rank 4 | **0.458** |
| B | rank 9 | rank 2 | rank 4 | 0.287 |

All 9 config questions across the five repos: 0.42 baseline, 0.58 A, 0.52 B. n is small.

### No repo named (all 9 repos searched), MRR

| Set | Baseline | A | B |
|---|---|---|---|
| 80 beta pooled | 0.558 | **0.597** (+0.039 [+0.008, +0.077]) | 0.565 (+0.007 [-0.031, +0.045]) |
| mes-repo | 0.564 | 0.563 | 0.496 |
| material-tracking | 0.410 | 0.462 | 0.390 |

## Why B was rejected

It added 194 chunks (+24% on Material Tracking) for a gain over baseline that is not distinguishable from zero. It
raised R@20 a little and rescued a few deep misses (bk021 19 to 10, bk019 14 to 9) but pushed some rank-1 answers
to rank 2 (bk003, bk005), so Material Tracking was worse than with A alone (0.402 vs 0.442). With no repo named,
parts from other repos crowd the results: mes-repo fell 0.563 to 0.496 although no C# chunk changed. It also needed
an id suffix, a parent lookup and result collapsing.

## Reading the results

- A's gain is real but modest and concentrated: THRS (its `server.js` routes were one module chunk) and the three
  Material Tracking config questions. Other repos are flat within noise. It is a confirmed fix for the problem
  found, not a broad quality gain.
- One-rank moves on C# questions (mes bm012 2 to 3, bm016 10 to 11, human c006 1 to 2) are keyword-score drift,
  not chunking: for bm012 the vector list is identical across indexes and only the 5th keyword result reorders,
  because keyword statistics are table-wide and other repos' chunks changed. Expect +-1 rank noise on any repo
  whenever chunks change anywhere.
- Material Tracking is still the weakest repo (0.44): duplicated logic and crowded vocabulary are not chunk-size
  problems.

## Caveats

Questions were written by a session that had read the engine (see `beta_compare.md`), n is small, and this is
retrieval only (one search, no rewrites). Agent runs on index A were not repeated. The thresholds (1,500 / 2,200)
came from the size distribution of the existing index, not from tuning on these questions.
