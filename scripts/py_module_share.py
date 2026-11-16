import json,glob,sys
from codesearch import evaluate
def load(tag):
    qs={}
    for r in ['fastapi-template','sqlite-utils','boltons']:
        f=sorted(glob.glob(f'evals/results/runs/*_qwen3_{tag}_{r}.json'))[-1]
        for q in json.load(open(f,encoding='utf-8'))['questions']: qs[q['id']]=q
    return qs
def is_mod(t):
    rp,sym=t.split(' :: ',1); path=rp.split(':',1)[1]
    return sym==path.rsplit('/',1)[-1].rsplit('.',1)[0]
rr=lambda q:1/q['rank'] if q['rank'] else 0
for tag in sys.argv[1:]:
    qs=load(tag)
    top5=sum(is_mod(t) for q in qs.values() for t in q['top'][:5])
    nonmod_q=[q for q in qs.values() if q['type'] not in('module','config')]
    wrong=sum(is_mod(t) for q in nonmod_q for t in q['top'][:5] if not any(is_mod(t) and e['symbol']==t.split(' :: ')[1] for e in q['expected']))
    print(tag,'module chunks in top5 over all questions:',top5,' in non-module/config questions:',wrong)
a,b=load(sys.argv[1]),load(sys.argv[2])
ids=[i for i in a if a[i]['type'] in('module','config')]
d=[rr(b[i])-rr(a[i]) for i in ids]; lo,hi=evaluate.bootstrap_ci(d)
print(f'module+config n={len(ids)} delta {sum(d)/len(d):+.3f} CI [{lo:+.3f},{hi:+.3f}]')
ids=[i for i in a if a[i]['type'] not in('module','config')]
d=[rr(b[i])-rr(a[i]) for i in ids]; lo,hi=evaluate.bootstrap_ci(d)
print(f'others n={len(ids)} delta {sum(d)/len(d):+.3f} CI [{lo:+.3f},{hi:+.3f}]')
