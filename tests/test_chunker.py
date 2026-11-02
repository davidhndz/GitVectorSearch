from codesearch.chunker import chunk_file

SMALL = """namespace Demo;

public class Small
{
    public int Add(int a, int b) { return a + b; }
}
"""


def big() -> str:
    fields = "\n".join(f"    private int f{i};" for i in range(60))
    return f"""namespace Demo
{{
    public class Big
    {{
{fields}

        /// <summary>Creates.</summary>
        public int Create(string name)
        {{
            return name.Length;
        }}

        public void Cancel(int id)
        {{
        }}
    }}
}}
"""


def test_small_class_is_one_chunk():
    chunks = chunk_file("r", "a.cs", SMALL)
    assert len(chunks) == 1
    assert chunks[0].symbol == "Small" and chunks[0].kind == "class"


def test_big_class_is_split_into_methods():
    chunks = chunk_file("r", "a.cs", big())
    methods = {c.symbol: c for c in chunks if c.kind == "method"}
    assert set(methods) == {"Big.Create", "Big.Cancel"}
    assert "/// <summary>Creates.</summary>" in methods["Big.Create"].code
    assert methods["Big.Create"].language == "csharp"

    summary = [c for c in chunks if c.kind == "class_summary"]
    assert len(summary) == 1
    assert "{ ... }" in summary[0].code and "f59" in summary[0].code


def test_line_numbers_are_correct():
    lines = big().split("\n")
    create = next(c for c in chunk_file("r", "a.cs", big()) if c.symbol == "Big.Create")
    assert "/// <summary>" in lines[create.start_line - 1]
    assert lines[create.end_line - 1].strip() == "}"


def test_markdown_uses_fallback():
    chunks = chunk_file("r", "README.md", "# hi\n" * 100)
    assert len(chunks) > 1
    assert chunks[0].language == "markdown" and chunks[0].kind == "file"


def test_garbage_cs_does_not_crash():
    assert chunk_file("r", "a.cs", "this is {{{ not c# ((")