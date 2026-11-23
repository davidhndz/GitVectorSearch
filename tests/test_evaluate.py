import pytest

from codesearch import config, evaluate
from codesearch.evaluate import EvalFileError, Expected, Question, load_questions, run_eval
from codesearch.search import Result


def res(path, symbol=""):
    return Result("r", path, symbol, "method", "csharp", 1, 2, 0.5, "code")


def q(qid, expected, **kw):
    return Question(qid, "text", expected, **kw)


def fake_search(by_question):
    return lambda text, repo, language, limit: by_question[text]


# ---- loading ----

def test_load_questions_reads_fields(tmp_path):
    f = tmp_path / "q.yaml"
    f.write_text(
        "- id: a\n  question: hi\n  type: identifier\n  holdout: true\n"
        "  expected:\n    - symbol: X.Y\n    - path: a/b.cs\n",
        encoding="utf-8",
    )
    [one] = load_questions(f)
    assert one.type == "identifier" and one.holdout
    assert one.expected == [Expected(None, "X.Y"), Expected("a/b.cs", None)]


@pytest.mark.parametrize("body", [
    "- id: a\n  question: hi\n  expected: []\n",
    "- id: a\n  question: hi\n  expected:\n    - {}\n",
    "- id: a\n  question: ''\n  expected:\n    - path: x\n",
    "- {id: a, question: h, expected: [{path: x}]}\n- {id: a, question: h, expected: [{path: x}]}\n",
])
def test_bad_files_are_rejected(tmp_path, body):
    f = tmp_path / "q.yaml"
    f.write_text(body, encoding="utf-8")
    with pytest.raises(EvalFileError):
        load_questions(f)


def test_shipped_questions_file_is_valid():
    assert len(load_questions()) >= 20


# ---- scoring ----

def test_rank_is_position_of_first_hit():
    results = [res("a.cs"), res("b.cs", "B.M"), res("c.cs", "C.M")]
    assert evaluate.rank_of_first_hit(results, [Expected(symbol="C.M"), Expected(symbol="B.M")]) == 2
    assert evaluate.rank_of_first_hit(results, [Expected(symbol="Z.Z")]) is None


def test_path_match_ignores_case_and_backslashes():
    assert evaluate.rank_of_first_hit([res("Dir/A.cs")], [Expected(path="dir\\a.cs")]) == 1


def test_path_and_symbol_must_both_match():
    results = [res("a.cs", "Other.M"), res("b.cs", "X.M")]
    assert evaluate.rank_of_first_hit(results, [Expected("a.cs", "X.M")]) is None
    assert evaluate.rank_of_first_hit(results, [Expected("b.cs", "X.M")]) == 2


def test_run_eval_metrics():
    qs = [
        Question("1", "one", [Expected(symbol="A")]),
        Question("2", "two", [Expected(symbol="B")], type="identifier", holdout=True),
        Question("3", "three", [Expected(symbol="C")]),
    ]
    search_fn = fake_search({
        "one": [res("x", "A")],                       # rank 1
        "two": [res("x", "n"), res("x", "B")],        # rank 2
        "three": [res("x", "n")],                     # miss
    })
    report = run_eval(qs, limit=5, search_fn=search_fn)
    m = evaluate.metrics(report.outcomes, 5)

    assert [o.rank for o in report.outcomes] == [1, 2, None]
    assert m["recall"][1] == pytest.approx(1 / 3)
    assert m["recall"][3] == pytest.approx(2 / 3)
    assert m["mrr"] == pytest.approx((1 + 0.5) / 3)


def test_results_beyond_limit_do_not_count():
    report = run_eval([q("1", [Expected(symbol="A")])], limit=2,
                      search_fn=fake_search({"text": [res("x"), res("x"), res("x", "A")]}))
    assert report.outcomes[0].rank is None


def test_report_lists_misses_and_groups():
    qs = [q("1", [Expected(symbol="A")]), q("2", [Expected(symbol="B")], holdout=True)]
    report = run_eval(qs, limit=3, search_fn=fake_search({"text": [res("x", "A")]}))
    text = evaluate.format_report(report)
    assert "holdout set" in text and "tuning set" in text
    assert "MISSES (1)" in text and "expected: B" in text


def test_save_report_writes_json(tmp_path):
    report = run_eval([q("1", [Expected(symbol="A")])], limit=3,
                      search_fn=fake_search({"text": [res("x", "A")]}))
    out = tmp_path / "sub" / "r.json"
    evaluate.save_report(report, out, "baseline")
    assert '"label": "baseline"' in out.read_text(encoding="utf-8")


# ---- reachability, intervals, saved runs, comparison ----

def key(repo, path, symbol, kind="method"):
    return {"repo": repo, "path": path, "symbol": symbol, "kind": kind}


def test_label_on_a_hidden_interface_is_unreachable():
    keys = [key("r", "Contracts/IRepo.cs", "IRepo", "interface"), key("r", "Repo.cs", "Repo.Run")]
    qs = [
        Question("c003", "where is the contract for the repo?", [Expected(path="Contracts/IRepo.cs")], repo="r"),
        Question("ok", "run it", [Expected(symbol="Repo.Run")], repo="r"),
        Question("gone", "nope", [Expected(symbol="Missing.Thing")], repo="r"),
    ]
    out = evaluate.unreachable_labels(qs, keys)
    assert set(out) == {"c003", "gone"}
    assert "context-only" in out["c003"] and "no indexed chunk" in out["gone"]


def test_naming_the_interface_makes_it_reachable():
    keys = [key("r", "Contracts/IRepo.cs", "IRepo", "interface")]
    qs = [Question("a", "show me IRepo", [Expected(path="Contracts/IRepo.cs")], repo="r")]
    assert evaluate.unreachable_labels(qs, keys) == {}


def test_report_flags_unreachable_and_adds_reachable_group():
    qs = [q("1", [Expected(symbol="A")]), q("2", [Expected(symbol="B")])]
    report = run_eval(qs, limit=3, search_fn=fake_search({"text": [res("x", "A")]}),
                      chunk_keys=[key("r", "x", "A")])
    text = evaluate.format_report(report)
    assert "UNREACHABLE LABELS (1)" in text and "reachable only" in text


def test_bootstrap_interval_is_wide_for_few_questions_and_tight_when_all_equal():
    lo, hi = evaluate.bootstrap_ci([1.0, 0.0, 1.0, 0.0])
    assert lo < 0.5 < hi and hi - lo > 0.4
    assert evaluate.bootstrap_ci([0.5] * 10) == (0.5, 0.5)


def test_metrics_include_interval_and_r20():
    report = run_eval([q("1", [Expected(symbol="A")])], limit=20,
                      search_fn=fake_search({"text": [res("x", "A")]}))
    m = evaluate.metrics(report.outcomes, 20)
    assert 20 in m["recall"] and len(m["mrr_ci"]) == 2


def test_saved_run_records_question_text_and_run_metadata(tmp_path):
    report = run_eval([q("1", [Expected(symbol="A")])], limit=3,
                      search_fn=fake_search({"text": [res("x", "A")]}))
    qfile = tmp_path / "qs.yaml"
    qfile.write_text("- id: x\n", encoding="utf-8")
    out = tmp_path / "r.json"
    evaluate.save_report(report, out, "lbl", [qfile])
    doc = evaluate.load_run(out)
    assert doc["questions"][0]["question"] == "text"
    assert doc["questions"][0]["expected"] == [{"symbol": "A"}]
    assert "qs.yaml" in doc["run"]["question_files"]
    assert "context_only_summaries" in doc["run"]["settings"]


def test_default_run_path_is_under_runs_dir_and_sanitised():
    p = evaluate.default_run_path("my label/1")
    assert p.parent == config.RUNS_DIR and p.name.endswith("_my-label-1.json")


def _run(label, ranks):
    return {"label": label, "profile": "p", "repo_filter": True,
            "questions": [{"id": f"q{i}", "question": f"question {i}", "rank": r} for i, r in enumerate(ranks)]}


def test_compare_runs_reports_moves_and_noise():
    text = evaluate.compare_runs(_run("a", [1, None, 5, 2]), _run("b", [1, 3, 2, None]))
    assert "better on 2, worse on 1, unchanged on 1" in text
    assert "q3" in text and "WORSE" in text
    assert "indistinguishable from zero" in text      # 4 questions can never be significant here


def test_compare_runs_without_common_questions():
    a, b = _run("a", [1]), _run("b", [1])
    b["questions"][0]["id"] = "other"
    assert "No question ids in common" in evaluate.compare_runs(a, b)


# ---- lint ----

def test_leak_detects_the_answers_own_name_even_when_spaced_out():
    exp = [Expected(symbol="AzureRepository.GetStationsAsync")]
    assert evaluate.leak_of("how does GetStationsAsync work", exp).identifiers == ["GetStationsAsync"]
    assert evaluate.leak_of("what is get stations async", exp).identifiers == ["GetStationsAsync"]
    assert evaluate.leak_of("which query returns the work-center translation", exp).identifiers == []


def test_leak_ratio_measures_shared_vocabulary():
    exp = [Expected(symbol="Repo.InsertLogAsync")]
    copied = evaluate.leak_of("where do we insert a log row", exp)
    paraphrased = evaluate.leak_of("where do we write an audit trail entry", exp)
    assert "insert" in copied.shared_words and copied.ratio > 0
    assert paraphrased.ratio == 0.0


def test_lint_flags_duplicates_leaks_and_unreachable():
    qs = [
        Question("a", "How do we run it?", [Expected(symbol="Repo.Run")], repo="r"),
        Question("b", "how do we run it", [Expected(symbol="Repo.Run")], repo="r"),
        Question("c", "explain ProcessEverything", [Expected(symbol="Repo.ProcessEverything")], repo="r"),
        Question("d", "where is the contract", [Expected(path="IRepo.cs")], repo="r"),
    ]
    keys = [key("r", "Repo.cs", "Repo.Run"), key("r", "Repo.cs", "Repo.ProcessEverything"),
            key("r", "IRepo.cs", "IRepo", "interface")]
    text = "\n".join(evaluate.lint_questions(qs, keys))
    assert "b: duplicate of a" in text
    assert "c: question contains" in text
    assert "d: unreachable" in text


# ---- line-range labels (chunker-independent) ----

def span(path, lo, hi, symbol=""):
    return Result("r", path, symbol, "function", "javascript", lo, hi, 0.5, "code")


def test_lines_label_matches_any_overlapping_chunk_shape():
    e = Expected("a.js", None, None, (10, 29))                 # a 20-line function
    assert evaluate._matches(span("a.js", 1, 60), e, "r")      # a 60-line window that holds it
    assert evaluate._matches(span("a.js", 10, 29, "f"), e, "r")   # its own chunk, whatever the symbol
    assert evaluate._matches(span("A.JS", 5, 40), e, "r")      # path is case-insensitive


def test_lines_label_rejects_a_chunk_that_only_touches_the_answer():
    e = Expected("a.js", None, None, (10, 49))                 # 40 lines
    assert not evaluate._matches(span("a.js", 40, 99), e, "r")     # 10 shared rows < half of 40
    assert not evaluate._matches(span("b.js", 10, 49), e, "r")     # other file
    assert not evaluate._matches(span("a.js", 60, 90), e, "r")     # no overlap


def test_lines_label_is_loaded_from_yaml_and_ignores_symbol(tmp_path):
    f = tmp_path / "q.yaml"
    f.write_text("- id: a\n  question: hi\n  expected:\n    - {path: a.js, symbol: whatever, lines: [3, 9]}\n",
                 encoding="utf-8")
    [one] = load_questions(f)
    assert one.expected[0].lines == (3, 9)
    assert evaluate._matches(span("a.js", 1, 12, "other"), one.expected[0], None)
