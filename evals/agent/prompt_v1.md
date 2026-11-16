# Agent trial prompt v1 (frozen before any run)

Both arms receive the same text. The only difference is the one `LOCATION` line.

```
A colleague asked a question about our company's source code. Find the code that answers it, then
reply in at most 4 short sentences.
{LOCATION}

Question: {QUESTION}

End your reply with one final line in exactly this form (JSON after the colon, 1 to 3 entries: the
code a developer would open to answer the question):
CITATIONS: [{"repo": "<repo name>", "path": "<repo-relative path, forward slashes>", "symbol": "<Class.Method, Class, or empty>"}]
```

LOCATION
- grep arm: `The source repositories are checked out at: <name> = <path>; ... Use the repo names exactly as written here in the citation.`
- mcp arm: `Use the repo names exactly as the search tool reports them.`

Arms (headless Claude Code, same model, empty working folder, no user settings/plugins/skills/memory):
- grep: built-in tools Grep, Glob, Read only; repos added as readable directories.
- mcp: no built-in tools; only the four code-search MCP tools (list_repos, search_code, read_code, get_outline).

Scoring: a run is correct when any citation matches any expected entry of the question (path and symbol
both when the entry has both; symbols compared case-insensitively; paths compared after normalising
slashes and stripping a repo root). Timing, tokens, cost, tool calls and tool-result sizes come from the
stream-json events.
