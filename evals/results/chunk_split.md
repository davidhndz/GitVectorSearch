# Splitting oversized chunks: result (branch `chunk-split-oversized`, 2026-11-25)

Change (Python and JS/TS only, `src/codesearch/chunker.py`, constants in `config.py`):

- **Module blocks (A).** Top-level code over 2,200 characters is cut at blank-line and comment boundaries into
  blocks of about 1,500 characters. Smaller module chunks are unchanged.
- **Function parts (B, on top of A).** A function over 4,000 characters keeps its whole-function chunk and also
  gets `_part` sub-chunks (about 1,500 characters) whose embedded text carries the signature. Search shows a
  part as its parent function; `get_outline` / `read_code` ignore parts.
- Switches: `CODESEARCH_SPLIT_MODULES=0`, `CODESEARCH_SPLIT_FUNCTIONS=0`.

## Proof that nothing else moved

`scripts/chunking/snap_chunks.py --diff` over all 9 registered repos (2,794 chunks before):
C#, JSON, Markdown, XML and YAML: **0 chunks differ** (code and embedded text). Python 130 and JS/TS 107
chunks differ, 224 added. Module blocks add 29 chunks, function parts add 194 (189 function, 5 method).
Material Tracking 695 to 716 (A) to 889 (B); THRS 97 to 105 (A) to 126 (B).

Unit tests: 192 existing plus new ones for the splitter, parts, both switches, C# untouched, id uniqueness,
outline hiding and parent display.

## Evals

Same 80 frozen questions (`evals/questions/beta/`) plus the 19 human questions, same settings as the baseline
(one search, no rewrites, top 20, qwen3). Experiment indexes `data-split-mod` (A) and `data-split-all` (B),
built from a copy of `data/` so the live index was never touched. Saved runs: `evals/results/runs/*split*`.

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

R@20 on the 80: 0.91 baseline, 0.95 A, 0.96 B. The four repos other than Material Tracking pool to 0.793, 0.825
(A), 0.826 (B).

### Does it help config? Yes (the Material Tracking constants)

| bk004 abandon timeout | bk005 minimum reads | bk016 antenna ports | config MRR |
|---|---|---|---|
| base: not in top 20 | not in top 20 | rank 4 | 0.083 |
| A: rank 8 | rank 1 | rank 4 | **0.458** |
| B: rank 9 | rank 2 | rank 4 | 0.287 |

Across all 9 config questions in the five repos: 0.42 baseline, 0.58 A, 0.52 B (n is small).

### No repo named (all 9 repos searched), MRR

| Set | Baseline | A | B |
|---|---|---|---|
| 80 beta pooled | 0.558 | **0.597** (+0.039 [+0.008, +0.077]) | 0.565 (+0.007 [-0.031, +0.045]) |
| mes-repo | 0.564 | 0.563 | **0.496** |
| material-tracking | 0.410 | 0.462 | 0.390 |
| thrs | 0.666 | 0.788 | 0.788 |

## Reading the results

- **A (module blocks) is a clear, cheap win**: it fixes the config questions, lifts THRS too (server.js routes were
  one module chunk), costs 29 extra chunks, and does not hurt any repo beyond one-rank noise.
- **B (function parts) is not a win on this evidence.** It adds 194 chunks (+24% on Material Tracking), raises
  R@20 a little and rescues a few deep misses (bk021 19 to 10, bk019 14 to 9), but it pushes some answers that
  were rank 1 down to 2 (bk003, bk005), so Material Tracking MRR is lower than with A (0.402 vs 0.442). With no
  repo named, parts from other repos crowd the results: mes-repo falls 0.563 to 0.496 although no C# chunk changed.
  The gain over A is not distinguishable from zero and the loss in the all-repos setting is a real cost.
- The one-rank moves on C# questions (mes bm012 2 to 3, bm016 10 to 11, human c006 1 to 2) are keyword-score drift,
  not chunking: for bm012 the vector list is identical across all three indexes, and only the keyword list
  reorders its 5th item, because keyword statistics are table-wide and other repos' chunks changed. Expect +-1
  rank noise on any repo whenever chunks change anywhere.

## Caveats

Same as `beta_compare.md`: questions written by a session that had read the engine, small n, retrieval only (one
search, no rewrites). Agents rewrite and read code, so the effect on agent runs is untested; the two Material
Tracking agent misses that were duplicated logic would not change. Thresholds (1,500 / 2,200 / 4,000) were set from
the size distribution, not tuned on these questions.

## To adopt A on the live index

Re-index with `--force`. The experiment cache `data-split-all/embed_cache.sqlite` already holds every new
vector (copy it over `data/embed_cache.sqlite` first and the rebuild embeds almost nothing). If B is not wanted,
set `CODESEARCH_SPLIT_FUNCTIONS=0`, or change the default in `config.py`.
