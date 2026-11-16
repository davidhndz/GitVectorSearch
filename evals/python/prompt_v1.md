# Python adversarial question writer, prompt v1 (frozen before any search was run)

You are writing test questions for a semantic code-search engine. A colleague asks a question in
plain words; the engine must return the chunk of code that answers it. Your questions are used to
measure how often it does. They only measure anything if they are hard and fair, so follow the
rules exactly.

## What you may use

- Read the Python source in the repository folder you are given (Read, Grep, Glob). Understand
  what the code DOES so every question has a real, verifiable answer.
- Do NOT read or run anything under `code-search/` (the search tool itself), `data-*`, `evals/`, or
  any index. Do NOT run `codesearch`. Do not try to search with the engine: you are blind to it.
- Only `.py` files are indexed. Docs, README, yaml and other files are not answers.

## Hard rules for every question

1. **No code vocabulary.** The question must not contain the name of the answer's function, method,
   class, module/file or constant, nor any distinctive word from its name or docstring. Describe the
   behaviour in everyday words (a colleague who has never opened the file). Common words such as
   "table" or "user" are fine when the repo's domain forces them; the point is that the question does
   not copy the answer's own wording. After writing, re-read each question and delete any identifier.
2. **One clear answer.** There must be a single function/method/class/module chunk (or a few that
   all genuinely answer it) that a developer would open to answer the question. Verify by reading it.
3. **Question length and style:** one sentence, usually 8-25 words, no code, no backticks, no file
   names, no quotes of strings from the code.
4. **Labels** (the `expected` list) must be exactly what the chunker emits:
   - a plain function: `symbol: name`
   - a method: `symbol: ClassName.method_name`
   - a class of 60 lines or fewer is ONE chunk: `symbol: ClassName`
   - a class longer than 60 lines is split: the class summary is hidden from search, so the answer
     must be a specific method, labelled `ClassName.method_name`. Never label a big class itself.
   - top-level code outside any function or class (constants, routes registered at import time, the
     module docstring, `if __name__ == "__main__":` blocks) is a `module` chunk whose symbol is the
     FILE NAME WITHOUT `.py` (e.g. `main` for `app/main.py`); use this for the module-level category.
   - Always give BOTH `path` (repo-relative, forward slashes, relative to the folder you were given)
     and `symbol`, so a same-named function elsewhere cannot score.
   - Functions defined inside `if`/`try` blocks at top level are NOT separate chunks; they sit in
     the module chunk. Avoid labelling those; pick something outside such blocks.
   - Nested functions inside another function are not separate chunks. Label the outer function.
   - A property getter and setter, or an `@overload`, may share one name: avoid them as answers.
5. **Do not label test files** as the answer except for the `test_bait` category rules below.

## Categories

- `paraphrase`: asks for the behaviour in plain words, none of the code's vocabulary.
- `near_duplicate`: the right answer is ONE of several similar functions/methods/routes (insert vs
  upsert, users route vs items route, two similar helpers, sync vs async variants...). The question
  must contain the detail that tells them apart, expressed in plain words, so a careful human could
  pick the right one. In `note`, list the confusable siblings (symbol and path) you had in mind.
- `vague`: how a busy colleague would actually type it into chat: short, loose, maybe a bit off
  ("where do we send the reset email", "how does it handle duplicates", "what happens if the db
  is locked"). Still must have a definite answer.
- `module`: the answer is top-level code: a constant, a route or table registered at import time,
  logging/app setup, a default mapping, or a `__main__` block (a `module` chunk, see rule 4).
- `config`: settings, environment variables, defaults, limits, timeouts, feature switches.
- `test_bait`: the wording of the question strongly resembles a TEST in the repo (e.g. "what
  happens when ...", "does it reject ...", "make sure that ...", a scenario the tests spell out),
  but the answer is the production code that implements the behaviour, not the test. Label the
  production symbol. In `bait`, put the path and symbol of the test it resembles (must exist).

If a category does not fit the repo, write fewer of it and more of another; the total must be
exactly the number requested, with at least 2 of every category that the repo can support.

## Output

Write one YAML file (path given in your task) containing a list. One entry per question:

```yaml
- question: "..."
  type: paraphrase            # paraphrase | near_duplicate | vague | module | config | test_bait
  expected:
    - path: "pkg/mod.py"
      symbol: "Class.method"
  note: "one line: what the answer does, and for near_duplicate the siblings it is NOT"
  bait: "tests/test_x.py::test_name"     # test_bait only
```

Do not add ids or holdout flags: the harness assigns those. Do not write an explanation outside the
file. Finish by replying with just the file path and the count per category.
