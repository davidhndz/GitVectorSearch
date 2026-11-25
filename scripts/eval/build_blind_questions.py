"""Turn a writer's raw YAML into an eval file (ids, repo, holdout by hash of the text) and check the labels
against the source: every `lines` range must exist and contain the `symbol`'s last name part.

    python scripts/eval/build_blind_questions.py RAW.yaml REPO_NAME REPO_PATH OUT.yaml ID_PREFIX

Language-neutral twin of js_build_questions.py, for evals/prompts/blind_v1.md. Holdout is decided here,
by a hash of the question text (25%, rounded up), before any search is run.
"""
import hashlib
import re
import sys
from pathlib import Path

import yaml

HOLDOUT_SHARE = 0.25


def text_hash(question: str) -> int:
    return int(hashlib.sha1(question.strip().lower().encode("utf-8")).hexdigest(), 16)


def holdout_set(questions: list[str]) -> set[str]:
    n = round(len(questions) * HOLDOUT_SHARE + 0.4999)
    return set(sorted(questions, key=text_hash)[:n])


def check_label(root: Path, e: dict) -> str | None:
    """Return a problem description, or None when the label is sound."""
    f = root / e["path"]
    if not f.is_file():
        return f"file not found: {e['path']}"
    lo, hi = e["lines"]
    rows = f.read_text(encoding="utf-8-sig", errors="replace").split("\n")
    if not (1 <= lo <= hi <= len(rows)):
        return f"lines {lo}-{hi} outside {e['path']} ({len(rows)} lines)"
    sym = str(e.get("symbol") or "")
    last = sym.strip().split(".")[-1]
    # a multi-word symbol is a description of unnamed top-level code, nothing to look up
    if last and re.fullmatch(r"[\w$]+", last) and last not in "\n".join(rows[lo - 1:hi]):
        return f"symbol {sym!r} not inside {e['path']}:{lo}-{hi}"
    return None


def main(raw_path, repo, repo_path, out_path, prefix):
    root = Path(repo_path)
    raw = yaml.safe_load(Path(raw_path).read_text(encoding="utf-8"))
    hold = holdout_set([" ".join(str(r["question"]).split()) for r in raw])
    out, problems = [], []
    for i, r in enumerate(raw, 1):
        q = " ".join(str(r["question"]).split())
        exp = []
        for e in r["expected"]:
            e = dict(e)
            e["lines"] = [int(x) for x in e["lines"]]
            bad = check_label(root, e)
            if bad:
                problems.append(f"{prefix}{i:03d}: {bad}")
            exp.append({"repo": repo, "path": e["path"], "symbol": e.get("symbol", ""), "lines": e["lines"]})
        entry = {"id": f"{prefix}{i:03d}", "question": q, "type": r["type"], "holdout": q in hold,
                 "repo": repo, "contributor": "claude-blind-v1", "expected": exp}
        if r.get("note"):
            entry["note"] = r["note"]
        out.append(entry)
    header = (
        f"# Adversarial questions for {repo} (NOT human truth). Written from evals/prompts/blind_v1.md by the\n"
        "# same Claude Code session that read the engine's source, so not fully blind (see the prompt file).\n"
        "# Labels are line ranges (chunker-independent), checked against the source.\n"
        "# Holdout = hash of the text, decided before any search was run: never move it, never tune on those misses.\n"
    )
    Path(out_path).write_text(header + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=100),
                              encoding="utf-8")
    print(f"{out_path}: {len(out)} questions, {sum(e['holdout'] for e in out)} holdout, {len(problems)} label problems")
    for p in problems:
        print("  ", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:6]))
