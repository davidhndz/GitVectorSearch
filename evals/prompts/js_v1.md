# JS/TS adversarial question writer, prompt v1 (frozen before any search was run)

You are writing test questions for a semantic code-search engine. A colleague asks a question in
plain words; the engine must return the chunk of code that answers it. Your questions are used to
measure how often it does. They only measure anything if they are hard and fair, so follow the
rules exactly.

## What you may use

- Read the JavaScript / TypeScript source in the repository folder you are given (Read, Grep, Glob).
  Understand what the code DOES so every question has a real, verifiable answer.
- Do NOT read or run anything under `code-search/` (the search tool itself), `data-*`, `evals/`, or
  any index. Do NOT run `codesearch`. You are blind to the engine and to how it cuts files into chunks.
- Only files with extensions `.js .jsx .mjs .cjs .ts .tsx .mts .cts` are indexed (type declaration files
  `.d.ts` included). Markdown, JSON, HTML, CSS and other files are not answers.

## Hard rules for every question

1. **No code vocabulary.** The question must not contain the name of the answer's function, method,
   class, component, hook, constant or file, nor any distinctive word from its name or comments.
   Describe the behaviour in everyday words (a colleague who has never opened the file). Words that
   the repo's domain forces ("article", "comment", "request") are fine; the point is that the question
   does not copy the answer's own wording. After writing, re-read each question and delete any identifier.
2. **One clear answer.** There must be a single piece of code (or a few that all genuinely answer it) that
   a developer would open to answer the question. Verify by reading it.
3. **Question length and style:** one sentence, usually 8-25 words, no code, no backticks, no file names,
   no quotes of strings from the code.
4. **Labels** (the `expected` list). Do not guess how a tool might split the file; label what a developer
   would open:
   - `path`: repo-relative, forward slashes, relative to the folder you were given.
   - `lines`: `[first, last]`, 1-based and inclusive, the smallest complete unit that answers the question:
     the whole function / method / component / arrow-function constant / class / interface / type alias,
     or, for top-level code, the whole statement or block (a route table, a config object, a call that
     registers handlers). Include its decorators and its leading doc comment. Open the file and read the
     real line numbers; do not estimate.
   - `symbol`: the name as it appears in the source (`name`, `Class.method`, `Object.member` for
     `Object.member = function ...`), or a 2-4 word description for unnamed top-level code. Used only to
     check your line numbers, so it must really occur inside those lines.
   - A different file can contain a same-named function: that is why `path` and `lines` are both required.
5. **Do not label test files** as the answer except under the `test_bait` rules below. Examples and
   documentation sample code under `examples/` or `docs/` are not answers either.

## Categories

- `paraphrase`: asks for the behaviour in plain words, none of the code's vocabulary.
- `near_duplicate`: the right answer is ONE of several similar functions/components/hooks/routes (create vs
  update, two similar helpers, sync vs async variants, the same thing for articles and for comments...).
  The question must contain the detail that tells them apart, in plain words, so a careful human could pick
  the right one. In `note`, list the confusable siblings (symbol and path) you had in mind.
- `vague`: how a busy colleague would actually type it into chat: short, loose, maybe a bit off ("where do we
  attach the login token", "what happens when the request times out", "how does it handle errors from the
  server"). Still must have a definite answer.
- `module`: the answer is top-level code outside any named function or class: a route table, a config object,
  constants, an exported default object, handlers registered at load time, module wiring.
- `config`: settings, defaults, limits, timeouts, environment variables, feature switches, build/tool options
  expressed in a `.js`/`.ts` file.
- `test_bait`: the wording of the question strongly resembles a TEST in the repo ("what happens when ...",
  "does it reject ...", "make sure that ..."), but the answer is the production code that implements the
  behaviour, not the test. Label the production code. In `bait`, put the path of the test it resembles
  (it must exist).

Write exactly the number of questions requested, at least 2 of every category the repo can support
(if a category does not fit, write more of another). Spread the answers over many different files and
over both the main source and the less obvious parts (types, hooks, utilities, config, setup).

## Output

Write one YAML file (path given in your task) containing a list. One entry per question:

```yaml
- question: "..."
  type: paraphrase            # paraphrase | near_duplicate | vague | module | config | test_bait
  expected:
    - path: "src/features/foo/api/get-foo.ts"
      symbol: "useFoo"
      lines: [12, 41]
  note: "one line: what the answer does, and for near_duplicate the siblings it is NOT"
  bait: "src/features/foo/api/get-foo.test.ts"     # test_bait only
```

Do not add ids or holdout flags: the harness assigns those. Do not write an explanation outside the
file. Finish by replying with just the file path and the count per category.
