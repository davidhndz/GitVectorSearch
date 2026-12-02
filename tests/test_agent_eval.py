import json

from codesearch.agent_eval import (MCP_TOOLS, build_prompt, citation_matches, grade, normalize_path,
                                   parse_citations, summarize, tools_allowed_for)
from codesearch.evaluate import Expected, Question

Q = Question("c1", "where do we send things?", [Expected(repo="r", symbol="Client.Send")], repo="r")
QP = Question("c2", "where is the contract?", [Expected(repo="r", path="App/Contracts/IRepo.cs")], repo="r")


def test_parse_citations_takes_the_last_line_and_tolerates_noise():
    text = 'It is in Client.\nCITATIONS: [{"repo": "r", "path": "a.cs", "symbol": "Client.Send"}]\n'
    assert parse_citations(text) == [{"repo": "r", "path": "a.cs", "symbol": "Client.Send"}]
    assert parse_citations("CITATIONS: `[{\"path\": \"a.cs\"}]` trailing") == [{"path": "a.cs"}]
    assert parse_citations("no citations here") is None
    assert parse_citations("CITATIONS: not json") is None
    assert parse_citations("CITATIONS: [1, {\"path\": \"a\"}]") == [{"path": "a"}]


def test_symbols_compare_case_insensitively_and_repo_must_match():
    e = Q.expected[0]
    assert citation_matches({"repo": "r", "symbol": "client.send"}, e, "r")
    assert not citation_matches({"repo": "other", "symbol": "Client.Send"}, e, "r")
    assert not citation_matches({"repo": "r", "symbol": "Client.Other"}, e, "r")
    assert not citation_matches({"repo": "r", "symbol": ""}, e, "r")


def test_paths_match_after_slashes_case_and_repo_root_are_normalised():
    roots = ["C:\\src\\Mes"]
    e = QP.expected[0]
    assert citation_matches({"repo": "r", "path": "app\\contracts\\irepo.cs"}, e, "r", roots)
    assert citation_matches({"repo": "r", "path": "C:\\src\\Mes\\App\\Contracts\\IRepo.cs"}, e, "r", roots)
    assert citation_matches({"repo": "r", "path": "./App/Contracts/IRepo.cs"}, e, "r", roots)
    assert not citation_matches({"repo": "r", "path": "Other/IRepo.cs"}, e, "r", roots)
    assert normalize_path("./A/B.cs") == "a/b.cs"


def test_grade_strict_versus_mentioned():
    ok = grade('See Client.Send.\nCITATIONS: [{"repo": "r", "path": "x.cs", "symbol": "Client.Send"}]', Q)
    assert ok["correct"] and ok["mentioned"] and not ok["parse_error"]
    wrong_cite = grade('It is Client.Send.\nCITATIONS: [{"repo": "r", "path": "x.cs", "symbol": "Other.Thing"}]', Q)
    assert not wrong_cite["correct"] and wrong_cite["mentioned"]
    none = grade("I could not find it.", Q)
    assert not none["correct"] and none["parse_error"] and not none["mentioned"]


def test_prompt_differs_only_in_the_location_line():
    paths = {"a": "C:/x/a", "b": "C:/x/b"}
    g, m = build_prompt("how?", "grep", paths), build_prompt("how?", "mcp", paths)
    assert "a = C:/x/a; b = C:/x/b" in g and "C:/x" not in m
    assert g.replace(g.splitlines()[2], "") == m.replace(m.splitlines()[2], "")
    assert "Question: how?" in g and "CITATIONS:" in m


def _events():
    use = {"type": "assistant", "message": {"id": "m1", "content": [
        {"type": "tool_use", "id": "t1", "name": "mcp__code-search__search_code", "input": {"query": "send"}}],
        "usage": {"input_tokens": 3, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 10, "output_tokens": 20}}}
    res = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "found Client.Send in a.cs"}]}]}}
    fin = {"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "done"}],
           "usage": {"input_tokens": 5, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 110, "output_tokens": 30}}}
    result = {"type": "result", "subtype": "success", "is_error": False, "duration_api_ms": 900, "num_turns": 2,
              "total_cost_usd": 0.05, "result": "done", "permission_denials": [],
              "usage": {"input_tokens": 8, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 120, "output_tokens": 50}}
    init = {"type": "system", "subtype": "init", "model": "m", "tools": [],
            "mcp_servers": [{"name": "code-search", "status": "connected"}]}
    return [(0.0, {"type": "system", "subtype": "hook"}), (1.5, init), (3.0, use), (4.0, res), (6.0, fin), (6.1, result)]


def test_summarize_reports_tokens_time_tools_and_first_sighting():
    s = summarize(_events(), Q)
    assert s["tokens"] == {"input": 8, "cache_creation": 100, "cache_read": 120, "output": 50,
                           "context_in": 228, "total": 278}
    assert (s["turns"], s["tool_calls"], s["cost_usd"]) == (2, 1, 0.05)
    assert s["wall_s"] == 6.1 and s["t_init"] == 1.5 and s["agent_s"] == 4.6
    assert s["tool_counts"] == {"mcp__code-search__search_code": 1} and s["tool_result_chars"] > 0
    assert s["first_seen"] == {"t": 2.5, "tool_calls": 1, "tool": "mcp__code-search__search_code"}   # relative to init (no send marker)
    assert [t["context_in"] for t in s["per_turn"]] == [113, 115]
    assert s["final_text"] == "done" and not s["is_error"]


def test_summarize_survives_a_run_with_no_result_event():
    s = summarize(_events()[:-1], Q)
    assert s["is_error"] and s["stop"] == "no_result" and s["tokens"]["total"] == 0


def test_tools_allowed_for_flags_leaks():
    assert tools_allowed_for("grep", ["Grep", "Read"]) and not tools_allowed_for("grep", ["Grep", "Bash"])
    assert tools_allowed_for("mcp", [MCP_TOOLS[0]]) and not tools_allowed_for("mcp", ["Read"])
    assert json.dumps(MCP_TOOLS)


def test_agent_time_is_measured_from_the_moment_the_question_was_sent():
    ev = _events()
    ev.insert(1, (2.0, {"type": "harness", "subtype": "user_sent"}))
    s = summarize(ev, Q)
    assert s["startup_s"] == 2.0 and s["agent_s"] == 4.1 and s["wall_s"] == 6.1
    assert s["first_seen"]["t"] == 2.0


def test_tool_timeline_orders_calls_and_times_them_from_the_send():
    from codesearch.agent_eval import describe_input, tool_timeline
    ev = _events()
    ev.insert(1, (2.0, {"type": "harness", "subtype": "user_sent"}))
    [c] = tool_timeline(ev)
    assert c["n"] == 1 and c["tool"] == "search_code" and c["t_call"] == 1.0 and c["latency_s"] == 1.0
    assert c["input"] == '"send"' and c["result_tokens_est"] > 0
    assert describe_input("Grep", {"pattern": "Foo", "path": "C:/x"}) == '"Foo" in C:/x'
    assert describe_input("mcp__code-search__read_code", {"repo": "r", "path": "a.cs", "start_line": 5, "end_line": 9}) == "r/a.cs:5-9"
    assert describe_input("Read", {"file_path": "a.cs", "offset": 10}) == "a.cs offset=10"


def test_module_labels_match_on_the_file_alone():
    e = Expected(repo="r", path="pkg/settings.py", symbol="settings")      # label for top-level code: symbol = file stem
    assert citation_matches({"repo": "r", "path": "pkg/settings.py", "symbol": ""}, e, "r")
    assert citation_matches({"repo": "r", "path": "pkg/settings.py", "symbol": "LIMIT"}, e, "r")
    assert not citation_matches({"repo": "r", "path": "pkg/other.py", "symbol": "settings"}, e, "r")
    fn = Expected(repo="r", path="pkg/settings.py", symbol="load")          # a real symbol still has to match
    assert not citation_matches({"repo": "r", "path": "pkg/settings.py", "symbol": ""}, fn, "r")


def test_a_mid_run_tool_change_is_counted():
    ev = _events()
    ev[2][1]["message"]["diagnostics"] = {"cache_miss_reason": {"type": "tools_changed"}}
    assert summarize(ev, Q)["tools_changed"] == 1
    assert summarize(_events(), Q)["tools_changed"] == 0


def test_session_events_are_split_per_prompt():
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_trial", "scripts/agent/agent_trial.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mark = lambda i: {"type": "harness", "subtype": "user_sent", "index": i}
    ev = [(1.0, mark(0)), (1.5, {"type": "system", "subtype": "init"}), (3.0, {"type": "result"}),
          (4.0, mark(1)), (6.0, {"type": "result"})]
    a, b = mod.split_by_prompt(ev, 2)
    assert [t for t, _ in a] == [1.0, 1.5, 3.0] and [t for t, _ in b] == [4.0, 6.0]
    assert mod.split_by_prompt(ev[:3], 2)[1] == []              # a session that ended early leaves empty segments


def test_github_arm_prompt_names_repos_by_slug_and_allows_only_its_read_tools():
    from codesearch.agent_eval import GITHUB_TOOLS
    p = build_prompt("how?", "github", {}, {"mes-repo": "Org/InteGr8_MES"})
    assert "mes-repo = Org/InteGr8_MES" in p and "before the equals sign" in p
    assert tools_allowed_for("github", [GITHUB_TOOLS[0]])
    assert not tools_allowed_for("github", ["mcp__github__create_issue"])
    assert not tools_allowed_for("github", [MCP_TOOLS[0]])


def test_bare_symbol_label_accepts_a_qualified_citation_but_not_the_reverse():
    bare, dotted = Expected("a/b.cs", "GetStatusAsync", "r"), Expected("a/b.cs", "Client.GetStatusAsync", "r")
    qualified = {"repo": "r", "path": "a/b.cs", "symbol": "Client.GetStatusAsync"}
    plain = {"repo": "r", "path": "a/b.cs", "symbol": "GetStatusAsync"}
    other = {"repo": "r", "path": "a/b.cs", "symbol": "Client.GetOtherAsync"}
    assert citation_matches(qualified, bare, "r") and citation_matches(plain, bare, "r")
    assert not citation_matches(other, bare, "r")
    assert citation_matches(qualified, dotted, "r") and not citation_matches(plain, dotted, "r")
