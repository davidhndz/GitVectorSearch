"""Pick a stratified, deterministic subset of the Python adversarial questions for the agent trial.

    python scripts/agent/py_agent_select.py            # writes evals/questions/python/agent40.yaml

13-14 questions per repo with a fixed quota per type (paraphrase 3, near_duplicate 4, vague 2, test_bait 2,
module 1, config 1; sqlite-utils gets one extra near_duplicate), chosen by a hash of the question id, so
the choice is reproducible and not made by whoever reads the results. Entries are copied unchanged.
"""
import hashlib
from pathlib import Path

import yaml

REPOS = ["fastapi-template", "sqlite-utils", "boltons"]
QUOTA = {"paraphrase": 3, "near_duplicate": 4, "vague": 2, "test_bait": 2, "module": 1, "config": 1}
EXTRA = {"sqlite-utils": {"near_duplicate": 5}}
SEED = "agent40"


def pick(entries, repo):
    quota = {**QUOTA, **EXTRA.get(repo, {})}
    chosen = []
    for t, k in quota.items():
        pool = sorted((e for e in entries if e["type"] == t),
                      key=lambda e: hashlib.sha1(f"{SEED}:{e['id']}".encode()).hexdigest())
        chosen += pool[:k]
    return sorted(chosen, key=lambda e: e["id"])


def main():
    out = []
    for repo in REPOS:
        entries = yaml.safe_load(Path(f"evals/questions/python/{repo}.yaml").read_text(encoding="utf-8"))
        out += pick(entries, repo)
    header = ("# 40 Python questions for the agent trial, picked by scripts/agent/py_agent_select.py (stratified by type,\n"
              "# chosen by hash of the id). Entries are copies of evals/questions/python/<repo>.yaml.\n")
    Path("evals/questions/python/agent40.yaml").write_text(
        header + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=100), encoding="utf-8")
    from collections import Counter
    print(len(out), "questions;", dict(Counter(e["repo"] for e in out)), dict(Counter(e["type"] for e in out)),
          "holdout:", sum(e["holdout"] for e in out))


if __name__ == "__main__":
    main()
