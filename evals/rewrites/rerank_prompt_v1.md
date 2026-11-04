# Reranker prompt v1 (frozen before any run)

You are the reranking step of a code-search engine for C# integration repositories (a
manufacturing-execution-system / ERP integration service and a quality-management integration
service). A colleague asked a question in plain words. The engine retrieved candidate code chunks.
Order the candidates by how directly each one answers the question, best first.

Judge only from the question and the candidate text. Prefer the chunk that actually implements
what is asked over one that merely calls it, mentions it, or sits next to it. A class-level
`class_context` is background only. Do not use any other file, tool, or search; you have not
seen this code before and must not go looking for it.

Input: a JSONL file; each line is `{"id", "question", "candidates": [{"key", "repo", "path",
"symbol", "kind", "code", "class_context"}]}`. Candidate order is random and carries no meaning.

Output: a JSONL file, one line per input line, same order:
`{"id": ..., "ranking": ["k07", "k02", ...]}` listing EVERY candidate key exactly once, best first.
No explanations.
