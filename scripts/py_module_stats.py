import sys
from collections import Counter
from pathlib import Path
from codesearch.chunker import chunk_file
from codesearch.files import collect_files
from codesearch.registry import RepoConfig
P=Path('../pyeval-repos')
roots={'sqlite-utils':P/'sqlite-utils','fastapi-template':P/'full-stack-fastapi-template/backend','boltons':P/'boltons'}
show=sys.argv[1:]
for repo,root in roots.items():
    mods=[]
    for rel in collect_files(RepoConfig(repo,root,include_extensions=['.py'])):
        for c in chunk_file(repo,rel.as_posix(),(root/rel).read_text(encoding='utf-8-sig',errors='replace')):
            if c.kind=='module': mods.append(c)
    sizes=[len(c.code.strip().splitlines()) for c in mods]
    print(repo,'module chunks',len(mods),'median lines',sorted(sizes)[len(sizes)//2],'max',max(sizes),'<=3 lines',sum(s<=3 for s in sizes),'with context',sum(bool(c.context) for c in mods))
    for c in mods:
        if any(s in c.path for s in show):
            print(f"  {c.path}:{c.start_line}-{c.end_line} [{len(c.code.splitlines())}L] ctx={c.context!r}")
