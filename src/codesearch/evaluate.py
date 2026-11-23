import hashlib
import json
import random
import subprocess
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

import yaml

from codesearch import config
from codesearch.search import Ranking, Result, _is_context, _named_in_query, search

KS = (1, 3, 5, 10, 20)
BOOTSTRAP_RESAMPLES = 1000


class EvalFileError(ValueError):
    pass


@dataclass
class Expected:
    path: str | None = None      # repo-relative, forward slashes, case-insensitive
    symbol: str | None = None    # exact, e.g. "OrderService.Create"
    repo: str | None = None      # defaults to the question's repo
    lines: tuple[int, int] | None = None   # 1-based inclusive answer range; chunker-independent (see _matches)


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
    unreachable: dict[str, str] = field(default_factory=dict)   # question id -> why it cannot pass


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
            expected = [Expected(e.get("path"), e.get("symbol"), e.get("repo"),
                                 tuple(e["lines"]) if e.get("lines") else None)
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
    if e.lines:
        # Label is a line range, so it holds whatever way the file is chunked: the chunk counts when
        # it overlaps at least half of the smaller of (chunk, answer). The symbol is not compared.
        lo, hi = e.lines
        c_lo, c_hi = getattr(r, "start_line", None), getattr(r, "end_line", None)
        if c_lo is None or c_hi is None:
            return False
        overlap = min(hi, c_hi) - max(lo, c_lo) + 1
        return overlap > 0 and overlap * 2 >= min(hi - lo + 1, c_hi - c_lo + 1)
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


def unreachable_labels(questions: list[Question], keys: list[dict]) -> dict[str, str]:
    """Labels no search can satisfy, given what is indexed (`keys` = store.chunk_keys rows).
    A question that can never pass costs recall whatever the ranking does, and it hides in the
    aggregate: the context-only filter made c003 (expects an interface file) impossible."""
    rows = [(k, SimpleNamespace(**k)) for k in keys]
    out: dict[str, str] = {}
    for q in questions:
        hits = [k for k, ns in rows if any(_matches(ns, e, q.repo) for e in q.expected)]
        if not hits:
            out[q.id] = "no indexed chunk matches the label (not indexed, or path/symbol wrong)"
        elif all(_is_context(k) and not _named_in_query(k, q.question) for k in hits):
            out[q.id] = "label only matches context-only chunks (summaries/interfaces) that search hides"
    return out


# Parts of a name that say nothing about what it is, so sharing them with a question is not a leak.
_GENERIC_PARTS = {"async", "get", "set", "task", "with", "from", "into", "run", "build", "create",
                  "json", "data", "service", "base", "http", "item", "items"}


@dataclass
class Leak:
    identifiers: list[str]    # whole names from the answer that appear in the question (a defect)
    shared_words: list[str]   # distinctive words of the answer's names that the question reuses
    ratio: float              # shared / distinctive; 0 = fully paraphrased, 1 = copied the names


def _words(text: str) -> list[str]:
    import re
    return re.findall(r"[a-z0-9]+", text.lower())


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 4 and w.endswith("s") else w


def leak_of(question: str, expected: list[Expected]) -> Leak:
    """How much of the answer's own vocabulary the question reuses. Human questions tend to
    paraphrase; model-written ones copy the code's words and so look better than they are."""
    from codesearch.tokens import split_identifiers

    names: list[str] = []
    for e in expected:
        if e.symbol:
            names += e.symbol.split(".")
        if e.path:
            names.append(Path(e.path).stem)
    q_words = _words(question)
    grams = {"".join(q_words[i:i + n]) for n in (1, 2, 3, 4) for i in range(len(q_words) - n + 1)}
    idents = sorted({n for n in names if len(n) > 4 and n.lower() in grams})

    distinctive: set[str] = set()
    for n in names:
        parts = split_identifiers(n).split() or [n.lower()]
        distinctive |= {_stem(p) for p in parts if len(p) >= 4 and p not in _GENERIC_PARTS}
    q_stems = {_stem(w) for w in q_words}
    shared = sorted(distinctive & q_stems)
    return Leak(idents, shared, len(shared) / len(distinctive) if distinctive else 0.0)


def lint_questions(questions: list[Question], keys: list[dict] | None = None) -> list[str]:
    """Problems worth fixing before trusting a question set. Returns printable lines."""
    problems: list[str] = []
    seen: dict[str, str] = {}
    for q in questions:
        norm = " ".join(_words(q.question))
        if norm in seen:
            problems.append(f"{q.id}: duplicate of {seen[norm]}")
        seen[norm] = q.id
        leak = leak_of(q.question, q.expected)
        if leak.identifiers:
            problems.append(f"{q.id}: question contains the answer's own name(s) {leak.identifiers}")
    if keys is not None:
        for qid, why in unreachable_labels(questions, keys).items():
            problems.append(f"{qid}: unreachable - {why}")
    return problems


def run_eval(
    questions: list[Question],
    limit: int = config.DEFAULT_LIMIT,
    search_fn: Callable[..., list[Result]] = search,
    progress: Callable[[str], None] = lambda s: None,
    use_repo_filter: bool = True,
    chunk_keys: list[dict] | None = None,
) -> Report:
    """use_repo_filter=False ignores each question's repo when searching (every repo is
    searched) but still requires the answer to come from that repo. chunk_keys (optional)
    enables the unreachable-label check."""
    report = Report(limit, use_repo_filter)
    if chunk_keys is not None:
        report.unreachable = unreachable_labels(questions, chunk_keys)
    for i, q in enumerate(questions, 1):
        results = search_fn(q.question, q.repo if use_repo_filter else None, q.language, limit)[:limit]
        report.outcomes.append(Outcome(
            question=q,
            rank=rank_of_first_hit(results, q.expected, q.repo),
            top=[f"{r.repo}:{r.path} :: {r.symbol or '(file)'}" for r in results],
        ))
        progress(f"  [{i}/{len(questions)}] {q.id}")
    return report


def bootstrap_ci(values: list[float], seed: int = 0) -> tuple[float, float]:
    """95% interval for the mean, resampling questions. With ~16 questions it is wide, which
    is the point: a difference smaller than the interval is not evidence."""
    n = len(values)
    if n == 0:
        return (0.0, 0.0)
    rng = random.Random(seed)
    means = sorted(
        sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOTSTRAP_RESAMPLES)
    )
    return (means[int(0.025 * BOOTSTRAP_RESAMPLES)], means[int(0.975 * BOOTSTRAP_RESAMPLES) - 1])


def metrics(outcomes: list[Outcome], limit: int) -> dict:
    n = len(outcomes)
    if n == 0:
        return {"n": 0, "mrr": 0.0, "mrr_ci": [0.0, 0.0], "recall": {}}
    ks = sorted({k for k in KS if k <= limit} | {limit})
    rr = [1 / o.rank if o.rank else 0.0 for o in outcomes]
    return {
        "n": n,
        "mrr": sum(rr) / n,
        "mrr_ci": list(bootstrap_ci(rr)),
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
    if report.unreachable:
        groups["reachable only"] = [o for o in report.outcomes if o.question.id not in report.unreachable]
    return groups


# ---------- output ----------

def format_report(report: Report, show_misses: bool = True) -> str:
    groups = {name: metrics(outs, report.limit) for name, outs in _groups(report).items()}
    ks = list(groups["ALL"]["recall"])

    mode = "each question filtered to its repo" if report.repo_filter else "ALL repos searched (no filter)"
    header = (f"model: {config.EMBEDDING_MODEL} (profile {config.PROFILE})\n"
              f"search mode: {mode}\n\n{'GROUP':<20}{'N':>4}") + "".join(f"{'R@' + str(k):>8}" for k in ks) + f"{'MRR':>8}  MRR 95% CI"
    lines = [header]
    for name, m in groups.items():
        lo, hi = m["mrr_ci"]
        lines.append(
            f"{name:<20}{m['n']:>4}"
            + "".join(f"{m['recall'][k]:>8.2f}" for k in ks)
            + f"{m['mrr']:>8.3f}  [{lo:.2f}-{hi:.2f}]"
        )

    if report.unreachable:
        lines.append(f"\nUNREACHABLE LABELS ({len(report.unreachable)}): these cannot pass whatever the ranking does")
        for qid, why in report.unreachable.items():
            lines.append(f"  {qid}: {why}")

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


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=config.PROJECT_ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:
        return None


def run_metadata(question_files: list[Path] | tuple[Path, ...] = ()) -> dict:
    """What produced a run, so two result files can be compared honestly later: the code
    version, every setting that changes ranking, and which question files (by hash) were used."""
    files = {}
    for p in question_files:
        try:
            files[Path(p).name] = hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12]
        except OSError:
            pass
    return {
        "git_sha": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain")),
        "settings": {
            "context_only_summaries": config.CONTEXT_ONLY_SUMMARIES,
            "context_only_interfaces": config.CONTEXT_ONLY_INTERFACES,
            "ranking_defaults": asdict(Ranking()),
            "rrf_k": config.RRF_K,
            "candidate_multiplier": config.CANDIDATE_MULTIPLIER,
            "snippet_lines": config.SNIPPET_LINES,
            "small_container_lines": config.SMALL_CONTAINER_LINES,
            "max_chunk_lines": config.MAX_CHUNK_LINES,
            "fallback_chunk_lines": config.FALLBACK_CHUNK_LINES,
            "data_dir": str(config.DATA_DIR.name),
        },
        "question_files": files,
    }


def save_report(report: Report, path: Path, label: str = "",
                question_files: list[Path] | tuple[Path, ...] = ()) -> None:
    groups = {name: metrics(outs, report.limit) for name, outs in _groups(report).items()}
    doc = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "label": label,
        "model": config.EMBEDDING_MODEL,
        "profile": config.PROFILE,
        "limit": report.limit,
        "repo_filter": report.repo_filter,
        "run": run_metadata(question_files),
        "unreachable": report.unreachable,
        "metrics": groups,
        "questions": [
            {"id": o.question.id, "question": o.question.question, "type": o.question.type,
             "holdout": o.question.holdout, "repo": o.question.repo,
             "expected": [{k: v for k, v in vars(e).items() if v} for e in o.question.expected],
             "rank": o.rank, "top": o.top}
            for o in report.outcomes
        ],
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(doc, indent=2), encoding="utf-8")


def default_run_path(label: str = "") -> Path:
    """Every eval run is saved under evals/results/runs/ unless told otherwise, so a number
    quoted in a hand-off can always be traced to a file."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in label) or "run"
    return config.RUNS_DIR / f"{stamp}_{config.PROFILE}_{safe}.json"


# ---------- comparing two runs ----------

def load_run(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def compare_runs(a: dict, b: dict, texts: dict[str, str] | None = None) -> str:
    """Question-by-question comparison of two saved runs (B relative to A). On a small set the
    aggregate is noise; what matters is which questions moved and whether the paired
    difference in reciprocal rank is distinguishable from zero."""
    qa = {q["id"]: q for q in a["questions"]}
    qb = {q["id"]: q for q in b["questions"]}
    ids = [i for i in qa if i in qb]
    if not ids:
        return "No question ids in common between the two runs."
    texts = texts or {}

    def rr(q): return 1 / q["rank"] if q["rank"] else 0.0
    def show(q): return str(q["rank"]) if q["rank"] else "-"

    diffs = [rr(qb[i]) - rr(qa[i]) for i in ids]
    wins = [i for i, d in zip(ids, diffs) if d > 0]
    losses = [i for i, d in zip(ids, diffs) if d < 0]
    mean = sum(diffs) / len(diffs)
    lo, hi = bootstrap_ci(diffs)
    r1 = lambda run: sum(1 for i in ids if run[i]["rank"] == 1) / len(ids)
    rk = lambda run, k: sum(1 for i in ids if run[i]["rank"] and run[i]["rank"] <= k) / len(ids)

    lines = [
        f"A: {a.get('label') or '?'} [{a.get('profile')}]   B: {b.get('label') or '?'} [{b.get('profile')}]",
        f"{len(ids)} questions in common" + (f" ({len(qa) - len(ids)} only in A, {len(qb) - len(ids)} only in B)"
                                             if len(qa) != len(ids) or len(qb) != len(ids) else ""),
    ]
    if a.get("repo_filter") != b.get("repo_filter"):
        lines.append("WARNING: the runs differ in repo filtering")
    fa, fb = a.get("run", {}).get("question_files"), b.get("run", {}).get("question_files")
    if fa and fb and fa != fb:
        lines.append("WARNING: the question files changed between the runs")
    lines += [
        "",
        f"MRR  A {sum(rr(qa[i]) for i in ids) / len(ids):.3f} -> B {sum(rr(qb[i]) for i in ids) / len(ids):.3f}"
        f"   delta {mean:+.3f}  95% CI [{lo:+.3f}, {hi:+.3f}]"
        + ("   (indistinguishable from zero)" if lo <= 0 <= hi else ""),
        f"R@1  A {r1(qa):.2f} -> B {r1(qb):.2f}     R@10  A {rk(qa, 10):.2f} -> B {rk(qb, 10):.2f}",
        f"better on {len(wins)}, worse on {len(losses)}, unchanged on {len(ids) - len(wins) - len(losses)}",
    ]
    moved = sorted((i for i, d in zip(ids, diffs) if d), key=lambda i: -abs(rr(qb[i]) - rr(qa[i])))
    if moved:
        lines.append("\nMoved (rank A -> rank B):")
        for i in moved:
            arrow = "better" if i in wins else "WORSE"
            lines.append(f"  {i:<6}{show(qa[i]):>4} -> {show(qb[i]):<4} {arrow:<7}"
                         f"{(texts.get(i) or qb[i].get('question') or '')[:70]}")
    return "\n".join(lines)
