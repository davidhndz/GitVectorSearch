import logging
import random
import sys
from collections import Counter

from codesearch.chunker import chunk_file
from codesearch.files import collect_files
from codesearch.registry import get_repo

logging.basicConfig(level=logging.WARNING)

repo = get_repo(sys.argv[1])
all_chunks = []
for rel in collect_files(repo):
    text = (repo.path / rel).read_text(encoding="utf-8-sig", errors="replace")
    all_chunks += chunk_file(repo.name, rel, text)

print(f"{len(all_chunks)} chunks")
print("by kind:    ", Counter(c.kind for c in all_chunks).most_common())
print("by language:", Counter(c.language for c in all_chunks).most_common())
sizes = [c.end_line - c.start_line + 1 for c in all_chunks]
print(f"lines per chunk: min {min(sizes)}, max {max(sizes)}, avg {sum(sizes)//len(sizes)}")

random.seed(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
for c in random.sample(all_chunks, min(20, len(all_chunks))):
    print("\n" + "=" * 70)
    print(f"{c.path}:{c.start_line}-{c.end_line}  [{c.language}/{c.kind}]  {c.symbol!r}")
    print("-" * 70)
    body = c.code.split("\n")
    print("\n".join(body[:10]))
    if len(body) > 10:
        print(f"   ... ({len(body) - 10} more lines)")