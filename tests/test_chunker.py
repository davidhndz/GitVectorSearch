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


# ---------- Python ----------

PY_SMALL = '''"""Module doc."""
import os

CONST = 1


# adds two numbers
def top(a, b):
    """Add."""
    def inner():
        return 1
    return a + b + inner()


@decorate
async def fetch(url):
    return url


class Small:
    def go(self):
        return 1


if __name__ == "__main__":
    top(1, 2)
'''


def py_big() -> str:
    attrs = "\n".join(f"    attr{i} = {i}" for i in range(60))
    return f'''class Big(Base):
    """Big class."""
{attrs}

    @property
    def name(self):
        return 1

    async def fetch(self, url):
        """Fetch."""
        return url

    class Inner:
        pass
'''


def test_python_functions_classes_and_module_code():
    chunks = chunk_file("r", "pkg/mod.py", PY_SMALL)
    by = {(c.kind, c.symbol): c for c in chunks}
    assert {k for k in by if k[0] != "module"} == {
        ("function", "top"), ("function", "fetch"), ("class", "Small")}    # nested inner() is not a chunk
    assert all(c.language == "python" for c in chunks)
    assert "# adds two numbers" in by[("function", "top")].code           # comment above stays
    assert by[("function", "fetch")].code.startswith("@decorate")          # decorator stays
    modules = [c.code for c in chunks if c.kind == "module"]
    assert len(modules) == 2 and all(c.symbol == "mod" for c in chunks if c.kind == "module")
    assert '"""Module doc."""' in modules[0] and "CONST = 1" in modules[0]
    assert "# adds two numbers" not in modules[0]                          # not duplicated
    assert '__name__ == "__main__"' in modules[1]


def test_python_line_numbers_are_correct():
    lines = PY_SMALL.split("\n")
    fetch = next(c for c in chunk_file("r", "m.py", PY_SMALL) if c.symbol == "fetch")
    assert lines[fetch.start_line - 1] == "@decorate" and lines[fetch.end_line - 1].strip() == "return url"


def test_python_big_class_is_split_into_methods_with_a_summary():
    chunks = chunk_file("r", "big.py", py_big())
    methods = {c.symbol: c for c in chunks if c.kind == "method"}
    assert set(methods) == {"Big.name", "Big.fetch"}
    assert methods["Big.name"].code.lstrip().startswith("@property")      # decorator stays with the method
    summary = next(c for c in chunks if c.kind == "class_summary")
    assert summary.symbol == "Big" and "class Big(Base):" in summary.code
    assert "@property\n    def name(self): ..." in summary.code
    assert "async def fetch(self, url): ..." in summary.code
    assert "Big class." in summary.code and "attr59 = 59" in summary.code
    assert "{" not in summary.code and "// nested class: Inner" in summary.code


def test_python_import_only_files_use_the_line_fallback_and_empty_files_make_nothing():
    [only] = chunk_file("r", "pkg/__init__.py", "from .a import b\nfrom .c import d\n")   # re-export lists are worth keeping
    assert only.kind == "file" and "from .a import b" in only.code
    assert not any(c.kind == "module" for c in chunk_file("r", "m.py", "import os\n\n\ndef f():\n    return 1\n"))
    assert chunk_file("r", "__init__.py", "") == []


def test_garbage_python_does_not_crash():
    assert chunk_file("r", "a.py", "def (((:\n  class\n")

# ---------- embedded-text context line ----------

def test_embed_text_has_a_context_line_only_when_the_chunk_has_one():
    from codesearch.embed import build_embed_text
    c = chunk_file("r", "a.cs", SMALL)[0]
    assert c.context == ""
    assert build_embed_text(c) == f"repo: r\npath: a.cs\nsymbol: Small\nlanguage: csharp\n\n{c.code}"
    c.context = "defines: X"
    assert "language: csharp\ncontext: defines: X\n\n" in build_embed_text(c)


# ---------- Python definitions inside top-level if/try blocks ----------

PY_HIDDEN = '''import sys

try:
    from fast import encode
except ImportError:
    def encode(x):
        """Slow path."""
        return str(x)

if sys.platform == "win32":
    def rename(a, b):
        return win_rename(a, b)
else:
    def rename(a, b):
        return unix_rename(a, b)

    class Helper:
        def go(self):
            return 1

if __name__ == "__main__":
    def _main():
        return encode(1)
    _main()
'''


def test_python_defs_inside_try_and_if_blocks_are_their_own_chunks():
    chunks = chunk_file("r", "pkg/compat.py", PY_HIDDEN)
    defs = [(c.kind, c.symbol, c.code.lstrip().split("\n")[0]) for c in chunks if c.kind != "module"]
    assert ("function", "encode", "def encode(x):") in defs
    assert [d for d in defs if d[1] == "rename"] == [("function", "rename", "def rename(a, b):")] * 2   # same symbol twice, one per branch
    assert any(d[1] == "Helper" for d in defs) and any(d[1] == "_main" for d in defs)
    by_start = {c.start_line: c for c in chunks}
    assert all(c.start_line == by_start[c.start_line].start_line for c in chunks)         # ids (path + start line) stay unique
    assert len({c.start_line for c in chunks}) == len(chunks)


def test_python_module_chunks_do_not_repeat_the_definitions_cut_out_of_them():
    chunks = chunk_file("r", "pkg/compat.py", PY_HIDDEN)
    mods = [c for c in chunks if c.kind == "module"]
    for m in mods:
        assert "def encode" not in m.code and "def rename" not in m.code and "def _main" not in m.code
    glue = " ".join(m.code for m in mods)
    assert "_main()" in glue                       # code that is not a definition stays reachable
    # headers that only held a definition ("else:", "except ImportError:") produce no chunk of their own
    assert all(m.code.strip() not in ("else:", "except ImportError:", "try:") for m in mods)


def test_csharp_is_untouched_by_python_block_walking():
    assert [c.symbol for c in chunk_file("r", "a.cs", SMALL)] == ["Small"]


# ---------- long Python functions keep their signature in the embedded text ----------

def _long_py() -> str:
    body = "".join(f"    x{i} = {i}\n" for i in range(700))
    return "@decorate\ndef big(a, b=2,\n        c=3):\n    \"\"\"Doc.\"\"\"\n" + body + "    return a\n"


def test_long_python_function_continuation_windows_carry_the_signature():
    from codesearch.embed import build_embed_text
    parts = [c for c in chunk_file("r", "big.py", _long_py()) if c.symbol == "big" and c.kind == "function"]
    assert len(parts) >= 3
    assert parts[0].context == ""                                    # first window has the def line itself
    assert all(p.context == "continues def big(a, b=2, c=3):" for p in parts[1:])
    assert "def big" not in parts[1].code                            # displayed code is exactly the file's lines
    assert "context: continues def big(a, b=2, c=3):" in build_embed_text(parts[1])
    lines = _long_py().split("\n")
    assert parts[1].code == "\n".join(lines[parts[1].start_line - 1 : parts[1].end_line])


def test_short_python_functions_and_csharp_have_no_continuation_context():
    assert all(c.context == "" for c in chunk_file("r", "a.py", "def f(a):\n    return a\n") if c.kind == "function")
    assert all(c.context == "" for c in chunk_file("r", "a.cs", SMALL))


# ---------- oversized chunks: module blocks and function parts ----------

from codesearch import chunker  # noqa: E402


def _constants_module(n: int = 60) -> str:
    out = []
    for i in range(n):
        if i % 6 == 0:
            out.append(f"# group {i // 6}: settings that belong together")
        out.append(f"SETTING_{i} = int(os.getenv('SETTING_{i}', '{i}'))   # what setting {i} does")
        if i % 6 == 5:
            out.append("")
    return "import os\n\n" + "\n".join(out) + "\n"


def test_big_module_is_cut_into_blocks_at_blank_lines_and_comments():
    text = _constants_module()
    mods = [c for c in chunk_file("r", "cfg.py", text) if c.kind == "module"]
    assert len(mods) >= 3
    assert all(m.symbol == "cfg" for m in mods)
    assert all(len(m.code) < 3 * chunker.BLOCK_TARGET_CHARS for m in mods)
    assert all(m.code.lstrip().startswith(("SETTING_", "#", "import")) for m in mods)      # never starts mid-statement
    rows = text.split("\n")
    for m in mods:
        assert m.code == "\n".join(rows[m.start_line - 1 : m.end_line])                   # displayed code is the file's lines
    assert all(a.end_line < b.start_line for a, b in zip(mods, mods[1:]))                  # no overlap
    covered = "\n".join(m.code for m in mods)
    assert all(f"SETTING_{i} =" in covered for i in range(60))                             # nothing lost


def test_small_module_stays_one_chunk():
    mods = [c for c in chunk_file("r", "cfg.py", _constants_module(8)) if c.kind == "module"]
    assert len(mods) == 1


def test_module_block_splitting_switch(monkeypatch):
    monkeypatch.setattr(chunker, "SPLIT_MODULES", False)
    assert len([c for c in chunk_file("r", "cfg.py", _constants_module()) if c.kind == "module"]) == 1


def _long_fn_with_steps() -> str:
    steps = "".join(f"    # step {i}: combine the readings gathered for this stage\n    value_{i} = compute({i})\n    total += value_{i}\n\n" for i in range(60))
    return "def pipeline(a, b):\n    total = 0\n\n" + steps + "    return total\n"


def test_very_long_function_keeps_its_chunk_and_gets_parts_with_the_signature():
    text = _long_fn_with_steps()
    chunks = chunk_file("r", "p.py", text)
    whole = [c for c in chunks if c.symbol == "pipeline" and c.kind == "function"]
    parts = [c for c in chunks if c.symbol == "pipeline" and c.kind == "function_part"]
    assert len(whole) == 1 and whole[0].context == ""
    assert len(parts) >= 3
    assert parts[0].context == "" and all(p.context == "continues def pipeline(a, b):" for p in parts[1:])
    rows = text.split("\n")
    for p in parts:
        assert p.code == "\n".join(rows[p.start_line - 1 : p.end_line])
        assert whole[0].start_line <= p.start_line and p.end_line <= whole[0].end_line


def test_short_function_has_no_parts_and_parts_switch(monkeypatch):
    assert not [c for c in chunk_file("r", "s.py", "def small():\n    return 1\n") if c.kind.endswith("_part")]
    monkeypatch.setattr(chunker, "SPLIT_FUNCTIONS", False)
    assert not [c for c in chunk_file("r", "p.py", _long_fn_with_steps()) if c.kind.endswith("_part")]


def test_javascript_long_function_gets_parts_and_csharp_does_not():
    js = "function run() {\n" + "".join(f"  // step {i}\n  doThing({i});\n  more({i});\n\n" for i in range(160)) + "}\n"
    assert [c for c in chunk_file("r", "a.js", js) if c.kind == "function_part"]
    cs = "class A {\n  void Run() {\n" + "".join(f"    // step {i}\n    DoThing({i});\n\n" for i in range(200)) + "  }\n}\n"
    assert not [c for c in chunk_file("r", "A.cs", cs) if c.kind.endswith("_part")]
