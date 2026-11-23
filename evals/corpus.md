# Evaluation corpus

The Python and JS/TS evals run on public repositories, cloned next to this project (outside git) at the
commits below. Line-range labels in `evals/questions/js/` and the symbol labels in `evals/questions/python/`
were written against exactly these commits; a different commit can shift labeled lines.

| Repo | Used for | URL | Commit |
|---|---|---|---|
| boltons | Python eval | https://github.com/mahmoud/boltons | `d31d821` |
| full-stack-fastapi-template | Python eval (as `fastapi-template`) | https://github.com/fastapi/full-stack-fastapi-template | `aabb901` |
| sqlite-utils | Python eval | https://github.com/simonw/sqlite-utils | `9c66baf` |
| bulletproof-react | JS/TS eval (`apps/react-vite` only) | https://github.com/alan2207/bulletproof-react | `9506629` |
| angular-realworld-example-app | JS/TS eval | https://github.com/gothinkster/angular-realworld-example-app | `d426ec8` |
| axios | JS/TS eval | https://github.com/axios/axios | `9f0f4dd` |
| express | JS/TS eval | https://github.com/expressjs/express | `43fca52` |

## Rebuild an experiment index

```powershell
# clone and pin, e.g. for JS/TS (the registry paths expect ..\jseval-repos\ and ..\pyeval-repos\)
git clone https://github.com/axios/axios ..\jseval-repos\axios; git -C ..\jseval-repos\axios checkout 9f0f4dd
# point the registry at your clones (paths are in evals/registries/js.yaml and python.yaml), then:
$env:CODESEARCH_DATA_DIR="data-js"; $env:CODESEARCH_REGISTRY="evals/registries/js.yaml"
codesearch index --all --force
python scripts\eval\js_eval_all.py rebuild
```

Embedding about 2,000 JS/TS chunks takes over an hour on a CPU-only laptop; the Python set is smaller.
The registries hold absolute paths for the machine they were made on; edit them for yours.
