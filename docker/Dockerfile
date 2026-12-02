# The code-search MCP server. It speaks MCP over stdio, so Claude Desktop starts it with `docker compose run`.
# The index (/data) and the repo checkouts (/repos) are NOT in the image: they are mounted from ./data and ./repos,
# so rebuilding the image never touches the database.
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[mcp]" "mcp==2.3.0" "lancedb==0.40.0" "ollama==0.6.3"
COPY registry.yaml ./

ENV PYTHONUNBUFFERED=1 \
    CODESEARCH_DATA_DIR=/data \
    CODESEARCH_REGISTRY=/app/registry.yaml \
    OLLAMA_HOST=http://ollama:11434

# stdout is the MCP channel: nothing else may print there.
ENTRYPOINT ["python", "-u", "-m", "codesearch.mcp_server"]
