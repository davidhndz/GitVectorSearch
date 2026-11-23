import pytest

from codesearch import search as search_mod
from codesearch.chunker import chunk_file
from codesearch.files import _looks_minified


def by_symbol(chunks):
    return {c.symbol: c for c in chunks if not c.kind.endswith("_summary")}


def kinds(chunks):
    return {c.symbol: c.kind for c in chunks}


def test_arrow_function_bound_to_a_const_is_a_named_chunk():
    src = "import x from 'x';\n\nexport const useThing = (id) => {\n  return id + 1;\n};\n\nconst helper = function () { return 2; };\n"
    chunks = chunk_file("r", "src/use-thing.ts", src)
    assert kinds(chunks) == {"useThing": "function", "helper": "function"}
    assert chunks[0].code.startswith("export const useThing")       # the `export` stays with it
    assert (chunks[0].start_line, chunks[0].end_line) == (3, 5)


def test_wrapper_calls_with_a_callback_count_as_functions():
    src = "export const Card = memo(() => <div/>);\nexport const Field = forwardRef((p, ref) => {\n  return null;\n});\n"
    assert kinds(chunk_file("r", "Card.tsx", src)) == {"Card": "function", "Field": "function"}


def test_plain_constants_are_module_code_not_functions():
    src = "export const LIMIT = 10;\nexport const routes = [{ path: '/' }];\n\nfunction f() { return LIMIT; }\n"
    chunks = chunk_file("r", "src/config.ts", src)
    assert kinds(chunks) == {"config": "module", "f": "function"}
    assert "LIMIT = 10" in by_symbol(chunks)["config"].code


def test_member_assignment_function_is_named_after_its_target():
    src = ("var app = exports = module.exports = {};\n\n"
           "app.use = function use(fn) {\n  return fn;\n};\n\n"
           "Foo.prototype.bar = function () {\n  return 1;\n};\n")
    names = {c.symbol for c in chunk_file("r", "lib/application.js", src) if c.kind == "function"}
    assert names == {"app.use", "Foo.bar"}


def test_requires_and_re_exports_alone_make_no_module_chunk():
    src = "'use strict';\n\nvar a = require('a');\nconst { b } = require('b');\n\nfunction f() {}\n\nmodule.exports = f;\n"
    assert kinds(chunk_file("r", "lib/f.js", src)) == {"f": "function"}
    barrel = "export * from './a';\nexport { b } from './b';\n"
    chunks = chunk_file("r", "src/index.ts", barrel)        # nothing structural: line-window fallback
    assert [c.kind for c in chunks] == ["file"]


def test_jsdoc_stays_with_the_definition_but_a_license_banner_does_not():
    src = "/*! license */\n/**\n * Adds.\n */\nfunction add(a, b) { return a + b; }\n\n/** one line */\nconst sub = (a, b) => a - b;\n"
    chunks = by_symbol(chunk_file("r", "m.js", src))
    assert chunks["add"].code.startswith("/**") and chunks["add"].start_line == 2
    assert chunks["sub"].code.startswith("/** one line */")


def test_decorated_class_and_method_keep_their_decorators():
    src = ("@Component({ selector: 'x' })\nexport class Foo {\n  @Input() name = '';\n  handle = () => {\n    return 1;\n  };\n"
           "  @HostListener('click')\n  onClick(e) {\n    return e;\n  }\n}\n")
    chunks = chunk_file("r", "foo.ts", src)
    k = kinds(chunks)
    assert k == {"Foo": "class"}                      # small class: one chunk, decorators included
    assert chunks[0].code.startswith("@Component")
    big = src.replace("  handle", "  // pad\n" * 70 + "  handle")
    chunks = by_symbol(chunk_file("r", "foo.ts", big))
    assert chunks["Foo.onClick"].code.lstrip().startswith("@HostListener")
    assert chunks["Foo.handle"].kind == "method"      # class field holding an arrow function


def test_class_summary_shows_arrow_fields_as_signatures_not_bodies():
    pad = "  // pad\n" * 70
    src = f"class A {{\n{pad}  handle = (x) => {{\n    secretBody();\n  }};\n  run() {{ return 1; }}\n}}\n"
    summary = next(c for c in chunk_file("r", "a.ts", src) if c.kind == "class_summary")
    assert "handle = (x) =>" in summary.code and "secretBody" not in summary.code


def test_ts_types_are_searchable_kinds_and_namespaces_are_walked():
    src = ("export interface User { id: number }\nexport type Id = string;\nexport enum Role { A }\n"
           "declare module 'x' {\n  export interface Inner { a: string }\n}\nnamespace N {\n  export function g() { return 1; }\n}\n")
    k = kinds(chunk_file("r", "types.ts", src))
    assert k["User"] == "type" and k["Id"] == "type" and k["Role"] == "enum"
    assert k["Inner"] == "type" and k["g"] == "function"


def test_default_exports_without_a_name_use_the_file_name():
    chunks = chunk_file("r", "pages/home.tsx", "export default function () {\n  return null;\n}\n")
    assert [(c.symbol, c.kind) for c in chunks] == [("home", "function")]
    arrow = chunk_file("r", "pages/api/hello.ts", "export default async (req, res) => {\n  res.json({});\n};\n")
    assert [(c.symbol, c.kind) for c in arrow] == [("hello", "function")]
    obj = chunk_file("r", "config.js", "export default {\n  name: 'x',\n};\n")      # an object is module code
    assert [(c.symbol, c.kind) for c in obj] == [("config", "module")]


def test_tsx_and_jsx_parse():
    assert kinds(chunk_file("r", "A.tsx", "export function A(): JSX.Element {\n  return <div>{1}</div>;\n}\n")) == {"A": "function"}
    assert kinds(chunk_file("r", "B.jsx", "export const B = () => <p/>;\n")) == {"B": "function"}


def test_long_function_windows_carry_the_signature_in_the_embedded_context():
    body = "  doIt();\n" * 400
    chunks = chunk_file("r", "big.js", f"const big = (a, b) => {{\n{body}}};\n")
    assert len(chunks) > 1 and chunks[0].context == "" and chunks[1].context.startswith("continues const big = (a, b) =>")


@pytest.mark.parametrize("path,expected", [
    ("src/app/user.service.spec.ts", True), ("src/button.test.tsx", True), ("cypress/e2e/login.cy.ts", True),
    ("src/__mocks__/zustand.ts", True), ("src/app/user.service.ts", False), ("src/contest.ts", False),
])
def test_js_test_paths(path, expected):
    assert search_mod._is_test_path(path) is expected


def test_minified_bundles_are_detected(tmp_path):
    (tmp_path / "bundle.js").write_text("var a=1;" * 400, encoding="utf-8")
    (tmp_path / "ok.js").write_text("function f() {}\n" * 50, encoding="utf-8")
    assert _looks_minified(tmp_path / "bundle.js") and not _looks_minified(tmp_path / "ok.js")
