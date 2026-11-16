import json,glob,sys
from pathlib import Path
from codesearch.chunker import chunk_file
P=Path('../pyeval-repos')
roots={'sqlite-utils':P/'sqlite-utils','fastapi-template':P/'full-stack-fastapi-template/backend','boltons':P/'boltons'}
def load(tag):
    qs={}
    for r in roots:
        f=sorted(glob.glob(f'evals/results/runs/*_qwen3_{tag}_{r}.json'))[-1]
        for q in json.load(open(f,encoding='utf-8'))['questions']: qs[q['id']]=q
    return qs
a,b=load(sys.argv[1]),load(sys.argv[2])
cache={}
def size(q):
    best=None
    for e in q['expected']:
        k=(q['repo'],e['path'])
        if k not in cache: cache[k]=chunk_file(q['repo'],e['path'],(roots[q['repo']]/e['path']).read_text(encoding='utf-8-sig',errors='replace'))
        for c in cache[k]:
            if c.symbol==e['symbol'] and c.kind!='module':
                n=len(c.code.strip().splitlines()); best=n if best is None else min(best,n)
    return best
rows=[(size(a[i]),a[i]['rank'],b[i]['rank'],i) for i in a]
tiny=[r for r in rows if r[0] is not None and r[0]<=10]
mrr=lambda rs,idx:sum(1/r[idx] for r in rs if r[idx])/len(rs)
print(f"answers <=10 lines: n={len(tiny)} MRR {mrr(tiny,1):.3f} -> {mrr(tiny,2):.3f}; ranks:",[(r[3],r[1],r[2]) for r in tiny])
big=[r for r in rows if r[0] is not None and r[0]>10]
print(f"answers >10 lines: n={len(big)} MRR {mrr(big,1):.3f} -> {mrr(big,2):.3f}")
