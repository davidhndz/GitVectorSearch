# code-search as an MCP server (Claude Desktop and other MCP clients)

Local, stdio, no authentication: each person runs it against their own index. The chat model rewrites
the question (alternative wordings, guessed identifiers, a hypothetical snippet) and reads the code it
finds, so the server contains no LLM.

## Tools

| Tool | Use |
|------|-----|
| `list_repos` | Repo names, descriptions, last indexed commit, languages. The repos are already in the server instructions, so the model only calls this when the repo it needs is not listed. |
| `search_code` | Hybrid search. Takes `query`, `alternatives`, `identifiers`, `hypothetical_code`, `repo`, `language`, `limit`, `include_tests`. Returns plain text: `N. repo/path:start-end symbol` per hit (default 7). The first real code hit comes with its full code (numbered, capped at 60 lines); the others with a ~300-character preview. |
| `read_code` | Numbered lines of an indexed file (default window 80 lines), or exactly one function/class with `symbol=`, as it was when indexed (`exact: false` plus a warning if it changed since). Only indexed files; no `..` or absolute paths. |
| `get_outline` | Every function/method/class of a file with line ranges, plus signature summaries of large classes. |

## Set it up

1. Ollama running with `qwen3-embedding:0.6b`, and your repos indexed (`codesearch repos`).
2. Install the extra once: `.venv\Scripts\python.exe -m pip install -e ".[mcp]"`
3. Check it from a terminal: `.venv\Scripts\python.exe -m codesearch.mcp_server --check`
4. Claude Desktop: Settings > Developer > Edit Config, add the block below, restart Desktop.

```json
{
  "mcpServers": {
    "code-search": {
      "command": "C:\\Users\\david.hernandez\\source\\repos\\SemanticRepoSearch\\code-search\\.venv\\Scripts\\python.exe",
      "args": ["-m", "codesearch.mcp_server"]
    }
  }
}
```

To point it at the Python experiment index instead, add
`"env": {"CODESEARCH_DATA_DIR": "data-python", "CODESEARCH_REGISTRY": "evals/registries/python.yaml"}`.

To exercise the same stdio path without Desktop: `python scripts/mcp_smoke.py "your question"`.

## Try these

- where do we send information to promanage and how is it tracked?
- how do we get the status of a sync from promanage
- how do we insert logs into azure sql?
- how do we retreive the station mappings?
- where do we process jobs in the pipeline?

## Good to know

- Give each repo a one-line `description:` in `repos.yaml`. It goes into the server instructions (built when the server starts, so restart Desktop after adding a repo) and the model uses it to choose `repo`.
- Why this shape: in measured agent runs about three quarters of the tokens were the fixed prompt re-read on every request, so the changes aim at fewer requests (repos in the instructions, the top hit's code in the search reply, `read_code` by symbol) before smaller replies.
- Results come from the index, which records the commit it was built from. Re-run `codesearch index` after pulls.
- Searching all repos is less accurate than naming one (MRR 0.62 vs 0.57 on the Python set), so the tool
  description asks the model to pass `repo` when it knows it.
- Logs go to stderr only; stdout is the protocol channel.
- List arguments (`alternatives`, `identifiers`) must be sent as arrays of strings. In an agent trial, half of the
  first attempts failed validation because the tool text read like prose; per-argument "JSON array of strings"
  descriptions removed the failures (21 of 42 searches rejected before, 0 of 22 after; see
  `evals/results/agent/js40b/`). Keep wording like that when editing the tool descriptions.
- Agent trial: `scripts/agent/agent_trial.py` drives headless Claude Code against these tools and
  `scripts/agent/js_agent_report.py` builds the per-query report (see `docs/HANDOFF.md`).
- Not built yet: shared hosting with per-repo access control, HTML/CSS/SQL chunking.

## HTTP mode, for remote clients such as ChatGPT (proof of concept, public code only)

ChatGPT connects to a remote MCP server over HTTPS (SSE or streamable HTTP), on ChatGPT web, and supports OAuth or
no authentication only (OpenAI's docs list no bearer-token or custom-header option). It cannot start a local stdio
server. HTTP mode exists for that; stdio stays the default for Claude Desktop.

**There is no authentication yet.** Anyone who can reach the URL can read the indexed code, so the server refuses to
start with `--http` unless you also pass `--no-auth`. Use it only with an index of public code, such as the JS/TS
experiment index (express, axios, bulletproof-react, angular-realworld):

```powershell
$env:CODESEARCH_DATA_DIR = "data-js"; $env:CODESEARCH_REGISTRY = "evals/registries/js.yaml"
.venv\Scripts\python.exe -m codesearch.mcp_server --http --no-auth --port 8765
# serves http://127.0.0.1:8765/mcp (this computer only); the repos and the index are printed on start
```

Options: `--host` (default `127.0.0.1`), `--port`, `--path`, `--stateless`, `--allowed-host HOSTNAME` and
`--allowed-origin ORIGIN` (repeatable). DNS-rebinding protection is on: only localhost is accepted until the
tunnel's hostname is named with `--allowed-host`. All four tools are marked read-only, which stops ChatGPT treating
them as write actions that need confirmation.

Reaching it from ChatGPT needs a public HTTPS URL (or OpenAI's Secure MCP Tunnel, which needs an OpenAI Platform
account, a runtime API key and OpenAI's `tunnel-client` run on your side, linked to your ChatGPT workspace; setup is in
OpenAI's "Secure MCP Tunnel" developer guide). With a public tunnel, start the server with the tunnel's hostname, e.g.
`--allowed-host abc.example-tunnel.com`. In ChatGPT (web): Plugins, plus button, **Add custom MCP server**, enter the
URL ending in `/mcp`, authentication **No authentication**, then **Create as a plugin** and install it; start a new chat
and type `@` to pick the plugin. Which plans can do this: Business and Enterprise/Edu have full support, Pro is limited
to read/fetch tools (our tools are all read-only), Plus is not mentioned in OpenAI's pages.

Check the server without ChatGPT: `scripts/mcp_http_check.py [URL]` runs a real MCP client against it.
