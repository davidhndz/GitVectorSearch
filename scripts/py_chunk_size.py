import json,glob
from pathlib import Path
from codesearch.chunker import chunk_file
P=Path('../pyeval-repos')
roots={'sqlite-utils':P/'sqlite-utils','fastapi-template':P/'full-stack-fastapi-template/backend','boltons':P/'boltons'}
cache={}
def chunks(repo,path):
    k=(repo,path)
    if k not in cache: cache[k]=chunk_file(repo,path,(roots[repo]/path).read_text(encoding='utf-8-sig',errors='replace'))
    return cache[k]
qs=[]
for f in sorted(glob.glob('evals/results/runs/*_qwen3_py_*.json')): qs+=json.load(open(f,encoding='utf-8'))['questions']
for q in qs:
    if q['rank'] and q['rank']>=4:
        out=[]
        for e in q['expected']:
            cs=[c for c in chunks(q['repo'],e['path']) if c.symbol==e['symbol']]
            out.append(f"{e['path'].rsplit('/',1)[-1]}::{e['symbol']} -> "+",".join(f"{c.kind}:{len(c.code.strip().splitlines())}L" for c in cs))
        print(q['id'],'r%d'%q['rank'],'|'.join(out))
print('---- by expected chunk size (smallest matching chunk)')
import statistics
rows=[]
for q in qs:
    best=None
    for e in q['expected']:
        for c in chunks(q['repo'],e['path']):
            if c.symbol==e['symbol']:
                n=len(c.code.strip().splitlines()); best=n if best is None else min(best,n)
    rows.append((best,q['rank'],q['type']))
for lo,hi in [(0,5),(6,10),(11,25),(26,60),(61,9999)]:
    r=[x for x in rows if x[0] is not None and lo<=x[0]<=hi and x[2]!='module']
    if r:
        rr=[1/x[1] for x in r]; print(f"{lo}-{hi} lines: n={len(r)} MRR={sum(rr)/len(rr):.3f} R@1={sum(x[1]==1 for x in r)/len(r):.2f} rank>5={sum(x[1]>5 for x in r)}")
