"""Pick a stratified, deterministic 40-question subset of the JS/TS blind questions for the MCP trial.

    python scripts/agent/js_agent_select.py            # writes evals/questions/js/agent40.yaml

10 per repo with a fixed quota per type (paraphrase 2, near_duplicate 2, vague 2, test_bait 2, module 1,
config 1), chosen by a hash of the question id so the choice is reproducible and not made by whoever
reads the results. Entries are copied unchanged (labels are path + lines).
"""
import hashlib
from collections import Counter
from pathlib import Path

import yaml

REPOS = ["bulletproof-react", "angular-realworld", "axios", "express"]
QUOTA = {"paraphrase": 2, "near_duplicate": 2, "vague": 2, "test_bait": 2, "module": 1, "config": 1}
SEED = "jsagent40"


def pick(entries):
    chosen = []
    for t, k in QUOTA.items():
        pool = sorted((e for e in entries if e["type"] == t),
                      key=lambda e: hashlib.sha1(f"{SEED}:{e['id']}".encode()).hexdigest())
        chosen += pool[:k]
    return sorted(chosen, key=lambda e: e["id"])


def main():
    out = []
    for repo in REPOS:
        entries = yaml.safe_load(Path(f"evals/questions/js/{repo}.yaml").read_text(encoding="utf-8"))
        out += pick(entries)
    header = ("# 40 JS/TS questions for the MCP trial, picked by scripts/agent/js_agent_select.py (stratified by type,\n"
              "# chosen by hash of the id). Entries are copies of evals/questions/js/<repo>.yaml.\n")
    Path("evals/questions/js/agent40.yaml").write_text(
        header + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=100), encoding="utf-8")
    print(len(out), "questions;", dict(Counter(e["repo"] for e in out)), dict(Counter(e["type"] for e in out)),
          "holdout:", sum(e["holdout"] for e in out))


if __name__ == "__main__":
    main()
