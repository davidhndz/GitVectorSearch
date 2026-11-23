# Python "hidden function" question writer, prompt v1 (frozen before change 3 was built)

Follow `evals/prompts/python_v1.md` (rules 1-3, the label format and the output format) with these
overrides. Purpose: the chunker currently cannot see a function or class that is defined inside a
top-level `if`, `try`/`except`/`else`, or `with` block (it ends up inside a mixed "module" chunk).
We need questions whose answers are exactly such definitions, to measure a fix.

## Task

1. In the given repo, find `def`/`async def`/`class` definitions that sit INSIDE a top-level
   compound statement (`if ...:`, `try:`, `except ...:`, `else:`, `with ...:`) of a non-test
   source file. Do not count definitions at column 0 of the file, nor methods of a class that is
   itself at column 0. Typical places: `try: ... except ImportError: def fallback(...)`, a
   `if sys.version_info ...:` block with a compatibility implementation.
2. For each of up to the number requested, write a question about the behaviour of ONE such
   definition (any category: paraphrase / vague / near_duplicate / config), obeying rule 1 (no
   code vocabulary), rule 2 (one clear answer) and rule 3 (style).
3. If a definition name is defined twice (try and except branches), pick one that has a distinctive
   behaviour and say which branch in `note`.
4. Label with the DEFINITION's own symbol (plain function `name`; method of a top-level class
   `Class.method` is NOT hidden, so do not use those) and its `path`. This is the answer the engine
   should return once the chunker is fixed. Put the 1-based line of the `def` in `note` as
   `line N`.
5. Do not label test files.

Output the same YAML list format as prompt_v1 (question, type, expected, note). If the repo has
fewer qualifying definitions than requested, write fewer and say so in the reply.
