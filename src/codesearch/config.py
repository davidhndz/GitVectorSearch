import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Embeddings (only embed.py will talk to Ollama)
EMBED_BATCH_SIZE = 16
EMBED_MAX_RETRIES = 3
QUERY_INSTRUCTION = "Given a natural language question about a codebase, retrieve relevant code"

# Each profile = one embedding model with its own prompt format and its own index folder, so
# models can be compared side by side. Pick one with the CODESEARCH_PROFILE environment variable.
# Prefixes are model-specific: check the model card before adding a profile.
PROFILES = {
    "qwen3": {
        "model": "qwen3-embedding:0.6b",
        "backend": "ollama",
        "query_prefix": f"Instruct: {QUERY_INSTRUCTION}\nQuery:",
        "doc_prefix": "",
        "data_dir": "data",
    },
    # License is CC BY-NC 4.0 (non-commercial): fine for evaluation, check before production use.
    # Ollama cannot serve this GGUF as an embedding model (no pooling metadata, it only
    # reports "completion"), so it runs on llama.cpp's llama-server with --pooling last.
    "jina-code": {
        "model": "jinaai/jina-code-embeddings-0.5b-GGUF:Q8_0",
        "backend": "llama-server",
        "query_prefix": "Find the most relevant code snippet given the following query:\n",
        "doc_prefix": "Candidate code snippet:\n",
        "data_dir": "data-jina-code",
    },
    # Apache-2.0, 161M params, 768 dims, trained on code incl. C#. Symmetric model: no prefixes
    # (the model card shows raw text for queries and documents). It is a community upload on
    # Ollama, not Jina's own. Trained at 512 tokens, 8192 supported, so very long chunks may
    # embed less well. Jina has since deprecated it in favor of newer models.
    "jina-v2-code": {
        "model": "ordis/jina-embeddings-v2-base-code",
        "backend": "ollama",
        "query_prefix": "",
        "doc_prefix": "",
        "data_dir": "data-jina-v2-code",
    },
}
PROFILE = os.environ.get("CODESEARCH_PROFILE", "qwen3")
if PROFILE not in PROFILES:
    raise ValueError(f"Unknown CODESEARCH_PROFILE {PROFILE!r}. Choose one of: {', '.join(PROFILES)}")
_P = PROFILES[PROFILE]
EMBEDDING_MODEL = _P["model"]
EMBED_BACKEND = _P["backend"]                      # "ollama" or "llama-server"
EMBED_SERVER_URL = os.environ.get("CODESEARCH_EMBED_URL", "http://127.0.0.1:8080")
QUERY_PREFIX = _P["query_prefix"]
DOC_PREFIX = _P["doc_prefix"]

# Storage. CODESEARCH_DATA_DIR / CODESEARCH_REGISTRY point an experiment (or a stress index with
# extra "distractor" repos) at its own folder and repo list without touching the live index.
DATA_DIR = PROJECT_ROOT / os.environ.get("CODESEARCH_DATA_DIR", _P["data_dir"])
LANCEDB_DIR = DATA_DIR / "lancedb"
TABLE_NAME = "chunks"
REGISTRY_PATH = PROJECT_ROOT / os.environ.get("CODESEARCH_REGISTRY", "repos.yaml")
EMBED_CACHE_PATH = DATA_DIR / "embed_cache.sqlite"   # text-hash -> vector, survives re-chunking
RUNS_DIR = PROJECT_ROOT / "evals" / "results" / "runs"   # every eval run is saved here
EVAL_QUESTIONS_PATH = PROJECT_ROOT / "evals" / "questions" / "questions.yaml"
EVAL_CONTRIBUTED_PATH = PROJECT_ROOT / "evals" / "questions" / "contributed.yaml"

# File collection
MAX_FILE_BYTES = 1_000_000
ALWAYS_INCLUDE_EXTENSIONS = {".md", ".json", ".yaml", ".yml", ".csproj"}
EXCLUDE_DIRS = {"bin", "obj", "Migrations", "node_modules", "dist",
                "build", "target", "vendor", ".venv", "__pycache__",
                "migrations", "site-packages", "venv", ".tox", ".mypy_cache", ".pytest_cache",   # Django migrations, virtualenvs, tool caches
                ".next", ".nuxt", ".angular", ".turbo", ".svelte-kit", "coverage", "storybook-static"}   # JS/TS build output and caches
EXCLUDE_FILE_GLOBS = ["*.g.cs", "*.Designer.cs", "*.min.js", "*.min.mjs", "*.bundle.js", "*.chunk.js",
                      "*.generated.ts", "*.generated.js",
                      "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "*.lock",
                      "*_pb2.py", "*_pb2_grpc.py"]       # generated protobuf / gRPC code


# Chunking
SMALL_CONTAINER_LINES = 60
FALLBACK_CHUNK_LINES = 60
FALLBACK_OVERLAP_LINES = 10
MAX_CHUNK_LINES = 300
SPLIT_OVERLAP_LINES = 5

# Search
DEFAULT_LIMIT = 10
CANDIDATE_MULTIPLIER = 3
RRF_K = 60
SNIPPET_LINES = 15
# Multi-query search: the caller (an agent) may pass rewordings, guessed identifiers and a
# hypothetical code snippet. Each extra costs an embedding, so they are capped.
MAX_ALTERNATIVES = 5
MAX_IDENTIFIERS = 10
MAX_HYPOTHETICAL_CHARS = 2000
# Class summaries (header + member signatures) and interfaces list every member name, so they
# match broadly but are rarely the answer to a "how/where" question. When these are True they
# are not returned as results (unless the query names them); a method hit carries its class
# summary as `context` instead.
CONTEXT_ONLY_SUMMARIES = True
CONTEXT_ONLY_INTERFACES = True
SUMMARY_KIND_SUFFIX = "_summary"   # chunker marks summary chunks as e.g. "class_summary"

# Oversized chunks (Python and JS/TS only, see LanguageConfig.split_oversized). A very large chunk is one blurry
# vector, so a question about one line of it loses to smaller chunks about the same topic.
#  - module code (constants, routes, scripts) over MODULE_SPLIT_MIN_CHARS is cut at blank-line / comment
#    boundaries into blocks of about BLOCK_TARGET_CHARS; smaller module chunks stay whole.
#  - a function over LONG_FUNCTION_CHARS keeps its whole-function chunk and also gets "_part" sub-chunks of about
#    BLOCK_TARGET_CHARS that carry its signature in the embedded text. Search shows a part as its parent function.
# CODESEARCH_SPLIT_MODULES=0 / CODESEARCH_SPLIT_FUNCTIONS=0 switch each off (for experiments and comparisons).
PART_KIND_SUFFIX = "_part"
BLOCK_TARGET_CHARS = 1500
MODULE_SPLIT_MIN_CHARS = 2200
LONG_FUNCTION_CHARS = 4000
SPLIT_MODULES = os.environ.get("CODESEARCH_SPLIT_MODULES", "1") != "0"
SPLIT_FUNCTIONS = os.environ.get("CODESEARCH_SPLIT_FUNCTIONS", "1") != "0"

EMBED_NUM_CTX = 8192   # context window; low defaults can silently cut long chunks