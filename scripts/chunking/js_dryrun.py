"""Dry run for JS/TS: chunk every JS/TS file of the given repos with a BASELINE config (built here,
nothing in src/ is changed) and report what the chunker does and what it leaves out.

    python scripts/chunking/js_dryrun.py NAME=PATH [NAME=PATH ...]

Baseline = function declarations, classes, methods, TS interface/enum/type, `export` unwrapped. It does
not know arrow-function bindings, module code, JSDoc or call-site callbacks; the "left out" section
measures how much code those would be.
"""
import logging
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

import tree_sitter_javascript  # noqa: F401  (imported so a missing grammar fails loudly)
import tree_sitter_typescript  # noqa: F401

from codesearch import languages
from codesearch.chunker import chunk_file
from codesearch.files import collect_files
from codesearch.languages import LanguageConfig
from codesearch.registry import RepoConfig

WIDE_TEST = re.compile(r"(^|/)(tests?|__tests__|e2e|examples?|docs)(/|$)|\.(test|spec|stories)\.")
EXTS = [".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"]

_UNITS = {"function_declaration": "function", "generator_function_declaration": "function",
          "method_definition": "method"}
_CONTAINERS = {"class_declaration": "class", "abstract_class_declaration": "class",
               "interface_declaration": "interface", "enum_declaration": "enum",
               "type_alias_declaration": "type"}


def baseline(name, exts, module, func="language"):
    return LanguageConfig(name=name, extensions=exts, grammar_module=module, grammar_func=func,
                          unit_nodes=_UNITS, container_nodes=_CONTAINERS,
                          passthrough_nodes=frozenset({"program"}), doc_comment_prefix="//",
                          wrapper_nodes={"export_statement": "declaration"})


def install():
    cfgs = [baseline("javascript", (".js", ".jsx", ".mjs", ".cjs"), "tree_sitter_javascript"),
            baseline("typescript", (".ts", ".mts", ".cts"), "tree_sitter_typescript", "language_typescript"),
            baseline("typescript", (".tsx",), "tree_sitter_typescript", "language_tsx")]
    for cfg in cfgs:
        for ext in cfg.extensions:
            languages._BY_EXT[ext] = cfg


FUNCS = {"arrow_function", "function_expression", "function", "generator_function"}


def has_function(node) -> bool:
    stack = [node]
    while stack:
        n = stack.pop()
        if n.type in FUNCS:
            return True
        stack.extend(n.children)
    return False


def classify(stmt) -> str:
    """What kind of top-level statement is this (looking through `export`)?"""
    t = stmt.type
    if t == "export_statement":
        decl = stmt.child_by_field_name("declaration") or stmt.child_by_field_name("value")
        if decl is None:
            return "re-export / export list"
        if decl.type in ("lexical_declaration", "variable_declaration"):
            return classify(decl)
        return "export default <expression>" if decl.type not in _CONTAINERS and decl.type not in _UNITS else "declaration"
    if t in ("import_statement", "comment"):
        return t
    if t in ("lexical_declaration", "variable_declaration"):
        for d in stmt.children:
            if d.type == "variable_declarator":
                v = d.child_by_field_name("value")
                if v is None:
                    continue
                if v.type in FUNCS:
                    return "bound function (const f = () => ...)"
                if v.type == "call_expression" and has_function(v):
                    return "bound call with callback (memo(...), useCallback(...))"
                if v.type in ("class", "class_expression"):
                    return "bound class"
        return "constant / object / other declaration"
    if t == "expression_statement":
        e = stmt.children[0] if stmt.children else None
        if e is not None and e.type == "assignment_expression":
            r = e.child_by_field_name("right")
            return "member assignment of a function (X.prototype.f = ...)" if r is not None and has_function(r) and r.type in FUNCS \
                else "assignment / module.exports"
        if e is not None and e.type == "call_expression":
            return "call with callback (routes, describe/it, IIFE)" if has_function(e) else "call statement"
        return "other expression"
    if t in _CONTAINERS or t in _UNITS:
        return "declaration"
    return t


def main(args):
    if "--src" in args:          # measure the real config in src/codesearch/languages.py instead of the frozen baseline
        args = [a for a in args if a != "--src"]
    else:
        install()
    warnings: list[str] = []

    class Catch(logging.Handler):
        def emit(self, record):
            warnings.append(record.getMessage())

    log = logging.getLogger("codesearch")
    log.addHandler(Catch())
    log.setLevel(logging.WARNING)
    log.propagate = False

    from codesearch.chunker import _parser
    from codesearch.search import _is_test_path

    for arg in args:
        name, path = arg.split("=", 1)
        repo = RepoConfig(name, Path(path), include_extensions=EXTS)
        files = collect_files(repo)
        warnings.clear()
        chunks, total_rows, uncovered_rows = [], 0, 0
        left = defaultdict(lambda: [0, 0])          # class -> [statements, uncovered rows]
        fn_total = fn_uncovered = 0
        per_ext = Counter()
        for rel in files:
            text = (repo.path / rel).read_bytes().decode("utf-8-sig", errors="replace")
            lines = text.split("\n")
            cs = chunk_file(name, rel.as_posix(), text)
            chunks += cs
            per_ext[rel.suffix] += 1
            covered = set()
            for c in cs:
                covered.update(range(c.start_line - 1, c.end_line))
            nonblank = {i for i, ln in enumerate(lines) if ln.strip()}
            total_rows += len(nonblank)
            fallback = all(c.kind == "file" for c in cs)
            if fallback:
                uncovered_rows += 0   # the line-window fallback covers everything; counted separately
                left["WHOLE FILE FELL BACK TO LINE WINDOWS"][0] += 1
                left["WHOLE FILE FELL BACK TO LINE WINDOWS"][1] += len(nonblank)
                continue
            cfg = languages.config_for(rel.as_posix())
            tree = _parser(cfg.grammar_module, cfg.grammar_func).parse(text.encode("utf-8"))
            for stmt in tree.root_node.children:
                rows = {r for r in range(stmt.start_point[0], stmt.end_point[0] + 1) if r in nonblank}
                unc = rows - covered
                if unc:
                    kind = classify(stmt) + (" [tests/examples]" if WIDE_TEST.search(rel.as_posix()) else "")
                    left[kind][0] += 1
                    left[kind][1] += len(unc)
                    uncovered_rows += len(unc)
            stack = [tree.root_node]
            while stack:
                n = stack.pop()
                if n.type in FUNCS:
                    fn_total += 1
                    if n.start_point[0] not in covered:
                        fn_uncovered += 1
                stack.extend(n.children)

        kinds = Counter(c.kind for c in chunks)
        sizes = [len(c.code.splitlines()) for c in chunks]
        print(f"\n=== {name}: {len(files)} files {dict(per_ext)}, {total_rows} non-blank lines, {len(chunks)} chunks")
        print("  by kind:", dict(kinds.most_common()))
        if sizes:
            print(f"  chunk lines: median {statistics.median(sizes):.0f}, p90 {sorted(sizes)[int(len(sizes) * .9)]}, max {max(sizes)}")
        pct = 100 * uncovered_rows / max(1, total_rows)
        print(f"  lines in no chunk (excluding files that fell back): {uncovered_rows} ({pct:.0f}%)")
        print(f"  function-like nodes (arrow/function expr) starting outside any chunk: {fn_uncovered} of {fn_total}")
        print("  what the left-out lines are (statements, lines):")
        for k, (n, r) in sorted(left.items(), key=lambda kv: -kv[1][1]):
            print(f"    {r:6d} lines  {n:5d} stmts  {k}")
        anon = [c for c in chunks if "<anonymous>" in c.symbol or (c.kind != "file" and not c.symbol)]
        print(f"  anonymous/empty symbols: {len(anon)}", [(c.path, c.kind) for c in anon[:4]])
        print(f"  parse/chunk warnings: {len(warnings)}", warnings[:3])
        t = sum(1 for c in chunks if _is_test_path(c.path))
        raw_tests = sum(1 for c in chunks if WIDE_TEST.search(c.path))
        print(f"  chunks in test paths per search._is_test_path: {t}; by a wider JS test pattern: {raw_tests} of {len(chunks)}")
        dup = [(k, v) for k, v in Counter((c.path, c.symbol) for c in chunks if c.symbol).items() if v > 1]
        print(f"  duplicate (path,symbol) pairs: {len(dup)}", dup[:3])
        long_lines = [c.path for c in chunks if max((len(x) for x in c.code.splitlines()), default=0) > 1000]
        print(f"  chunks with a line over 1000 chars (minified/data?): {len(set(long_lines))}", sorted(set(long_lines))[:3])


if __name__ == "__main__":
    main(sys.argv[1:])
