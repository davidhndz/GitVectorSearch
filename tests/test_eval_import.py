import yaml

from codesearch import eval_import as ei
from codesearch.evaluate import Expected, Question, load_questions, run_eval
from codesearch.search import Result

INDEX = [
    ("mes", "MES Post/Clients/AuthClient.cs", "AuthClient.GetTokenAsync"),
    ("mes", "MES Post/Repository/AzureRepository.cs", "AzureRepository.GetJobsAsync"),
    ("mes", "MES Post/Repository/SytelineRepository.cs", "SytelineRepository.GetJobsAsync"),
    ("qms", "Qms/Repository/NcrRepository.cs", "NcrRepository.GetJobsAsync"),
    ("qms", "Qms/Program.cs", ""),
    ("mes", "MES Post/Program.cs", ""),
]
REPOS = {"mes", "qms"}


def row(**kw):
    base = {"contributor": "Sam", "repo": "", "question": "q?", "answer": "", "notes": ""}
    return {**base, **kw}


def run(rows):
    return ei.process_rows(rows, INDEX, REPOS)


# ---- name resolution ----

def test_class_method_resolves_to_exact_symbol():
    [r] = run([row(question="how do we get a token", answer="AuthClient.GetTokenAsync")])
    assert r.entry["expected"] == [{"repo": "mes", "symbol": "AuthClient.GetTokenAsync"}]


def test_bare_method_name_resolves_when_unique():
    [r] = run([row(question="how do we get a token", answer="GetTokenAsync")])
    assert r.entry["expected"] == [{"repo": "mes", "symbol": "AuthClient.GetTokenAsync"}]


def test_file_name_and_partial_path_resolve():
    [a, b] = run([
        row(question="one", answer="AzureRepository.cs"),
        row(question="two", answer="Repository/AzureRepository.cs"),
    ])
    want = [{"repo": "mes", "path": "MES Post/Repository/AzureRepository.cs"}]
    assert a.entry["expected"] == want and b.entry["expected"] == want


def test_repo_column_narrows_the_match():
    [r] = run([row(repo="qms", question="jobs?", answer="GetJobsAsync")])
    assert r.entry["expected"] == [{"repo": "qms", "symbol": "NcrRepository.GetJobsAsync"}]


def test_ambiguous_name_without_repo_is_matched_up_to_the_limit():
    [r] = run([row(question="jobs?", answer="GetJobsAsync")])
    assert len(r.entry["expected"]) == 3            # three repos' methods, all acceptable


def test_too_vague_unknown_and_empty_are_errors():
    many = INDEX + [("mes", f"x/F{i}.cs", f"C{i}.Run") for i in range(5)]
    res = ei.process_rows([row(question="a", answer="Run")], many, REPOS)
    assert "too vague" in res[0].errors[0]

    [unknown, empty, badrepo] = run([
        row(question="b", answer="DoesNotExist"),
        row(question="c", answer=""),
        row(question="d", repo="nope", answer="Program.cs"),
    ])
    assert "not found" in unknown.errors[0] and unknown.entry is None
    assert "empty" in empty.errors[0]
    assert "unknown repo" in badrepo.errors[0]


def test_several_answers_separated_by_semicolon():
    [r] = run([row(question="x", answer="AuthClient.cs; AzureRepository.GetJobsAsync")])
    assert len(r.entry["expected"]) == 2


# ---- rows and warnings ----

def test_example_and_blank_rows_are_skipped():
    res = run([row(contributor="EXAMPLE - delete", question="x", answer="Program.cs"), row(question="")])
    assert res == []


def test_question_that_contains_the_answer_name_warns():
    [r] = run([row(question="where is GetTokenAsync called", answer="AuthClient.GetTokenAsync")])
    assert r.entry and "GetTokenAsync" in r.warnings[0]


def test_holdout_is_deterministic_and_roughly_one_in_five():
    flags = [ei._is_holdout(f"question number {i}") for i in range(200)]
    assert flags == [ei._is_holdout(f"question number {i}") for i in range(200)]
    assert 20 <= sum(flags) <= 60


# ---- writing ----

def test_append_assigns_ids_and_is_idempotent(tmp_path):
    target = tmp_path / "contributed.yaml"
    results = run([row(question="one", answer="AuthClient.cs"), row(question="two", answer="Program.cs", repo="qms")])

    assert ei.append_entries(results, target) == 2
    assert ei.append_entries(results, target) == 0                  # same CSV again: nothing new
    saved = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert [e["id"] for e in saved] == ["c001", "c002"]

    more = run([row(question="three", answer="AuthClient.cs")])
    ei.append_entries(more, target)
    assert [e["id"] for e in yaml.safe_load(target.read_text(encoding="utf-8"))][-1] == "c003"


def test_written_file_loads_as_questions(tmp_path):
    target = tmp_path / "contributed.yaml"
    ei.append_entries(run([row(question="one", repo="qms", answer="NcrRepository.cs")]), target)
    [q] = load_questions(target)
    assert q.repo == "qms" and q.expected == [Expected(path="Qms/Repository/NcrRepository.cs", repo="qms")]


def test_read_csv_handles_excel_bom(tmp_path):
    f = tmp_path / "q.csv"
    f.write_text("contributor,repo,question,answer,notes\nSam,,hello,Program.cs,\n", encoding="utf-8-sig")
    assert ei.read_csv(f)[0]["contributor"] == "Sam"


# ---- cross-repo scoring ----

def _res(repo, path, symbol):
    return Result(repo, path, symbol, "method", "csharp", 1, 2, 0.5, "code")


def test_same_path_in_another_repo_is_not_a_hit():
    q = Question("1", "text", [Expected(path="Program.cs")], repo="qms")
    seen = []

    def fake(text, repo, language, limit):
        seen.append(repo)
        return [_res("mes", "Program.cs", ""), _res("qms", "Program.cs", "")]

    unfiltered = run_eval([q], 5, search_fn=fake, use_repo_filter=False)
    assert unfiltered.outcomes[0].rank == 2 and seen == [None]

    filtered = run_eval([q], 5, search_fn=fake, use_repo_filter=True)
    assert seen[-1] == "qms"
