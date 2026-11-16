from pathlib import Path
from codesearch import evaluate
qs=[]
for r in ['fastapi-template','sqlite-utils','boltons']:
    qs+=evaluate.load_questions(Path(f'evals/python_{r}.yaml'))
rep=evaluate.run_eval(qs, limit=20, use_repo_filter=False)
m=evaluate.metrics(rep.outcomes,20); lo,hi=m['mrr_ci']
print(f"NO repo filter: MRR {m['mrr']:.3f} [{lo:.2f}-{hi:.2f}] R@1 {m['recall'][1]:.2f} R@5 {m['recall'][5]:.2f} R@20 {m['recall'][20]:.2f}")
for o in rep.outcomes:
    if o.rank is None or o.rank>5: print(o.question.id,o.rank,o.top[:3])
