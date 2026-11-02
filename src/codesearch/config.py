from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Embeddings (only embed.py will talk to Ollama)
EMBEDDING_MODEL = "qwen3-embedding:0.6b"
EMBED_BATCH_SIZE = 16
EMBED_MAX_RETRIES = 3
QUERY_INSTRUCTION = "Given a natural language question about a codebase, retrieve relevant code"

# Storage
DATA_DIR = PROJECT_ROOT / "data"
LANCEDB_DIR = DATA_DIR / "lancedb"
TABLE_NAME = "chunks"
REGISTRY_PATH = PROJECT_ROOT / "repos.yaml"
EVAL_QUESTIONS_PATH = PROJECT_ROOT / "evals" / "questions.yaml"
EVAL_CONTRIBUTED_PATH = PROJECT_ROOT / "evals" / "contributed.yaml"

# File collection
MAX_FILE_BYTES = 1_000_000
ALWAYS_INCLUDE_EXTENSIONS = {".md", ".json", ".yaml", ".yml", ".csproj"}
EXCLUDE_DIRS = {"bin", "obj", "Migrations", "node_modules", "dist",
                "build", "target", "vendor", ".venv", "__pycache__"}
EXCLUDE_FILE_GLOBS = ["*.g.cs", "*.Designer.cs", "*.min.js",
                      "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "*.lock"]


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

EMBED_NUM_CTX = 8192   # context window; low defaults can silently cut long chunks