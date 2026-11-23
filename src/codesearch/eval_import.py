"""Turn a colleague-filled CSV (evals/template/question_template.csv) into eval questions.

Colleagues write a question and say where the answer lives in their own words (a file name,
a class, a method). This module looks those names up in the index and writes exact
path/symbol answers to evals/questions/contributed.yaml, flagging anything it cannot resolve.
"""
import csv
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from codesearch import config
from codesearch.evaluate import Expected
from codesearch.languages import code_extensions

MAX_MATCHES = 3          # more matches than this = the name is too vague to be an answer
HOLDOUT_EVERY = 5        # ~20% of contributed questions are holdout, chosen by hash of the text
IndexRow = tuple[str, str, str]   # (repo, path, symbol)


@dataclass
class RowResult:
    line: int
    question: str
    entry: dict | None = None                  # the YAML entry, when the row is usable
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _is_path(item: str) -> bool:
    exts = code_extensions() | config.ALWAYS_INCLUDE_EXTENSIONS
    return "/" in item or "\\" in item or Path(item).suffix.lower() in exts


def resolve_item(item: str, rows: list[IndexRow], repo: str | None) -> tuple[list[Expected], str | None]:
    """Look up one name from the answer column. Returns (matches, problem)."""
    item = item.strip()
    pool = [r for r in rows if not repo or r[0] == repo]
    found: dict[tuple, Expected] = {}

    if _is_path(item):
        want = item.replace("\\", "/").lower().lstrip("/")
        for r, p, _ in pool:
            low = p.lower()
            if low == want or low.endswith("/" + want):
                found[(r, p)] = Expected(path=p, repo=r)
    else:
        want = item.lower()
        for r, _, s in pool:
            low = s.lower()
            if s and (low == want or low.endswith("." + want)):
                found[(r, s)] = Expected(symbol=s, repo=r)

    if not found:
        return [], f"{item!r}: not found in the index" + (f" (repo {repo})" if repo else "")
    if len(found) > MAX_MATCHES:
        return [], f"{item!r}: too vague, matches {len(found)} places. Use Class.Method or a longer path"
    return list(found.values()), None


def _split_answer(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"[;\n]", text or "") if p.strip()]


def _is_holdout(question: str) -> bool:
    digest = hashlib.sha1(question.strip().lower().encode("utf-8")).hexdigest()
    return int(digest, 16) % HOLDOUT_EVERY == 0


def _leaks(question: str, expected: list[Expected]) -> list[str]:
    """Names from the answer that also appear in the question (makes it too easy)."""
    q = question.lower()
    names = []
    for e in expected:
        if e.symbol:
            names.append(e.symbol.split(".")[-1])
        if e.path:
            names.append(Path(e.path).stem)
    return sorted({n for n in names if len(n) > 3 and n.lower() in q})


def process_rows(csv_rows: list[dict], index: list[IndexRow], known_repos: set[str]) -> list[RowResult]:
    out: list[RowResult] = []
    for n, raw in enumerate(csv_rows, start=2):                      # line 1 is the header
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        question = row.get("question", "")
        if not question or row.get("contributor", "").upper().startswith("EXAMPLE"):
            continue

        res = RowResult(n, question)
        repo = row.get("repo") or None
        if repo and repo not in known_repos:
            res.errors.append(f"unknown repo {repo!r} (known: {', '.join(sorted(known_repos))})")

        names = _split_answer(row.get("answer", ""))
        if not names:
            res.errors.append("answer is empty")

        expected: list[Expected] = []
        if not res.errors:
            for name in names:
                matches, problem = resolve_item(name, index, repo)
                if problem:
                    res.errors.append(problem)
                expected.extend(matches)

        if not res.errors:
            leaked = _leaks(question, expected)
            if leaked:
                res.warnings.append(
                    f"question contains answer name(s) {leaked}; consider rewording without them")
            if len({e.repo for e in expected}) > 1 and repo:
                res.warnings.append("answers span several repos")
            res.entry = {
                "question": question,
                "type": "natural",
                "holdout": _is_holdout(question),
                **({"repo": repo} if repo else {}),
                "contributor": row.get("contributor") or "unknown",
                "expected": [
                    {k: v for k, v in (("repo", e.repo), ("path", e.path), ("symbol", e.symbol)) if v}
                    for e in expected
                ],
            }
            if row.get("notes"):
                res.entry["notes"] = row["notes"]
        out.append(res)
    return out


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:      # utf-8-sig: Excel adds a BOM
        return list(csv.DictReader(f))


def index_rows() -> list[IndexRow]:
    from codesearch import store          # imported here so tests of the pure logic need no database

    table = store.open_table()
    n = table.count_rows()
    rows = table.search().select(["repo", "path", "symbol"]).limit(n).to_list()
    return sorted({(r["repo"], r["path"], r["symbol"]) for r in rows})


def append_entries(results: list[RowResult], target: Path = config.EVAL_CONTRIBUTED_PATH) -> int:
    """Append usable entries to the contributed file. Questions already there are skipped
    so the same CSV can be imported twice. Returns how many were added."""
    existing = (yaml.safe_load(target.read_text(encoding="utf-8")) or []) if target.exists() else []
    have = {e["question"].strip().lower() for e in existing}
    next_id = 1 + max((int(e["id"][1:]) for e in existing if re.fullmatch(r"c\d+", str(e["id"]))), default=0)

    added = 0
    for r in results:
        if not r.entry or r.question.strip().lower() in have:
            continue
        existing.append({"id": f"c{next_id:03d}", **r.entry})
        have.add(r.question.strip().lower())
        next_id += 1
        added += 1

    if added:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            yaml.safe_dump(existing, sort_keys=False, allow_unicode=True, width=100),
            encoding="utf-8",
        )
    return added


def format_results(results: list[RowResult]) -> str:
    ok = [r for r in results if r.entry]
    bad = [r for r in results if not r.entry]
    lines = [f"{len(ok)} usable, {len(bad)} need fixing, {len(results)} rows read."]
    for r in results:
        if r.errors or r.warnings:
            lines.append(f"\n  row {r.line}: {r.question}")
            lines += [f"    ERROR:   {e}" for e in r.errors]
            lines += [f"    warning: {w}" for w in r.warnings]
    return "\n".join(lines)
