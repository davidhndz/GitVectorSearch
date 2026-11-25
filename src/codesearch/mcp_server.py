"""MCP server for chat clients (Claude Desktop and others): code-search over stdio.

Four tools: list_repos, search_code, read_code, get_outline. The chat model is the query
rewriter: search_code takes the rewordings, guessed identifiers and hypothetical snippet that
search.search() already supports, so the server itself needs no LLM.

Token economy (measured on agent traces, see docs/mcp.md): the repos are listed in the server
instructions so the model does not spend a turn on list_repos; search_code answers in compact text with
the full code of the top hit; read_code can return exactly one chunk by symbol.

stdout is the protocol channel: nothing here (or in the search path) may print to it. Logging
goes to stderr.

    python -m codesearch.mcp_server            # serve over stdio
    python -m codesearch.mcp_server --check    # print what is indexed and whether Ollama answers
"""
import argparse
import hashlib
import logging
import re
import subprocess
import sys
import time
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

from codesearch import config, store
from codesearch.languages import LANGUAGES
from codesearch.registry import UnknownRepoError, get_repo, load_registry
from codesearch.search import Ranking, search

log = logging.getLogger("codesearch.mcp")

MAX_RESULTS = 25
DEFAULT_LIMIT = 7
MAX_OUTPUT_CHARS = 10_000       # search_code reply budget; hits beyond it are dropped, not cut
SNIPPET_CHARS = 300             # preview per hit after the first
TOP_BODY_LINES = 60             # full code shown for the top hit, capped
DEFAULT_READ_LINES = 80
MAX_READ_LINES = 400
MAX_OUTLINE_ROWS = 300
MAX_SUMMARY_CHARS = 6_000


INSTRUCTIONS_BODY = """\
How to answer a code question:
1. Call search_code. Pass `repo` when you know it. Write the optional arguments yourself: they are what
   makes search accurate. Code and people use different words, so give 2-4 `alternatives` in the
   vocabulary code uses and up to 6 guessed `identifiers` (both are arrays of strings, one item per
   rewording or name), and one short `hypothetical_code` snippet (a single string).
2. The first hit comes with its full code. For any other hit you need, call read_code (prefer
   `symbol=<the hit's symbol>`) before explaining it.
3. Answer from the code you read and cite `repo/path:start-end`. If the results do not answer the
   question, say so and search again with different words instead of guessing.

C#, Python, JavaScript and TypeScript are chunked by function and class; other file types are split into fixed windows.
Results can be slightly out of date: the index records the commit it was built from.
"""


def _registry():
    return load_registry(config.REGISTRY_PATH)


def _instructions() -> str:
    """Server instructions. The repos are listed here so the model needs no list_repos turn."""
    intro = "Search the company's indexed source repositories and read the code you find.\n\n"
    fallback = intro + "Call list_repos first to see which repos are indexed.\n\n" + INSTRUCTIONS_BODY
    try:
        registry = _registry()
        metas = {m["repo"] for m in store.list_repos_meta()}
        table = store.open_table() if metas else None
    except Exception:
        return fallback
    lines = []
    for name in sorted(registry):
        if name not in metas:
            continue
        langs = [k for k in store.language_counts(table, name) if k in LANGUAGES][:2]
        desc = registry[name].description
        lines.append(f"- {name}" + (f": {desc}" if desc else "") + (f" [{', '.join(langs)}]" if langs else ""))
    if not lines:
        return fallback
    return (intro +
            "Indexed repos (use these names as the `repo` argument; call list_repos only if the repo you need "
            "is not listed here):\n" + "\n".join(lines) + "\n\n" + INSTRUCTIONS_BODY)


mcp = MCPServer("code-search", instructions=_instructions())

# Every tool only reads the index and the checked-out files. Clients such as ChatGPT treat a tool without this
# marker as a write action and ask for confirmation on every call.
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


# ---------- helpers ----------

def _explain(e: Exception) -> str:
    name = type(e).__name__
    if name == "EmbeddingError" or "Connection" in name:
        return (f"Could not get an embedding for the query ({e}). Is Ollama running with the "
                f"'{config.EMBEDDING_MODEL}' model pulled?")
    return f"{name}: {e}"


def _clean_path(path: str) -> str | None:
    """Repo-relative forward-slash path, or None if it could point outside the repo."""
    p = path.replace("\\", "/").strip()
    if not p or p.startswith("/") or "\0" in p or re.match(r"^[A-Za-z]:", p):
        return None
    parts = p.split("/")
    if any(part in ("..", "") for part in parts):
        return None
    return "/".join(parts)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_indexed_version(repo_path, rel: str, want_hash: str, commit: str | None):
    """The bytes of the file as they were when indexed: the working tree if unchanged, else the
    indexed commit. Returns (bytes, source, exact). When neither matches, the working tree
    (or the commit) is returned with exact=False."""
    data = None
    try:
        data = (repo_path / rel).read_bytes()
    except OSError:
        pass
    if data is not None and _sha256(data) == want_hash:
        return data, "working tree", True

    committed = None
    if commit and re.fullmatch(r"[0-9a-f]{7,40}", commit):
        try:
            committed = subprocess.run(
                ["git", "show", f"{commit}:{rel}"], cwd=repo_path,
                capture_output=True, check=True, timeout=20,
            ).stdout
        except Exception:
            committed = None
    if committed is not None:
        # git stores LF when core.autocrlf is on, while the indexer hashed the CRLF working copy
        as_crlf = committed.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        if want_hash in (_sha256(committed), _sha256(as_crlf)):
            return committed, f"commit {commit[:10]}", True
    if data is not None:
        return data, "working tree", False
    if committed is not None:
        return committed, f"commit {commit[:10]}", False
    return None, "", False


# ---------- tools ----------

@mcp.tool(annotations=_READ_ONLY)
def list_repos() -> dict[str, Any]:
    """List the repositories that can be searched: name, what it is, when it was indexed (and from
    which commit) and which languages it holds. The repos are already listed in the server instructions,
    so call this only if the repo you need is not listed there, or to see when/what was indexed. Use the
    `name` as the `repo` argument of the other tools."""
    try:
        registry = _registry()
    except Exception as e:
        return {"error": f"Could not read the repo registry: {e}"}
    metas = {m["repo"]: m for m in store.list_repos_meta()}
    try:
        table = store.open_table() if metas else None
    except Exception as e:
        return {"error": _explain(e)}

    repos = []
    for name in sorted(registry):
        m = metas.get(name)
        entry: dict[str, Any] = {"name": name, "description": registry[name].description, "indexed": bool(m)}
        if m:
            entry.update(
                indexed_at=m["indexed_at"], commit=m["commit_sha"][:10],
                files=m["file_count"], chunks=m["chunk_count"],
                languages=store.language_counts(table, name),
            )
        repos.append(entry)
    return {"repos": repos}


def _numbered(code: str, first_line: int, cap: int) -> tuple[str, int]:
    """The code with line numbers (like read_code), at most `cap` lines; also the number of lines left out."""
    lines = code.split("\n")
    shown = lines[:cap]
    text = "\n".join(f"{first_line + i:>5}  {ln.rstrip()}" for i, ln in enumerate(shown))
    return text, max(0, len(lines) - len(shown))


def _compact_reply(results) -> str:
    """Hits as text: `N. repo/path:start-end symbol`. The top hit is followed by its full code (capped),
    the others by a short collapsed preview. Hits beyond the output budget are dropped."""
    if not results:
        return ("No results. Try other words, add guessed identifiers, or drop the repo/language filter. "
                "list_repos shows what is indexed.")
    out = [f"{len(results)} hits"]
    used = 0
    # the full code goes to the first real code hit; a class summary (signatures only) is not worth it
    body_hit = next((i for i, r in enumerate(results, 1) if not r.kind.endswith(config.SUMMARY_KIND_SUFFIX)), None)
    for i, r in enumerate(results, 1):
        head = f"{i}. {r.repo}/{r.path}:{r.start_line}-{r.end_line} {r.symbol or '(file text)'}"
        if i == body_hit:
            body, left = _numbered(r.code or r.snippet, r.start_line, TOP_BODY_LINES)
            if left:
                how = f"symbol={r.symbol}" if r.symbol else f"start_line={r.start_line + TOP_BODY_LINES}"
                body += f"\n      (+{left} more lines: read_code repo={r.repo} path={r.path} {how})"
        else:
            preview = " ".join(r.snippet.split())
            body = "   " + preview[:SNIPPET_CHARS] + (" ..." if len(preview) > SNIPPET_CHARS else "")
        piece = f"{head}\n{body}"
        if i > 1 and used + len(piece) > MAX_OUTPUT_CHARS:
            out.append("(output limit reached; lower-ranked hits dropped. Narrow with repo/language.)")
            break
        used += len(piece)
        out.append(piece)
    return "\n".join(out)


@mcp.tool(structured_output=False, annotations=_READ_ONLY)
def search_code(
    query: Annotated[str, Field(description="The user's question in plain words.")],
    alternatives: Annotated[list[str] | None, Field(description=(
        "A JSON array of 2-4 strings, each a rewording in the vocabulary the CODE would use (verbs like "
        'Get/Sync/Validate/Map, domain nouns), not the user\'s wording. One rewording per array item, '
        'e.g. ["validate order totals before saving", "check line item prices"].'))] = None,
    identifiers: Annotated[list[str] | None, Field(description=(
        "A JSON array of up to 6 strings, each one plausible class, method, table or stored-procedure name "
        '(guesses are fine). One name per array item, e.g. ["GetAccessTokenAsync", "dbo.Update_Status"].'))] = None,
    hypothetical_code: Annotated[str, Field(description=(
        "One string: a 3-6 line invented snippet showing what the answer might look like."))] = "",
    repo: Annotated[str | None, Field(description=(
        "Restrict to one repo (names are in the instructions). Pass it whenever you know it; "
        "searching all repos is less accurate."))] = None,
    language: Annotated[str | None, Field(description="e.g. csharp, python.")] = None,
    limit: Annotated[int | None, Field(description="Number of hits, default 7.")] = None,
    include_tests: Annotated[bool, Field(description=(
        "Test code is ranked lower by default; set true only when the user asks about tests."))] = False,
) -> str:
    """Find code that answers a question. Hybrid search: meaning (embeddings) plus keywords, over every
    function, method and class in the indexed repos. Returns hits as `N. repo/path:lines symbol`; the first
    hit includes its full code, the others a short preview (use read_code with symbol= for more).

    Write the optional arguments yourself, they matter: `alternatives` and `identifiers` are arrays of
    strings (one item per rewording or name), `hypothetical_code` is a single string.
    """
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_RESULTS))
    ranking = Ranking(test_weight=1.0) if include_tests else Ranking()
    try:
        results = search(
            query, repo, language, limit,
            alternatives=alternatives or [], identifiers=identifiers or [],
            hypothetical_code=hypothetical_code or "", ranking=ranking, registry=_registry(),
        )
    except UnknownRepoError as e:
        return f"Error: {e}"
    except Exception as e:
        log.exception("search failed")
        return f"Error: {_explain(e)}"
    return _compact_reply(results)


@mcp.tool(annotations=_READ_ONLY)
def read_code(
    repo: str, path: str, start_line: int = 1, end_line: int | None = None, symbol: str | None = None,
) -> dict[str, Any]:
    """Read an indexed file, with numbered lines. Prefer `symbol` (the symbol shown in a search hit, e.g.
    OrderService.Create): it returns exactly that function/class. Otherwise give start_line/end_line from
    a hit (default window 80 lines). Returns the file as it was when it was indexed; `exact` is false (with
    a warning) if the file has changed since, in which case line numbers may be off."""
    rel = _clean_path(path)
    if rel is None:
        return {"error": "path must be repo-relative, with no '..' or drive letter"}
    try:
        repo_cfg = get_repo(repo, _registry())
        table = store.open_table()
    except UnknownRepoError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": _explain(e)}

    want_hash = store.file_hash_of(table, repo, rel)
    if want_hash is None:
        return {"error": f"'{rel}' is not in the index for repo '{repo}'. Use a path returned by search_code or get_outline."}

    same_symbol = ""
    if symbol:
        suffix = config.SUMMARY_KIND_SUFFIX
        chunks = [r for r in store.file_outline(table, repo, rel)
                  if r["symbol"] == symbol and not r["kind"].endswith(suffix)]
        if not chunks:
            return {"error": f"No symbol '{symbol}' in '{rel}'. Use get_outline to list its symbols."}
        start_line, end_line = chunks[0]["start_line"], chunks[0]["end_line"]
        if len(chunks) > 1:
            others = ", ".join(f"{c['start_line']}-{c['end_line']}" for c in chunks[1:5])
            same_symbol = f"{len(chunks) - 1} other chunk(s) share this symbol: lines {others}."

    meta = store.read_repo_meta(repo) or {}
    data, source, exact = _read_indexed_version(repo_cfg.path, rel, want_hash, meta.get("commit_sha"))
    if data is None:
        return {"error": f"Could not read '{rel}' from the working tree or the indexed commit."}

    lines = [ln.rstrip("\r") for ln in data.decode("utf-8-sig", errors="replace").split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    total = len(lines)
    start = max(1, int(start_line))
    if start > total:
        return {"error": f"'{rel}' has {total} lines; start_line {start} is past the end."}
    end = int(end_line) if end_line else start + DEFAULT_READ_LINES - 1
    end = min(end, total, start + MAX_READ_LINES - 1)
    out: dict[str, Any] = {
        "repo": repo, "path": rel, "start_line": start, "end_line": end, "total_lines": total,
        "source": source, "exact": exact,
        "code": "\n".join(f"{n:>5}  {lines[n - 1]}" for n in range(start, end + 1)),
    }
    if same_symbol:
        out["note"] = same_symbol
    if end < total and not symbol:
        out["more"] = f"{total - end} more lines; call again with start_line={end + 1}."
    if not exact:
        out["warning"] = "This file changed after it was indexed; line numbers from search results may be off."
    return out


@mcp.tool(annotations=_READ_ONLY)
def get_outline(repo: str, path: str, symbol: str | None = None) -> dict[str, Any]:
    """Outline of one indexed file: every function, method and class with its line range, plus the
    signature summary of large classes (their fields and method signatures without bodies). Use it to see
    what a file contains, or pass `symbol` (a class name, e.g. OrderService) to get just that class."""
    rel = _clean_path(path)
    if rel is None:
        return {"error": "path must be repo-relative, with no '..' or drive letter"}
    try:
        get_repo(repo, _registry())
        table = store.open_table()
    except UnknownRepoError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": _explain(e)}

    rows = store.file_outline(table, repo, rel)
    if not rows:
        return {"error": f"'{rel}' is not in the index for repo '{repo}'."}
    summaries = store.get_summaries(table, repo, rel)
    suffix = config.SUMMARY_KIND_SUFFIX
    if symbol:
        rows = [r for r in rows if r["symbol"] == symbol or r["symbol"].startswith(symbol + ".")]
        summaries = {k: v for k, v in summaries.items() if k == symbol}
        if not rows:
            return {"error": f"No symbol '{symbol}' in '{rel}'."}

    entries = [f"{r['start_line']}-{r['end_line']}  {r['kind']}  {r['symbol'] or '(text)'}"
               for r in rows if not r["kind"].endswith(suffix)]
    out: dict[str, Any] = {"repo": repo, "path": rel, "chunks": entries[:MAX_OUTLINE_ROWS]}
    if len(entries) > MAX_OUTLINE_ROWS:
        out["note"] = f"{len(entries) - MAX_OUTLINE_ROWS} more chunks not shown."
    if summaries:
        out["class_summaries"] = {k: v[:MAX_SUMMARY_CHARS] for k, v in summaries.items()}
    return out


# ---------- entry point ----------

def check() -> int:
    """Print what is indexed and whether the embedder answers (for `--check`)."""
    ok = True
    print(f"registry: {config.REGISTRY_PATH}\nindex:    {config.DATA_DIR}\nembedder: {config.EMBEDDING_MODEL}")
    repos = list_repos()
    if "error" in repos:
        print("ERROR:", repos["error"])
        return 1
    for r in repos["repos"]:
        state = f"{r['chunks']} chunks, commit {r['commit']}, {r['indexed_at']}" if r["indexed"] else "NOT INDEXED"
        print(f"  {r['name']:<24}{state}")
        ok &= r["indexed"]
    try:
        from codesearch.embed import embed_query
        t = time.time()
        embed_query("connectivity check")
        print(f"embedding query: ok ({time.time() - t:.1f}s)")
    except Exception as e:
        print("ERROR:", _explain(e))
        ok = False
    return 0 if ok else 1


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def transport_security(allowed_hosts=(), allowed_origins=()) -> TransportSecuritySettings:
    """DNS-rebinding protection for HTTP mode: localhost is always allowed, anything else (a tunnel's hostname)
    only when named with --allowed-host. A bare hostname is allowed with and without a port."""
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    for h in allowed_hosts:
        hosts += [h, f"{h}:*"]
    for o in allowed_origins:
        origins.append(o.rstrip("/"))
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="codesearch-mcp",
        description="code-search MCP server. Default: stdio, for a local client such as Claude Desktop.")
    ap.add_argument("--check", action="store_true", help="print what is indexed and whether the embedder answers, then exit")
    ap.add_argument("--http", action="store_true", help="serve over streamable HTTP instead of stdio (for remote clients such as ChatGPT)")
    ap.add_argument("--host", default="127.0.0.1", help="HTTP bind address (default 127.0.0.1: only this computer; a tunnel connects to it locally)")
    ap.add_argument("--port", type=int, default=8000, help="HTTP port (default 8000)")
    ap.add_argument("--path", default="/mcp", help="HTTP path of the MCP endpoint (default /mcp)")
    ap.add_argument("--allowed-host", action="append", default=[], metavar="HOSTNAME",
                    help="extra Host header to accept, e.g. the tunnel's hostname (repeatable)")
    ap.add_argument("--allowed-origin", action="append", default=[], metavar="ORIGIN",
                    help="extra Origin header to accept, e.g. https://chatgpt.com (repeatable)")
    ap.add_argument("--stateless", action="store_true", help="HTTP: keep no per-client session (survives restarts and tunnel reconnects)")
    ap.add_argument("--no-auth", action="store_true",
                    help="required with --http: there is no authentication yet, so anyone who can reach the URL can read the indexed code. "
                         "Use only with an index of public code.")
    return ap.parse_args(argv)


def serve_http(args: argparse.Namespace) -> None:
    repos = [r["name"] for r in list_repos().get("repos", [])]
    print(f"code-search MCP over HTTP at http://{args.host}:{args.port}{args.path}\n"
          f"  repos served (no authentication): {', '.join(repos) or '(none)'}\n"
          f"  index: {config.DATA_DIR}", file=sys.stderr)
    if args.host not in LOOPBACK_HOSTS:
        print(f"WARNING: bound to {args.host}: reachable from other machines without any login.", file=sys.stderr)
    mcp.run("streamable-http", host=args.host, port=args.port, streamable_http_path=args.path,
            stateless_http=args.stateless,
            transport_security=transport_security(args.allowed_host, args.allowed_origin))


def main(argv=None) -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)       # one INFO line per embedding request is noise
    args = parse_args(argv)
    if args.check:
        raise SystemExit(check())
    if args.http:
        if not args.no_auth:
            raise SystemExit("HTTP mode has no authentication yet: anyone who can reach the URL can read the indexed code.\n"
                             "Re-run with --no-auth only when the index holds public code (e.g. CODESEARCH_DATA_DIR=data-js).")
        serve_http(args)
        return
    mcp.run()          # stdio


if __name__ == "__main__":
    main()
