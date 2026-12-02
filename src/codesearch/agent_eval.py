"""Head-to-head agent trial: built-in grep/read tools versus the code-search MCP tools, both driven
through headless Claude Code (`claude -p --output-format stream-json`). This module holds the pure
logic (prompt, citation scoring, telemetry from the event stream); scripts/agent/agent_trial.py runs it.

Prompt and scoring rules are frozen in evals/prompts/agent_v1.md.
"""
import json
import re
from collections import Counter
from dataclasses import dataclass

from codesearch.evaluate import Expected, Question

ARMS = ("grep", "mcp", "github")
DEFAULT_ARMS = ("grep", "mcp")      # `github` needs a token and spends GitHub API quota: ask for it with --arms
MCP_SERVER_NAME = "code-search"
MCP_TOOLS = [f"mcp__{MCP_SERVER_NAME}__{t}" for t in ("list_repos", "search_code", "read_code", "get_outline")]
GREP_TOOLS = ["Grep", "Glob", "Read"]
# The GitHub plugin (anthropics/claude-plugins-official, external_plugins/github) is GitHub's own MCP server at
# api.githubcopilot.com/mcp/. Only its read tools for finding and reading code are allowed in the trial; the
# server still advertises all of its tools (that is part of what the plugin costs), but a call to any other is
# denied in headless mode and marks the run invalid.
GITHUB_SERVER_NAME = "github"
GITHUB_TOOLS = [f"mcp__{GITHUB_SERVER_NAME}__{t}" for t in ("search_code", "get_file_contents", "search_repositories")]
GITHUB_TOKEN_ENV = "GITHUB_PERSONAL_ACCESS_TOKEN"   # the plugin's own .mcp.json reads this variable
CHARS_PER_TOKEN = 3.5      # rough, for sizes of tool results only; real token counts come from usage

PROMPT = """\
A colleague asked a question about our company's source code. Find the code that answers it, then
reply in at most 4 short sentences.
{location}

Question: {question}

End your reply with one final line in exactly this form (JSON after the colon, 1 to 3 entries: the
code a developer would open to answer the question):
CITATIONS: [{{"repo": "<repo name>", "path": "<repo-relative path, forward slashes>", "symbol": "<Class.method, function name, or Class; empty for top-level code>"}}]
"""


def build_prompt(question: str, arm: str, repo_paths: dict[str, str], github_repos: dict[str, str] | None = None) -> str:
    """`github_repos` maps each repo name to its GitHub `owner/repo` (the github arm is told where the code
    lives the way the grep arm is told its folders, and cites by the same repo names)."""
    if arm == "grep":
        where = "; ".join(f"{name} = {path}" for name, path in repo_paths.items())
        location = (f"The source repositories are checked out at: {where}. "
                    "Use the repo names exactly as written here in the citation.")
    elif arm == "github":
        where = "; ".join(f"{name} = {slug}" for name, slug in (github_repos or {}).items())
        location = (f"The source repositories are on GitHub: {where} (name = owner/repo). "
                    "In the citation use the name before the equals sign, not the owner/repo.")
    else:
        location = "Use the repo names exactly as the search tool reports them."
    return PROMPT.format(location=location, question=question)


# ---------- scoring ----------

def parse_citations(text: str) -> list[dict] | None:
    """The JSON list after the last `CITATIONS:` in the reply, or None if absent or unreadable."""
    idx = text.rfind("CITATIONS:")
    if idx < 0:
        return None
    raw = text[idx + len("CITATIONS:"):].strip().strip("`").strip()
    start = raw.find("[")
    if start < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(raw[start:])
    except ValueError:
        return None
    return [c for c in data if isinstance(c, dict)] if isinstance(data, list) else None


def normalize_path(path: str, roots: list[str] = ()) -> str:
    p = (path or "").replace("\\", "/").strip()
    for root in roots:
        r = root.replace("\\", "/").rstrip("/")
        if p.lower().startswith(r.lower() + "/"):
            p = p[len(r) + 1:]
    if p.startswith("./"):
        p = p[2:]
    return p.lower()


def citation_matches(c: dict, e: Expected, q_repo: str | None, roots: list[str] = ()) -> bool:
    want_repo = e.repo or q_repo
    if want_repo and c.get("repo") and c["repo"] != want_repo:
        return False
    if e.path:
        cp, ep = normalize_path(c.get("path", ""), roots), normalize_path(e.path)
        if not cp or not (cp == ep or cp.endswith("/" + ep)):
            return False
    # A label whose symbol is just the file's stem names top-level (module) code: the file is the answer
    module_label = bool(e.path and e.symbol and e.symbol.lower() == normalize_path(e.path).rsplit("/", 1)[-1].rsplit(".", 1)[0])
    if e.symbol and not module_label:
        cs, es = (c.get("symbol") or "").lower(), e.symbol.lower()
        # a bare label ("GetStatusAsync", as the beta/line-range question files write them) also accepts
        # "Class.GetStatusAsync"; a qualified label ("Class.Method") still needs the exact name
        if cs != es and not ("." not in es and cs.rsplit(".", 1)[-1] == es):
            return False
    return bool(e.path or e.symbol)


def grade(final_text: str, q: Question, roots: list[str] = ()) -> dict:
    cites = parse_citations(final_text or "")
    strict = bool(cites) and any(citation_matches(c, e, q.repo, roots) for c in cites for e in q.expected)
    low = (final_text or "").lower().replace("\\", "/")
    mentioned = any((e.symbol and e.symbol.lower() in low) or (e.path and e.path.lower() in low) for e in q.expected)
    return {"correct": strict, "mentioned": mentioned, "citations": cites, "parse_error": cites is None}


# ---------- telemetry from the event stream ----------

def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def _needles(q: Question) -> list[str]:
    out = []
    for e in q.expected:
        if e.path:
            out.append(e.path.replace("\\", "/").lower())
        if e.symbol:
            out += [e.symbol.lower(), e.symbol.rsplit(".", 1)[-1].lower()]
    return [n for n in out if len(n) > 3]


def summarize(events: list[tuple[float, dict]], q: Question | None = None) -> dict:
    """Telemetry of one run. `events` = [(seconds since start, stream-json event)]."""
    init = next(((t, e) for t, e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
    result = next((e for _, e in events if e.get("type") == "result"), None)
    t_end = events[-1][0] if events else 0.0
    sent = next((t for t, e in events if e.get("type") == "harness" and e.get("subtype") == "user_sent"), None)
    t_start = sent if sent is not None else (init[0] if init else 0.0)    # agent time starts when the question is sent

    turns: dict[str, dict] = {}
    calls: dict[str, dict] = {}
    for t, e in events:
        if e.get("type") == "assistant":
            m = e.get("message", {})
            mid = m.get("id") or f"turn{len(turns)}"
            turn = turns.setdefault(mid, {"t": t, "usage": {}, "tools": []})
            if m.get("usage"):
                turn["usage"] = m["usage"]              # the last event of a message carries its final usage
            for b in m.get("content", []):
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    turn["tools"].append(b.get("name", ""))
                    calls[b["id"]] = {"name": b.get("name", ""), "t_call": t, "turn": len(turns),
                                      "input_chars": len(json.dumps(b.get("input", {})))}
        elif e.get("type") == "user":
            for b in (e.get("message", {}).get("content") or []):
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                    text = _text_of(b.get("content"))
                    calls[b["tool_use_id"]].update(
                        t_result=t, result_chars=len(text), is_error=bool(b.get("is_error")), text=text)

    ordered = sorted(calls.values(), key=lambda c: c["t_call"])
    first_seen = None
    if q is not None:
        needles = _needles(q)
        for i, c in enumerate(ordered, 1):
            low = c.get("text", "").replace("\\", "/").lower()
            if any(n in low for n in needles):
                first_seen = {"t": round(c.get("t_result", c["t_call"]) - t_start, 2), "tool_calls": i, "tool": c["name"]}
                break

    usage = (result or {}).get("usage", {})
    inp, cc, cr, out = (usage.get(k, 0) for k in
                        ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
    final_text = (result or {}).get("result", "") if isinstance(result, dict) else ""
    return {
        "model": (init[1].get("model") if init else None),
        "mcp_servers": (init[1].get("mcp_servers") if init else None),
        "init_tools": (init[1].get("tools") if init else None),
        "t_init": round(init[0], 2) if init else None,
        "wall_s": round(t_end, 2),
        "startup_s": round(t_start, 2),               # process + MCP-server start-up, before the question was sent
        "agent_s": round(t_end - t_start, 2),         # question sent -> final answer
        "api_ms": (result or {}).get("duration_api_ms"),
        # the API reports a changed tool list mid-run (e.g. account connectors attaching late): the run is not clean
        "tools_changed": sum(1 for _, e in events if e.get("type") == "assistant" and
                             ((e.get("message", {}).get("diagnostics") or {}).get("cache_miss_reason") or {}).get("type") == "tools_changed"),
        "is_error": bool(result is None or result.get("is_error")),
        "stop": (result or {}).get("subtype") if result else "no_result",
        "terminal_reason": (result or {}).get("terminal_reason"),
        "permission_denials": len((result or {}).get("permission_denials") or []),
        "cost_usd": (result or {}).get("total_cost_usd"),
        "turns": len(turns),
        "num_turns": (result or {}).get("num_turns"),
        "tokens": {
            "input": inp, "cache_creation": cc, "cache_read": cr, "output": out,
            "context_in": inp + cc + cr,            # everything the model read, summed over turns
            "total": inp + cc + cr + out,
        },
        "per_turn": [
            {"t": round(v["t"], 2), "tools": v["tools"],
             "context_in": sum(v["usage"].get(k, 0) for k in
                               ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
             "output": v["usage"].get("output_tokens", 0)}
            for v in turns.values()
        ],
        "tool_calls": len(ordered),
        "tool_counts": dict(Counter(c["name"] for c in ordered)),
        "tool_result_chars": sum(c.get("result_chars", 0) for c in ordered),
        "tool_result_tokens_est": round(sum(c.get("result_chars", 0) for c in ordered) / CHARS_PER_TOKEN),
        "tool_errors": sum(1 for c in ordered if c.get("is_error")),
        "tools_used": sorted({c["name"] for c in ordered}),
        "first_seen": first_seen,
        "final_text": final_text,
    }


def describe_input(tool: str, inp: dict) -> str:
    """One readable line for a tool call's arguments."""
    short = tool.rsplit("__", 1)[-1]
    inp = inp or {}
    if short == "search_code":
        extras = [f"{len(inp[k])} {k}" for k in ("alternatives", "identifiers") if inp.get(k)]
        extras += ["hypothetical_code"] if inp.get("hypothetical_code") else []
        return f'"{inp.get("query", "")}"' + (f" + {', '.join(extras)}" if extras else "") + \
               (f" [repo={inp['repo']}]" if inp.get("repo") else "")
    if short == "read_code":
        return f"{inp.get('repo', '')}/{inp.get('path', '')}:{inp.get('start_line', 1)}-{inp.get('end_line', '')}"
    if short == "get_file_contents":      # GitHub's reader
        return f"{inp.get('owner', '')}/{inp.get('repo', '')}/{inp.get('path', '')}" + (f"@{inp['ref']}" if inp.get("ref") else "")
    if short == "get_outline":
        return f"{inp.get('repo', '')}/{inp.get('path', '')}" + (f" symbol={inp['symbol']}" if inp.get("symbol") else "")
    if short == "Grep":
        return f'"{inp.get("pattern", "")}" in {inp.get("path", ".")}' + (f" glob={inp['glob']}" if inp.get("glob") else "")
    if short == "Glob":
        return f'{inp.get("pattern", "")} in {inp.get("path", ".")}'
    if short == "Read":
        extra = f" offset={inp['offset']}" if inp.get("offset") else ""
        return f"{inp.get('file_path', '')}{extra}" + (f" limit={inp['limit']}" if inp.get("limit") else "")
    text = json.dumps(inp)
    return text if len(text) < 200 else text[:197] + "..."


def tool_timeline(events: list[tuple[float, dict]]) -> list[dict]:
    """Every tool call of a run in order: what was called, when (seconds after the question was sent),
    how long the tool took and how big its result was."""
    sent = next((t for t, e in events if e.get("type") == "harness" and e.get("subtype") == "user_sent"), None)
    init = next((t for t, e in events if e.get("type") == "system" and e.get("subtype") == "init"), 0.0)
    t0 = sent if sent is not None else init
    calls: dict[str, dict] = {}
    for t, e in events:
        if e.get("type") == "assistant":
            for b in e.get("message", {}).get("content", []):
                if isinstance(b, dict) and b.get("type") == "tool_use" and b["id"] not in calls:
                    calls[b["id"]] = {"tool": b.get("name", "").replace("mcp__code-search__", "").replace("mcp__github__", "gh:"),
                                      "input": describe_input(b.get("name", ""), b.get("input")),
                                      "t_call": round(t - t0, 2)}
        elif e.get("type") == "user":
            for b in (e.get("message", {}).get("content") or []):
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                    c = calls[b["tool_use_id"]]
                    chars = len(_text_of(b.get("content")))
                    c.update(latency_s=round(t - t0 - c["t_call"], 2), result_chars=chars,
                             result_tokens_est=round(chars / CHARS_PER_TOKEN), is_error=bool(b.get("is_error")))
    out = sorted(calls.values(), key=lambda c: c["t_call"])
    for i, c in enumerate(out, 1):
        c["n"] = i
    return out


def tools_allowed_for(arm: str, used: list[str]) -> bool:
    """True if a run only used the tools its arm is meant to have (a leak invalidates the run)."""
    allowed = set({"grep": GREP_TOOLS, "github": GITHUB_TOOLS}.get(arm, MCP_TOOLS))
    return all(u in allowed for u in used)
