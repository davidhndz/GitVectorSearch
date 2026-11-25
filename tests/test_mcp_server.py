import hashlib
import re
import subprocess

import numpy as np
import pytest

pytest.importorskip("mcp")

from codesearch import config, indexer, search as search_mod
from codesearch import mcp_server as srv
from codesearch.registry import RepoConfig, load_registry
from codesearch.search import Result

DIM = 8


def _fake_embed_one(t: str) -> list[float]:
    seed = int(hashlib.md5(t.encode()).hexdigest()[:8], 16)
    v = np.random.default_rng(seed).normal(size=DIM)
    return (v / np.linalg.norm(v)).tolist()


def git(d, *args):
    subprocess.run(["git", *args], cwd=d, check=True, capture_output=True)


def make_repo(root, name, files):
    d = root / name
    d.mkdir()
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@t")
    git(d, "config", "user.name", "t")
    for rel, content in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(content)
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    return d


def _big_class(name: str) -> str:
    fields = "\n".join(f"    private int f{i};" for i in range(60))
    return (f"public class {name}\n{{\n{fields}\n\n"
            f"    public void Create() {{ /* build order */ }}\n\n"
            f"    public void Cancel() {{ /* cancel order */ }}\n}}\n")


def _long_method() -> str:
    body = "\n".join(f"        total += {i};" for i in range(80))
    method = lambda name: f"    public int {name}()\n    {{\n{body}\n        return total;\n    }}\n"
    return "public class Longy\n{\n    private int total;\n" + method("Warm") + method("Run") + "}\n"


COMPAT_PY = '''try:
    from fast import encode
except ImportError:
    def encode(x):
        return str(x)

if True:
    def encode(x):
        return repr(x)
'''


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "LANCEDB_DIR", tmp_path / "data" / "lancedb")
    monkeypatch.setattr(indexer, "embed_documents", lambda texts: [_fake_embed_one(t) for t in texts])
    monkeypatch.setattr(indexer, "embedding_dim", lambda: DIM)
    monkeypatch.setattr(search_mod, "embed_query", _fake_embed_one)

    d = make_repo(tmp_path, "shop", {
        "src/OrderService.cs": _big_class("OrderService"),
        "src/RetryHandler.cs": "class RetryHandler { void ExecuteAsync() { /* retry failed sync */ } }\n",
        "src/Long.cs": _long_method(),
        "src/compat.py": COMPAT_PY,
        "tests/OrderTests.cs": "class OrderTests { void CreatesOrder() { /* retry order */ } }\n",
        "notes.md": "# notes\nretry policy\n",
    })
    secret = tmp_path / "outside.txt"
    secret.write_text("not in the repo")
    reg = {"shop": RepoConfig("shop", d, description="Order management service")}
    monkeypatch.setattr(srv, "_registry", lambda: reg)
    indexer.index_repo("shop", reg, progress=lambda s: None)
    return reg, d


def _res(i, symbol="Svc.Do", kind="method", code="a\nb\nc", snippet=None, start=10):
    return Result("r", f"src/f{i}.cs", symbol, kind, "csharp", start, start + code.count("\n"), 0.5,
                  code if snippet is None else snippet, code=code)


# ---- instructions and list_repos ----

def test_instructions_list_the_repos_and_say_when_to_call_list_repos(env):
    text = srv._instructions()
    assert "- shop: Order management service [csharp, python]" in text
    assert "call list_repos only if the repo you need is not listed here" in text
    assert "symbol=" in text and "alternatives" in text


def test_instructions_fall_back_to_a_static_text_that_asks_for_list_repos(env, monkeypatch):
    monkeypatch.setattr(srv, "_registry", lambda: (_ for _ in ()).throw(ValueError("no registry")))
    text = srv._instructions()
    assert "Call list_repos first" in text and srv.INSTRUCTIONS_BODY in text and "Indexed repos" not in text


def test_list_repos_shows_description_commit_and_languages(env):
    [r] = srv.list_repos()["repos"]
    assert r["name"] == "shop" and r["description"] == "Order management service" and r["indexed"]
    assert len(r["commit"]) == 10 and r["languages"]["csharp"] > 0 and r["chunks"] > 0


def test_registry_reads_optional_description(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    y = tmp_path / "repos.yaml"
    y.write_text(f"repos:\n  - name: a\n    path: '{d}'\n    description: Does things\n  - name: b\n    path: '{d}'\n")
    reg = load_registry(y)
    assert reg["a"].description == "Does things" and reg["b"].description == ""


# ---- search_code: compact text ----

def test_search_code_is_compact_text_with_the_top_hit_body(env):
    out = srv.search_code("RetryHandler", repo="shop")
    assert isinstance(out, str) and out.startswith(f"{out.splitlines()[0]}")
    assert re.search(r"^1\. shop/src/RetryHandler\.cs:1-1 RetryHandler$", out, re.M)
    assert "    1  class RetryHandler" in out                      # numbered full code of the top hit
    for dropped in ("indexed_commits", "rank", "language", '"kind"'):
        assert dropped not in out


def test_only_the_first_real_code_hit_gets_a_body_and_summaries_are_skipped():
    hits = [_res(1, "Big", "class_summary", code="class Big\n{ ... }"), _res(2, "Big.A", code="x1\nx2"),
            _res(3, "Big.B", code="y1\ny2")]
    out = srv._compact_reply(hits)
    assert re.search(r"^2\. r/src/f2\.cs:10-11 Big\.A\n\s+10  x1\n\s+11  x2$", out, re.M)
    assert "   y1 y2" in out                                       # later hits: collapsed one-line preview
    assert "   class Big { ... }" in out                           # the summary itself is only a preview


def test_top_body_is_capped_and_says_how_to_read_the_rest():
    code = "\n".join(f"line{i}" for i in range(100))
    out = srv._compact_reply([_res(1, "Svc.Big", code=code)])
    assert "line59" in out and "line60" not in out
    assert "(+40 more lines: read_code repo=r path=src/f1.cs symbol=Svc.Big)" in out
    text = srv._compact_reply([_res(1, "", "file", code=code)])
    assert "start_line=" in text.split("more lines:")[1]            # unnamed chunks are read by line range


def test_previews_are_collapsed_and_capped():
    long = "word " * 200
    out = srv._compact_reply([_res(1), _res(2, snippet="a\n\n   b\n" + long)])
    preview = out.split("2. ")[1].splitlines()[1]                  # the line under hit 2's header
    assert preview.startswith("   a b word") and len(preview) <= 3 + srv.SNIPPET_CHARS + 4 and preview.endswith("...")


def test_output_budget_drops_later_hits_but_always_keeps_the_first(monkeypatch):
    monkeypatch.setattr(srv, "MAX_OUTPUT_CHARS", 60)
    out = srv._compact_reply([_res(i) for i in range(1, 6)])
    assert out.count(". r/src/f") == 1 and "output limit reached" in out


def test_no_results_message(env):
    assert srv._compact_reply([]).startswith("No results.")


def test_default_limit_is_seven_and_limit_is_clamped(env, monkeypatch):
    seen = []
    monkeypatch.setattr(srv, "search", lambda q, repo, lang, limit, **kw: seen.append(limit) or [])
    srv.search_code("x")
    srv.search_code("x", limit=500)
    srv.search_code("x", limit=0)
    assert seen == [7, srv.MAX_RESULTS, 7]                          # no limit (or 0) means the default


def test_search_code_errors_are_text(env):
    assert "shop" in srv.search_code("retry", repo="nope")
    assert srv.search_code("retry", repo="nope").startswith("Error:")


def test_embedding_failure_is_an_error_not_a_crash(env, monkeypatch):
    class EmbeddingError(RuntimeError):
        pass

    def boom(_):
        raise EmbeddingError("connection refused")
    monkeypatch.setattr(search_mod, "embed_query", boom)
    out = srv.search_code("retry")
    assert out.startswith("Error:") and "Ollama" in out


def test_search_code_accepts_the_rewrite_arguments(env):
    out = srv.search_code("zzzz", alternatives=["retry failed sync"], identifiers=["RetryHandler"],
                          hypothetical_code="void ExecuteAsync() { retry(); }", repo="shop")
    assert out.startswith(tuple("123456789")) and "hits" in out


def test_include_tests_raises_test_chunks(env):
    def pos(**kw):
        out = srv.search_code("OrderTests CreatesOrder retry order", limit=20, **kw)
        return [ln for ln in out.splitlines() if re.match(r"\d+\. ", ln)].index(
            next(ln for ln in out.splitlines() if "tests/OrderTests.cs" in ln))
    assert pos(include_tests=True) <= pos(include_tests=False)


# ---- read_code ----

def test_read_code_returns_numbered_lines_exactly(env):
    out = srv.read_code("shop", "src/RetryHandler.cs")
    assert out["exact"] and out["source"] == "working tree" and out["total_lines"] == 1
    assert out["code"].startswith("    1  class RetryHandler")
    big = srv.read_code("shop", "src/OrderService.cs", start_line=60, end_line=64)
    assert big["start_line"] == 60 and big["end_line"] == 64 and big["code"].count("\n") == 4
    assert "start_line=11" in srv.read_code("shop", "src/OrderService.cs", end_line=10)["more"]


def test_default_window_is_80_lines(env):
    out = srv.read_code("shop", "src/Long.cs")
    assert out["end_line"] == 80 and "start_line=81" in out["more"]


def test_read_code_pages_long_files(env, monkeypatch):
    monkeypatch.setattr(srv, "DEFAULT_READ_LINES", 10)
    out = srv.read_code("shop", "src/OrderService.cs")
    assert out["end_line"] == 10 and "start_line=11" in out["more"]
    monkeypatch.setattr(srv, "MAX_READ_LINES", 5)
    assert srv.read_code("shop", "src/OrderService.cs", start_line=1, end_line=999)["end_line"] == 5


def test_read_code_by_symbol_returns_exactly_that_chunk(env):
    out = srv.read_code("shop", "src/OrderService.cs", symbol="OrderService.Create")
    assert out["code"].count("\n") == 0 and "public void Create()" in out["code"] and "more" not in out
    long = srv.read_code("shop", "src/Long.cs", symbol="Longy.Run")
    assert long["end_line"] - long["start_line"] + 1 == 84 > srv.DEFAULT_READ_LINES
    assert "return total;" in long["code"]                          # the whole method, not an 80-line window


def test_read_code_symbol_errors_and_duplicates(env):
    assert "No symbol" in srv.read_code("shop", "src/OrderService.cs", symbol="Nope")["error"]
    assert "No symbol" in srv.read_code("shop", "src/OrderService.cs", symbol="OrderService")["error"]   # summaries are skipped
    two = srv.read_code("shop", "src/compat.py", symbol="encode")
    assert "1 other chunk(s) share this symbol" in two["note"] and "def encode" in two["code"]


@pytest.mark.parametrize("bad", ["../outside.txt", "..\\outside.txt", "/etc/passwd", "C:/x.txt", "src/../../outside.txt", "", "a\0b"])
def test_read_code_rejects_paths_that_leave_the_repo(env, bad):
    assert "error" in srv.read_code("shop", bad)
    assert "error" in srv.read_code("shop", bad, symbol="X")


def test_read_code_only_serves_indexed_files(env):
    d = env[1]
    (d / "untracked.txt").write_text("secret")
    out = srv.read_code("shop", "untracked.txt")
    assert "not in the index" in out["error"]
    assert "error" in srv.read_code("nope", "notes.md")
    assert "past the end" in srv.read_code("shop", "notes.md", start_line=99)["error"]


def test_read_code_serves_the_indexed_commit_when_the_working_tree_moved_on(env):
    d = env[1]
    f = d / "src" / "RetryHandler.cs"
    f.write_text("// edited after indexing\n" + f.read_text())
    out = srv.read_code("shop", "src/RetryHandler.cs")
    assert out["exact"] and out["source"].startswith("commit") and "edited" not in out["code"]


def test_read_code_warns_when_neither_version_matches_the_index(env):
    d, f = env[1], env[1] / "notes.md"
    f.write_text("# notes\nuncommitted edit before indexing\n")          # dirty at index time
    indexer.index_repo("shop", env[0], progress=lambda s: None)
    assert srv.read_code("shop", "notes.md")["exact"]
    f.write_text("# notes\nchanged again\n")
    out = srv.read_code("shop", "notes.md")
    assert not out["exact"] and "changed after it was indexed" in out["warning"]


# ---- get_outline ----

def test_get_outline_lists_chunks_and_class_summaries(env):
    out = srv.get_outline("shop", "src/OrderService.cs")
    assert any(e.endswith("method  OrderService.Create") for e in out["chunks"])
    assert not any("class_summary" in e for e in out["chunks"])
    assert "{ ... }" in out["class_summaries"]["OrderService"]


def test_get_outline_can_focus_on_one_symbol(env):
    out = srv.get_outline("shop", "src/OrderService.cs", symbol="OrderService")
    assert all("OrderService" in e for e in out["chunks"])
    assert "error" in srv.get_outline("shop", "src/OrderService.cs", symbol="Nope")
    assert "error" in srv.get_outline("shop", "../x")
    assert "error" in srv.get_outline("shop", "missing.cs")


# ---- protocol hygiene ----

def test_tools_write_nothing_to_stdout(env, capsys):
    srv.list_repos()
    srv.search_code("retry", repo="shop")
    srv.read_code("shop", "notes.md")
    srv.read_code("shop", "src/OrderService.cs", symbol="OrderService.Create")
    srv.get_outline("shop", "src/OrderService.cs")
    assert capsys.readouterr().out == ""


def test_tool_names():
    assert {"list_repos", "search_code", "read_code", "get_outline"} <= set(dir(srv))


# ---- HTTP mode (for remote clients such as ChatGPT) ----

import asyncio  # noqa: E402
import json  # noqa: E402


def test_every_tool_is_marked_read_only():
    tools = asyncio.run(srv.mcp.list_tools())
    assert {t.name for t in tools} == {"list_repos", "search_code", "read_code", "get_outline"}
    for t in tools:
        a = t.annotations
        assert a is not None and a.read_only_hint is True and a.destructive_hint is False and a.open_world_hint is False, t.name


def test_stdio_stays_the_default():
    a = srv.parse_args([])
    assert not a.http and not a.check and a.host == "127.0.0.1" and a.port == 8000 and a.path == "/mcp"


def test_http_mode_refuses_to_start_without_no_auth(monkeypatch):
    started = []
    monkeypatch.setattr(srv, "serve_http", lambda args: started.append(args))
    with pytest.raises(SystemExit) as e:
        srv.main(["--http"])
    assert "no authentication" in str(e.value).lower() and not started
    srv.main(["--http", "--no-auth", "--port", "9001"])
    assert started and started[0].port == 9001


def test_transport_security_allows_localhost_and_named_tunnel_hosts_only():
    from mcp.server.transport_security import TransportSecurityMiddleware
    mw = TransportSecurityMiddleware(srv.transport_security(["abc.tunnel.example"], ["https://chatgpt.com"]))
    for ok in ("localhost:8000", "127.0.0.1:8000", "abc.tunnel.example", "abc.tunnel.example:443"):
        assert mw._validate_host(ok), ok
    for bad in ("evil.example", "evil.example:8000", "tunnel.example", "abc.tunnel.example.evil.example"):
        assert not mw._validate_host(bad), bad
    assert mw._validate_origin("https://chatgpt.com") and mw._validate_origin("http://localhost:3000")
    assert not mw._validate_origin("https://evil.example")


def _rpc(client, body, session=None):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if session:
        headers["mcp-session-id"] = session
    r = client.post("/mcp", content=json.dumps(body), headers=headers)
    payload = None
    for line in r.text.splitlines():
        if line.startswith("data:"):
            payload = json.loads(line[5:])
    if payload is None and r.text.strip().startswith("{"):
        payload = r.json()
    return r, payload


def test_http_endpoint_lists_tools_with_read_only_markers_and_rejects_unknown_hosts(env):
    from starlette.testclient import TestClient
    app = srv.mcp.streamable_http_app(transport_security=srv.transport_security(["abc.tunnel.example"]), stateless_http=True)
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
    with TestClient(app, base_url="http://abc.tunnel.example") as c:
        r, payload = _rpc(c, init)
        assert r.status_code == 200 and payload["result"]["serverInfo"]["name"] == "code-search"
        assert "indexed source repositories" in payload["result"]["instructions"]   # built at import from the real registry
        r, payload = _rpc(c, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = payload["result"]["tools"]
        assert {t["name"] for t in tools} == {"list_repos", "search_code", "read_code", "get_outline"}
        assert all(t["annotations"]["readOnlyHint"] is True for t in tools)
        r, payload = _rpc(c, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                              "params": {"name": "search_code", "arguments": {"query": "retry failed sync", "repo": "shop"}}})
        assert "RetryHandler" in json.dumps(payload)
        # same app, but the request claims to be for a host that was never allowed (the SDK allows one run per server)
        r = c.post("/mcp", content=json.dumps(init), headers={
            "Accept": "application/json, text/event-stream", "Content-Type": "application/json", "Host": "evil.example"})
        assert r.status_code in (400, 403, 421)
