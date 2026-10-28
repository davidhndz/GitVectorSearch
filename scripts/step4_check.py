import sys
import time

import numpy as np

from codesearch.chunker import chunk_file
from codesearch.embed import build_embed_text, embed_documents, embed_query
from codesearch.files import collect_files
from codesearch.registry import get_repo

repo = get_repo(sys.argv[1])
queries = sys.argv[2:] or ["where do we authenticate with the API?"]

chunks = []
for rel in collect_files(repo):
    text = (repo.path / rel).read_text(encoding="utf-8-sig", errors="replace")
    chunks += chunk_file(repo.name, rel, text)

print(f"embedding {len(chunks)} chunks...")
t = time.time()
vecs = np.array(embed_documents([build_embed_text(c) for c in chunks]))
print(f"done in {time.time() - t:.1f}s, shape {vecs.shape}")

for q in queries:
    qv = np.array(embed_query(q))
    scores = vecs @ qv / (np.linalg.norm(vecs, axis=1) * np.linalg.norm(qv))
    print(f"\nQ: {q}")
    for i in np.argsort(-scores)[:5]:
        c = chunks[i]
        print(f"  {scores[i]:.3f}  {c.path}:{c.start_line}-{c.end_line}  {c.symbol or '(file)'}")