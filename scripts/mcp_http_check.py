"""Drive a running code-search HTTP server with a real MCP client (initialize, list tools, search, read), as a remote client such as ChatGPT would.

    python scripts/mcp_http_check.py [http://127.0.0.1:8765/mcp]
"""
import asyncio
import json
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765/mcp"


async def main():
    for _ in range(30):                     # wait for the server to come up
        try:
            httpx.get(URL.rsplit("/", 1)[0] + "/", timeout=2)
            break
        except httpx.ConnectError:
            time.sleep(1)
        except Exception:
            break
    async with streamable_http_client(URL) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as s:
            init = await s.initialize()
            print("server:", init.server_info.name, "| instructions chars:", len(init.instructions or ""))
            tools = (await s.list_tools()).tools
            for t in tools:
                print(f"  tool {t.name:12} readOnly={t.annotations.read_only_hint if t.annotations else None}")
            t0 = time.time()
            r = await s.call_tool("search_code", {"query": "how does a request get cancelled", "repo": "axios"})
            text = "".join(c.text for c in r.content if hasattr(c, "text"))
            print(f"search_code ({time.time() - t0:.1f}s, isError={r.is_error}):")
            print("  " + "\n  ".join(text.splitlines()[:6]))
            r = await s.call_tool("read_code", {"repo": "express", "path": "lib/response.js", "start_line": 1, "end_line": 5})
            print("read_code isError:", r.is_error, "|", "".join(c.text for c in r.content if hasattr(c, "text"))[:160].replace("\n", " "))
            r = await s.call_tool("list_repos", {})
            print("list_repos isError:", r.is_error)


asyncio.run(main())
