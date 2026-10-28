import sys
from collections import Counter

from codesearch.files import collect_files
from codesearch.registry import get_repo

name = sys.argv[1]
repo = get_repo(name)
files = collect_files(repo)

print(f"{name}: {len(files)} files")
print(Counter(f.suffix for f in files).most_common())

bad = [f for f in files if f.name.endswith((".g.cs", ".Designer.cs"))]
print("generated files slipped through:", len(bad))

print("\nFirst 15:")
for f in files[:15]:
    print("  ", f)