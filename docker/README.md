# Code Search (beta)

Ask Claude questions about our source code and get answers with file and line citations. Claude Desktop
searches an index of five repos by meaning and by keyword, then reads the matching code.

| Repo | What it is |
|---|---|
| `mes-repo` | C# service connecting the MES to the ERP (CSI/Syteline) |
| `qms-repo` | C# Azure Functions syncing Syteline data to the QMS (ComplianceQuest) |
| `thrs-customer-portal` | React customer portal front end for Thrislington |
| `zendesk-co-shipments` | C# Azure Function for shipment status lookups from Zendesk |
| `softco-integration` | C# CSI custom assembly testing framework for the SoftCo integration |

> **This folder contains company source code.** Do not copy it anywhere or share it beyond the people who
> have been approved to use it. Everything runs on your own computer; nothing is sent anywhere.

## What you need

- **Docker Desktop**, running, and about **11 GB of free disk space** (the Ollama image is 8.6 GB once unpacked, the search server image 0.9 GB, the embedding model 0.6 GB; the first build also leaves about 1 GB of reclaimable build cache). The download is smaller than that because images are compressed.
- **Claude Desktop**.

## Setup (once, about 10 minutes)

Open PowerShell in this folder (the one containing `docker-compose.yml`).

**1. Build the server image**

```powershell
docker compose build
```

**2. Start the embedding service and wait for its model to download** (about 640 MB the first time)

```powershell
docker compose up -d ollama
docker compose ps
```

Repeat `docker compose ps` until `ollama` shows `healthy`. It keeps running in the background.

**3. Check that everything works**

```powershell
docker compose run --rm -T mcp --check
```

You should see the five repos listed with their chunk counts and a line saying the embedder answered.

**4. Connect Claude Desktop**

Open Claude Desktop, then Settings, then Developer, then Edit Config. This opens `claude_desktop_config.json`.
Add the `code-search` entry below (keep any servers already there), **replacing the path with the full path of
`docker-compose.yml` in this folder**. Use double backslashes in the JSON.

```json
{
  "mcpServers": {
    "code-search": {
      "command": "docker",
      "args": [
        "compose", "-f", "C:\path\to\this\folder\docker-compose.yml",
        "run", "--rm", "-T", "mcp"
      ]
    }
  }
}
```

Quit Claude Desktop completely (right-click its tray icon, Quit) and start it again. In a new chat, the tools
icon should list `code-search` with four tools.

## Try it

- "Using code-search, how does the MES service call ProManage, and where is the retry logic?"
- "In qms-repo, how are bulk upserts to ComplianceQuest batched, and what happens when a batch fails?"
- "Which stored procedures does mes-repo call, and from where?"
- "How does the THRS portal's order tracking search work?"
- "What does the Zendesk shipment function return when an order has no shipments?"

Claude calls four tools by itself: `search_code` (find code by meaning and keyword), `read_code` (read a file
or symbol), `get_outline` (list a file's classes and methods) and `list_repos`. Open a tool call in the chat to
see what it searched for. Each answer should cite `repo/path:start-end`; check the citations, and be sceptical of
any answer that has none.

**Tip:** name the repo in your question when you know it (for example "in qms-repo ..."). Searching all five
at once works, but a named repo is more accurate.

## Day to day

Docker Desktop must be running. The embedding service restarts with it; if it was stopped, run
`docker compose up -d ollama` again. Claude Desktop starts the search server itself when a chat needs it.

To stop the background service: `docker compose down` (add `-v` to also delete the downloaded model).

## When you are done: remove everything

```powershell
.\cleanup.cmd
```

Quit Claude Desktop first. The script asks before each step and removes: the Docker containers, the downloaded
model and both images (about 10 GB), optionally Docker's build cache, the `code-search` entry in Claude
Desktop's config (a `.bak` copy is kept), and optionally this whole folder, including the copied source code.
`.\cleanup.cmd -DryRun` shows what it would do without doing it; `-Yes` skips the questions.
Docker Desktop itself is not uninstalled.

## Limits to know about

- **It is a snapshot.** The index and the code were taken on the day this package was built; `list_repos` shows
  each repo's commit. Newer commits are not in it. `read_code` says so if a file differs from what was indexed.
- **C#, Python, JavaScript and TypeScript** are searched by function and class; XML, JSON, YAML and Markdown
  are split into fixed windows, so answers about config files are less precise.
- **Searches are a guide, not proof.** If a result looks wrong, ask Claude to search again with different words.
- It does not edit anything: the code is mounted read-only and every tool only reads.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `code-search` is missing in Claude Desktop, or shows an error | Docker Desktop must be running. Run step 3 in PowerShell to see the real error. Check the path in the config and that backslashes are doubled. Fully quit and restart Claude Desktop. |
| "Could not get an embedding for the query" | The embedding service is down or still downloading: `docker compose up -d ollama` and wait for `healthy`. |
| First search after starting is slow (about 30 seconds) | The embedding model is loading into memory once; later searches take 1 to 2 seconds. Claude Desktop also needs about 20 seconds to start the search server the first time a chat uses it. |
| `docker compose` is not recognised | Install or update Docker Desktop. |
| Claude does not use the tool | Say "use code-search" in your question, or check the tool is enabled for the chat. |

## What is in this folder

| Path | Purpose |
|---|---|
| `docker-compose.yml`, `Dockerfile` | How the two containers are built and run |
| `src/`, `pyproject.toml` | The search server's code |
| `data/` | The search index (kept separate from the code; mounted into the container) |
| `repos/` | The indexed source files, mounted read-only so Claude can read them |
| `registry.yaml` | Which repos are served, with their descriptions |
