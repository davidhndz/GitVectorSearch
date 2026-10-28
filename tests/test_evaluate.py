import pytest

from codesearch import evaluate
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
