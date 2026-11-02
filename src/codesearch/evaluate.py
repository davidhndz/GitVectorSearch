import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import yaml

from codesearch import config
from codesearch.search import Result, search

KS = (1, 3, 5, 10)


class EvalFileError(ValueError):
    pass


@dataclass
class Expected:
    path: str | None = None      # repo-relative, forward slashes, case-insensitive
    symbol: str | None = None    # exact, e.g. "OrderService.Create"
    repo: str | None = None      # defaults to the question's repo


@dataclass
class Question:
    id: str
    question: str
    expected: list[Expected]
    repo: str | None = None
    language: str | None = None
    type: str = "natural"        # natural | identifier | config | vague
    holdout: bool = False        # never tune against these


@dataclass
class Outcome:
    question: Question
    rank: int | None             # 1-based rank of the first correct result, None = miss
    top: list[str]               # "path :: symbol" for the returned results


@dataclass
class Report:
    limit: int
    repo_filter: bool = True     # False = every question searched all repos
    outcomes: list[Outcome] = field(default_factory=list)


# ---------- loading ----------

def default_question_files() -> list[Path]:
    """Hand-written draft set plus whatever colleagues contributed (see eval_import.py)."""
    return [p for p in (config.EVAL_QUESTIONS_PATH, config.EVAL_CONTRIBUTED_PATH) if p.exists()]


def load_questions(path: Path | None = None) -> list[Question]:
    paths = [Path(path)] if path else default_question_files()
    questions: list[Question] = []
    seen: set[str] = set()
    for p in paths:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
        if not isinstance(data, list):
            raise EvalFileError(f"{p}: expected a YAML list of questions")
        for i, raw in enumerate(data, 1):
            qid = str(raw.get("id") or f"{p.name}#{i}")
            if qid in seen:
                raise EvalFileError(f"Duplicate question id {qid!r}")
            seen.add(qid)

            if not str(raw.get("question") or "").strip():
                raise EvalFileError(f"{qid}: missing 'question'")
            expected = [Expected(e.get("path"), e.get("symbol"), e.get("repo"))
                        for e in raw.get("expected") or []]
            if not expected or any(not (e.path or e.symbol) for e in expected):
                raise EvalFileError(f"{qid}: each 'expected' entry needs a path and/or symbol")

            questions.append(Question(
                id=qid,
                question=raw["question"],
                expected=expected,
                repo=raw.get("repo"),
                language=raw.get("language"),
                type=raw.get("type", "natural"),
                holdout=bool(raw.get("holdout", False)),
            ))
    return questions


# ---------- scoring ----------

def _norm(p: str) -> str:
    return p.replace("\\", "/").lower()


def _matches(r: Result, e: Expected, repo: str | None = None) -> bool:
    """When an entry has both path and symbol, both must match. The repo must match too
    when the entry or the question names one (matters when all repos are searched)."""
    want_repo = e.repo or repo
    if want_repo and r.repo != want_repo:
        return False
    if e.path and _norm(r.path) != _norm(e.path):
        return False
    if e.symbol and r.symbol != e.symbol:
        return False
    return True


def rank_of_first_hit(
    results: list[Result], expected: list[Expected], repo: str | None = None
) -> int | None:
    for rank, r in enumerate(results, 1):
        if any(_matches(r, e, repo) for e in expected):
            return rank
    return None


def run_eval(
    questions: list[Question],
    limit: int = config.DEFAULT_LIMIT,
    search_fn: Callable[..., list[Result]] = search,
    progress: Callable[[str], None] = lambda s: None,
    use_repo_filter: bool = True,
) -> Report:
    """use_repo_filter=False ignores each question's repo when searching (every repo is
    searched) but still requires the answer to come from that repo."""
    report = Report(limit, use_repo_filter)
    for i, q in enumerate(questions, 1):
        results = search_fn(q.question, q.repo if use_repo_filter else None, q.language, limit)[:limit]
        report.outcomes.append(Outcome(
            question=q,
            rank=rank_of_first_hit(results, q.expected, q.repo),
            top=[f"{r.repo}:{r.path} :: {r.symbol or '(file)'}" for r in results],
        ))
        progress(f"  [{i}/{len(questions)}] {q.id}")
    return report


def metrics(outcomes: list[Outcome], limit: int) -> dict:
    n = len(outcomes)
    if n == 0:
        return {"n": 0, "mrr": 0.0, "recall": {}}
    ks = sorted({k for k in KS if k <= limit} | {limit})
    return {
        "n": n,
        "mrr": sum(1 / o.rank for o in outcomes if o.rank) / n,
        "recall": {k: sum(1 for o in outcomes if o.rank and o.rank <= k) / n for k in ks},
    }


def _groups(report: Report) -> dict[str, list[Outcome]]:
    groups: dict[str, list[Outcome]] = {"ALL": report.outcomes}
    by_type: dict[str, list[Outcome]] = defaultdict(list)
    for o in report.outcomes:
        by_type[o.question.type].append(o)
    for t in sorted(by_type):
        groups[f"type={t}"] = by_type[t]
    by_repo: dict[str, list[Outcome]] = defaultdict(list)
    for o in report.outcomes:
        by_repo[o.question.repo or "(any)"].append(o)
    if len(by_repo) > 1:
        for r in sorted(by_repo):
            groups[f"repo={r}"] = by_repo[r]
    tuning = [o for o in report.outcomes if not o.question.holdout]
    holdout = [o for o in report.outcomes if o.question.holdout]
    if holdout:
        groups["tuning set"] = tuning
        groups["holdout set"] = holdout
    return groups


# ---------- output ----------

def format_report(report: Report, show_misses: bool = True) -> str:
    groups = {name: metrics(outs, report.limit) for name, outs in _groups(report).items()}
    ks = list(groups["ALL"]["recall"])

    mode = "each question filtered to its repo" if report.repo_filter else "ALL repos searched (no filter)"
    header = f"search mode: {mode}\n\n{'GROUP':<20}{'N':>4}" + "".join(f"{'R@' + str(k):>8}" for k in ks) + f"{'MRR':>8}"
    lines = [header]
    for name, m in groups.items():
        lines.append(
            f"{name:<20}{m['n']:>4}"
            + "".join(f"{m['recall'][k]:>8.2f}" for k in ks)
            + f"{m['mrr']:>8.3f}"
        )

    if show_misses:
        misses = [o for o in report.outcomes if o.rank is None]
        if misses:
            lines.append(f"\nMISSES ({len(misses)}):")
        for o in misses:
            q = o.question
            want = ", ".join(" / ".join(x for x in (e.path, e.symbol) if x) for e in q.expected)
            lines.append(f"\n  {q.id} [{q.type}] {q.question}")
            lines.append(f"    expected: {want}")
            for t in o.top[:3]:
                lines.append(f"    got:      {t}")
    return "\n".join(lines)


def save_report(report: Report, path: Path, label: str = "") -> None:
    groups = {name: metrics(outs, report.limit) for name, outs in _groups(report).items()}
    doc = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "label": label,
        "limit": report.limit,
        "repo_filter": report.repo_filter,
        "metrics": groups,
        "questions": [
            {"id": o.question.id, "type": o.question.type, "holdout": o.question.holdout,
             "rank": o.rank, "top": o.top}
            for o in report.outcomes
        ],
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(doc, indent=2), encoding="utf-8")
