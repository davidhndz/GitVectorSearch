import logging
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Optional

import typer
import yaml

from codesearch import config, eval_import, evaluate, indexer, store
from codesearch import search as search_mod
from codesearch.registry import UnknownRepoError, get_repo, load_registry

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Local semantic code search over git repos. Code never leaves your machine.",
)


def _fail(msg: str) -> None:
    typer.echo(f"Error: {msg}", err=True)
    raise typer.Exit(1)


def _registry():
    try:
        return load_registry(config.REGISTRY_PATH)
    except (ValueError, OSError, yaml.YAMLError) as e:
        _fail(str(e))


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="Show detailed logs.")):
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )
    if sys.platform == "win32":   # don't crash on non-ASCII characters in code
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


@app.command("repos")
def repos_cmd():
    """List registered repos with last indexed time, commit and chunk count."""
    registry = _registry()
    if not registry:
        typer.echo("No repos registered. Add one to repos.yaml.")
        return

    metas = {m["repo"]: m for m in store.list_repos_meta()}
    typer.echo(f"{'REPO':<24}{'CHUNKS':>8}  {'COMMIT':<9}  LAST INDEXED")
    for name in sorted(registry):
        m = metas.get(name)
        if m:
            when = m["indexed_at"].replace("T", " ")[:16] + " UTC"
            typer.echo(f"{name:<24}{m['chunk_count']:>8}  {m['commit_sha'][:8]:<9}  {when}")
        else:
            typer.echo(f"{name:<24}{'-':>8}  {'-':<9}  (not indexed)")


@app.command("index")
def index_cmd(
    name: Optional[str] = typer.Argument(None, help="Repo name from repos.yaml."),
    all_: bool = typer.Option(False, "--all", help="Index every registered repo."),
    force: bool = typer.Option(False, "--force", help="Re-chunk and re-embed every file, even unchanged ones."),
):
    """Index (or update) one repo, or every repo with --all."""
    if bool(name) == all_:
        _fail("Give a repo name, or use --all (not both).")

    registry = _registry()
    if all_:
        names = sorted(registry)
        if not names:
            _fail("No repos registered. Add one to repos.yaml.")
    else:
        try:
            get_repo(name, registry)
        except UnknownRepoError as e:
            _fail(str(e))
        names = [name]

    failed = False
    for n in names:
        typer.echo(f"Indexing {n} ...")
        try:
            typer.echo(indexer.index_repo(n, registry, force=force))
        except (store.ModelMismatchError, RuntimeError, OSError, subprocess.CalledProcessError) as e:
            typer.echo(f"Error indexing {n}: {e}", err=True)
            failed = True
    if failed:
        raise typer.Exit(1)


@app.command("search")
def search_cmd(
    query: str = typer.Argument(..., help="What you are looking for, in plain words."),
    repo: Optional[str] = typer.Option(None, "--repo", "-r", help="Only search this repo."),
    language: Optional[str] = typer.Option(None, "--language", "-l", help="Only this language, e.g. csharp."),
    limit: int = typer.Option(config.DEFAULT_LIMIT, "--limit", "-n", min=1, max=100, help="Number of results."),
    context: bool = typer.Option(False, "--context", help="Also show the enclosing class summary."),
    also: list[str] = typer.Option([], "--also", help="A rewording of the question in code words (repeatable)."),
    ident: list[str] = typer.Option([], "--ident", help="A guessed method, class or table name (repeatable)."),
    hyde: str = typer.Option("", "--hyde", help="A short invented snippet of what the answer might look like."),
):
    """Search indexed code by meaning and by exact words."""
    registry = _registry()
    try:
        results = search_mod.search(query, repo, language, limit, alternatives=also,
                                    identifiers=ident, hypothetical_code=hyde, registry=registry)
    except (UnknownRepoError, RuntimeError, OSError) as e:
        _fail(str(e))

    if not results:
        typer.echo("No results.")
        return
    for r in results:
        typer.echo(f"\n{r.repo}:{r.path}:{r.start_line}-{r.end_line}  {r.symbol or '(file)'}  ({r.score:.4f})")
        typer.echo(textwrap.indent(r.snippet, "    "))
        if context and r.context:
            typer.echo(textwrap.indent("[class context]\n" + r.context, "    | "))


@app.command("eval")
def eval_cmd(
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="One questions YAML. Default: questions.yaml + contributed.yaml."),
    no_repo_filter: bool = typer.Option(False, "--no-repo-filter", help="Search ALL repos for every question (still scored against the expected repo)."),
    limit: int = typer.Option(config.DEFAULT_LIMIT, "--limit", "-n", min=1, max=100, help="Results per question."),
    type_: Optional[str] = typer.Option(None, "--type", help="Only questions of this type."),
    json_out: Optional[Path] = typer.Option(None, "--json", help="Write results here instead of evals/results/runs/."),
    label: str = typer.Option("", "--label", help="Note stored in the JSON and the file name, e.g. 'baseline'."),
    misses: bool = typer.Option(True, "--misses/--no-misses", help="List questions that were not answered."),
    save: bool = typer.Option(True, "--save/--no-save", help="Save the run (default: yes, so every number is traceable)."),
):
    """Score retrieval against a question set (recall@k, MRR with 95% intervals)."""
    try:
        questions = evaluate.load_questions(file)
    except (evaluate.EvalFileError, OSError, yaml.YAMLError) as e:
        _fail(str(e))
    if type_:
        questions = [q for q in questions if q.type == type_]
    if not questions:
        _fail("No questions to run.")

    try:
        keys = store.chunk_keys(store.open_table())
        report = evaluate.run_eval(questions, limit, search_fn=search_mod.search,
                                   progress=lambda s: typer.echo(s, err=True),
                                   use_repo_filter=not no_repo_filter, chunk_keys=keys)
    except (UnknownRepoError, RuntimeError, OSError) as e:
        _fail(str(e))

    typer.echo(evaluate.format_report(report, show_misses=misses))
    if json_out or save:
        out = json_out or evaluate.default_run_path(label)
        files = [file] if file else evaluate.default_question_files()
        evaluate.save_report(report, out, label, files)
        typer.echo(f"\nSaved {out}")


@app.command("eval-lint")
def eval_lint_cmd(
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="One questions YAML. Default: questions.yaml + contributed.yaml."),
    verbose: bool = typer.Option(False, "--verbose", "-V", help="Also show how much answer vocabulary each question reuses."),
):
    """Check a question set: answer names leaked into questions, duplicates, labels no search can hit."""
    try:
        questions = evaluate.load_questions(file)
        keys = store.chunk_keys(store.open_table())
    except (evaluate.EvalFileError, OSError, RuntimeError, yaml.YAMLError) as e:
        _fail(str(e))

    leaks = [(q, evaluate.leak_of(q.question, q.expected)) for q in questions]
    mean = sum(l.ratio for _, l in leaks) / len(leaks)
    typer.echo(f"{len(questions)} questions; answer-vocabulary reuse averages {mean:.0%} "
               f"(0% = fully paraphrased, 100% = copied the names)")
    if verbose:
        for q, l in sorted(leaks, key=lambda t: -t[1].ratio):
            typer.echo(f"  {q.id:<6}{l.ratio:>5.0%}  {', '.join(l.shared_words) or '-':<40} {q.question[:60]}")
    problems = evaluate.lint_questions(questions, keys)
    for p in problems:
        typer.echo(f"  PROBLEM {p}")
    typer.echo("No problems found." if not problems else f"\n{len(problems)} problem(s).")
    if problems:
        raise typer.Exit(1)


@app.command("eval-diff")
def eval_diff_cmd(
    a: Path = typer.Argument(..., help="Earlier run JSON (the reference)."),
    b: Path = typer.Argument(..., help="Later run JSON."),
):
    """Compare two saved runs question by question, with a paired confidence interval."""
    try:
        run_a, run_b = evaluate.load_run(a), evaluate.load_run(b)
    except (OSError, ValueError) as e:
        _fail(str(e))
    try:
        texts = {q.id: q.question for q in evaluate.load_questions()}
    except (evaluate.EvalFileError, OSError, yaml.YAMLError):
        texts = {}
    typer.echo(evaluate.compare_runs(run_a, run_b, texts))


@app.command("eval-import")
def eval_import_cmd(
    csv_file: Path = typer.Argument(..., help="Filled-in question_template.csv."),
    write: bool = typer.Option(False, "--write", help="Append usable rows to evals/questions/contributed.yaml. Without it, only checks."),
):
    """Check a colleague's question CSV against the index and (with --write) add it to the eval set."""
    try:
        registry = load_registry(config.REGISTRY_PATH)
        rows = eval_import.read_csv(csv_file)
        results = eval_import.process_rows(rows, eval_import.index_rows(), set(registry))
    except (ValueError, OSError, RuntimeError, yaml.YAMLError) as e:
        _fail(str(e))

    typer.echo(eval_import.format_results(results))
    if write:
        added = eval_import.append_entries(results)
        typer.echo(f"\nAdded {added} question(s) to {config.EVAL_CONTRIBUTED_PATH}")
    elif any(r.entry for r in results):
        typer.echo("\nNothing written. Re-run with --write to add the usable rows.")


if __name__ == "__main__":
    app()