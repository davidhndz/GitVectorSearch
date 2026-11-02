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
            typer.echo(indexer.index_repo(n, registry))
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
):
    """Search indexed code by meaning and by exact words."""
    registry = _registry()
    try:
        results = search_mod.search(query, repo, language, limit, registry=registry)
    except (UnknownRepoError, RuntimeError, OSError) as e:
        _fail(str(e))

    if not results:
        typer.echo("No results.")
        return
    for r in results:
        typer.echo(f"\n{r.repo}:{r.path}:{r.start_line}-{r.end_line}  {r.symbol or '(file)'}  ({r.score:.4f})")
        typer.echo(textwrap.indent(r.snippet, "    "))


@app.command("eval")
def eval_cmd(
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="One questions YAML. Default: questions.yaml + contributed.yaml."),
    no_repo_filter: bool = typer.Option(False, "--no-repo-filter", help="Search ALL repos for every question (still scored against the expected repo)."),
    limit: int = typer.Option(config.DEFAULT_LIMIT, "--limit", "-n", min=1, max=100, help="Results per question."),
    type_: Optional[str] = typer.Option(None, "--type", help="Only questions of this type."),
    json_out: Optional[Path] = typer.Option(None, "--json", help="Also write results to this JSON file."),
    label: str = typer.Option("", "--label", help="Note stored in the JSON, e.g. 'baseline'."),
    misses: bool = typer.Option(True, "--misses/--no-misses", help="List questions that were not answered."),
):
    """Score retrieval against a question set (recall@k and MRR)."""
    try:
        questions = evaluate.load_questions(file)
    except (evaluate.EvalFileError, OSError, yaml.YAMLError) as e:
        _fail(str(e))
    if type_:
        questions = [q for q in questions if q.type == type_]
    if not questions:
        _fail("No questions to run.")

    try:
        report = evaluate.run_eval(questions, limit, search_fn=search_mod.search,
                                   progress=lambda s: typer.echo(s, err=True),
                                   use_repo_filter=not no_repo_filter)
    except (UnknownRepoError, RuntimeError, OSError) as e:
        _fail(str(e))

    typer.echo(evaluate.format_report(report, show_misses=misses))
    if json_out:
        evaluate.save_report(report, json_out, label)
        typer.echo(f"\nSaved {json_out}")


@app.command("eval-import")
def eval_import_cmd(
    csv_file: Path = typer.Argument(..., help="Filled-in question_template.csv."),
    write: bool = typer.Option(False, "--write", help="Append usable rows to evals/contributed.yaml. Without it, only checks."),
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