"""Turn a blind writer's raw YAML into an eval file (ids, repo, holdout by hash of the text).

    python scripts/eval/py_build_questions.py RAW.yaml REPO_NAME OUT.yaml ID_PREFIX

Holdout is decided here, by a hash of the question text (25%, rounded up), before any search is run, so
neither the writer nor whoever tunes picks it.
"""
import hashlib
import sys
from pathlib import Path

import yaml

HOLDOUT_SHARE = 0.25


def text_hash(question: str) -> int:
    return int(hashlib.sha1(question.strip().lower().encode("utf-8")).hexdigest(), 16)


def holdout_set(questions: list[str]) -> set[str]:
    """The 25% of questions (rounded up) with the smallest text hash: exact share, and chosen by
    the text alone, so neither the writer nor the tuner picks them."""
    n = round(len(questions) * HOLDOUT_SHARE + 0.4999)   # 30 questions -> 8 holdout
    return set(sorted(questions, key=text_hash)[:n])


def main(raw_path, repo, out_path, prefix):
    raw = yaml.safe_load(Path(raw_path).read_text(encoding="utf-8"))
    out = []
    hold = holdout_set([" ".join(str(r["question"]).split()) for r in raw])
    for i, r in enumerate(raw, 1):
        q = " ".join(str(r["question"]).split())
        entry = {
            "id": f"{prefix}{i:03d}",
            "question": q,
            "type": r["type"],
            "holdout": q in hold,
            "repo": repo,
            "contributor": "claude-python-blind",
            "expected": [{"repo": repo, "path": e["path"], "symbol": e["symbol"]} for e in r["expected"]],
        }
        if r.get("note"):
            entry["note"] = r["note"]
        if r.get("bait"):
            entry["bait"] = r["bait"]
        out.append(entry)
    header = (
        f"# Python adversarial questions for {repo} (NOT human truth). Written blind by a subagent from\n"
        "# evals/prompts/python_v1.md; labels checked against the index. Holdout = hash of the text,\n"
        "# decided before any search was run: never move it, never tune on those misses.\n"
    )
    Path(out_path).write_text(header + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=100),
                              encoding="utf-8")
    h = sum(e["holdout"] for e in out)
    print(f"{out_path}: {len(out)} questions, {h} holdout")


if __name__ == "__main__":
    main(*sys.argv[1:5])
