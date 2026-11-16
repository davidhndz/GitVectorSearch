import functools, sys
from types import SimpleNamespace
from codesearch import evaluate
from codesearch.search import search, Ranking, _is_test_path
qs=[]
for r in ['fastapi-template','sqlite-utils','boltons']:
    qs+=evaluate.load_questions(__import__('pathlib').Path(f'evals/python_{r}.yaml'))
def run(name, **kw):
    rep=evaluate.run_eval(qs, limit=20, search_fn=functools.partial(search, ranking=Ranking(**kw)))
    m=evaluate.metrics(rep.outcomes,20)
    bait=[o for o in rep.outcomes if o.question.type=='test_bait']
    mb=evaluate.metrics(bait,20)
    # test chunks in top 5 per question
    ttop=0
    for o in rep.outcomes:
        ttop+=sum(1 for t in o.top[:5] if _is_test_path(t.split(':',1)[1].split(' :: ')[0]))
    print(f"{name:<22} ALL MRR {m['mrr']:.3f} R@1 {m['recall'][1]:.2f} R@5 {m['recall'][5]:.2f} | test_bait MRR {mb['mrr']:.3f} R@1 {mb['recall'][1]:.2f} | test chunks in top5 total {ttop}")
    return rep
run('test_weight 0.5 (default)')
run('test_weight 1.0', test_weight=1.0)
run('test_weight 0.0', test_weight=0.0)
run('legacy kw1.0 test1.0', keyword_weight=1.0, test_weight=1.0)
