"""End-to-end check of the MCP server over real stdio, the way Claude Desktop runs it.

    python scripts/mcp_smoke.py ["question"] [--repo NAME]

Spawns `python -m codesearch.mcp_server` as a child process (same environment, so
CODESEARCH_DATA_DIR / CODESEARCH_REGISTRY apply), lists the tools, then runs list_repos,
search_code, read_code on the top hit and get_outline on its file. If anything wrote to stdout
besides the protocol, the handshake fails here.
"""
import asyncio
import json
import os
import re
import sys

from mcp import Client
from mcp.client.stdio import StdioServerParameters

HIT = re.compile(r"^(\d+)\. ([^/]+)/(.+):(\d+)-(\d+) (\S.*)$")
QUESTION = "how does the app get an access token for ProManage?"


def payload(result) -> dict:
    if getattr(result, "structured_content", None):
        return result.structured_content
    return json.loads(result.content[0].text)


async def main(question: str, repo: str | None) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "codesearch.mcp_server"], env=dict(os.environ))
    async with Client(params) as client:
        tools = await client.list_tools()
        print("tools:", [t.name for t in tools.tools])

        repos = payload(await client.call_tool("list_repos", {}))
        for r in repos["repos"]:
            print(f"  repo {r['name']}: indexed={r['indexed']} chunks={r.get('chunks')} languages={r.get('languages')}")

        print("instructions list the repos:", "Indexed repos" in (client.instructions or ""))
        args = {"query": question}
        if repo:
            args["repo"] = repo
        text = (await client.call_tool("search_code", args)).content[0].text
        hits = [m for m in (HIT.match(line) for line in text.splitlines()) if m]
        print(f"search_code reply: {len(text)} chars (~{len(text) // 4} tokens), {len(hits)} hits; first lines:")
        print("\n".join(text.splitlines()[:4]))
        if not hits:
            print(text)
            return
        _, top_repo, top_path, start, end, top_symbol = hits[0].groups()
        code = payload(await client.call_tool(
            "read_code", {"repo": top_repo, "path": top_path, "symbol": top_symbol}))
        print(f"read_code symbol={top_symbol}: exact={code.get('exact')} lines {code.get('start_line')}-{code.get('end_line')}")
        top = {"repo": top_repo, "path": top_path}
        outline = payload(await client.call_tool("get_outline", {"repo": top["repo"], "path": top["path"]}))
        print("outline:", outline.get("chunks", outline)[:6])
        bad = payload(await client.call_tool("read_code", {"repo": top["repo"], "path": "../../etc/passwd"}))
        print("traversal attempt ->", bad)


if __name__ == "__main__":
    argv = [a for a in sys.argv[1:]]
    repo = argv[argv.index("--repo") + 1] if "--repo" in argv else None
    pos = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--repo")]
    asyncio.run(main(pos[0] if pos else QUESTION, repo))
