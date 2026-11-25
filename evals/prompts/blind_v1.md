# Language-neutral adversarial question writer, prompt v1 (frozen 2026-11-25, before any search was run)

Derived from `js_v1.md` for repos in any language (C#, Python, JS/TS/JSX). Used for the beta-repo
comparison in `evals/results/beta_compare.md`: the same rules were applied to mes-repo and qms-repo
(the repos with human-written questions) and to the new repos, so the scores can be compared.

Honesty note: unlike the public-repo sets, these questions were NOT written by a fresh subagent. They
were written by the Claude Code session that had read the search engine's source, so the writer was
not fully blind to the engine. Mitigations: this prompt was fixed before reading the target code;
no search was run before the question files were frozen; labels are line ranges read from the source;
holdout is a hash of the question text. Treat the numbers as a like-for-like comparison between repos,
not as an absolute quality score.

## Rules

1. **No code vocabulary.** The question must not contain the name of the answer's function, method, class,
   component, hook, constant or file, nor any distinctive word from its name or comments. Describe the
   behaviour in everyday words, as a colleague who has never opened the file would. Words the domain forces
   ("order", "shipment", "token") are fine. Re-read each question and delete any identifier.
2. **One clear answer.** A single piece of code (or a few that all genuinely answer it) that a developer
   would open to answer the question. Verify by reading it.
3. **Style:** one sentence, usually 8-25 words, no code, no backticks, no file names, no quoted strings.
4. **Labels** (`expected`): label what a developer would open, not how a tool might split it.
   - `path`: repo-relative, forward slashes, relative to the repo root.
   - `lines`: `[first, last]`, 1-based, inclusive, the smallest complete unit that answers the question
     (whole function / method / component / class / config block), including attributes/decorators and
     the leading doc comment. Read the real line numbers from the file.
   - `symbol`: the name as in the source (`Class.Method`, `function_name`, `ComponentName`), or a 2-4 word
     description for unnamed top-level code. It must occur inside those lines.
5. Do not label test files, sample code or docs as the answer.

## Categories

- `paraphrase`: the behaviour in plain words, none of the code's vocabulary.
- `near_duplicate`: the answer is ONE of several similar functions (create vs update, sync vs async, two
  similar mappers or endpoints). The question carries the detail that tells them apart, in plain words.
  In `note`, list the confusable siblings.
- `vague`: how a busy colleague would type it into chat: short, loose. Still has a definite answer.
- `module`: top-level code outside any named function: route tables, dependency-injection wiring, startup
  code, constants.
- `config`: settings, defaults, limits, timeouts, environment variables, options classes, validation of them.
- `test_bait`: wording resembles a test ("what happens when...", "make sure that..."), answer is production
  code. Only when the repo has tests.

Write exactly the requested number of questions, spread over many files (main logic and the less obvious
parts), at least 2 of each category the repo supports; if a category does not fit, write more of another.

## Output

One YAML list. Entry: `question`, `type`, `expected` (list of `path`, `symbol`, `lines`), `note`.
No ids and no holdout flags: the build script assigns them.
