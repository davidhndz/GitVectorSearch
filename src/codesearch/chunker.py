import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module

from tree_sitter import Language, Parser
from typing import Any, cast

from codesearch.config import (
    FALLBACK_CHUNK_LINES,
    FALLBACK_OVERLAP_LINES,
    MAX_CHUNK_LINES,
    SMALL_CONTAINER_LINES,
    SUMMARY_KIND_SUFFIX,
    SPLIT_OVERLAP_LINES,
)
from codesearch.languages import LanguageConfig, config_for, language_for

log = logging.getLogger(__name__)


@dataclass
class Chunk:
    repo: str
    path: str          # relative, forward slashes
    language: str
    symbol: str        # e.g. "OrderService.Create"; empty for non-code
    kind: str          # method, function, constructor, class, class_summary, interface, enum, module, file ...
    start_line: int    # 1-based, inclusive
    end_line: int
    code: str
    context: str = ""  # one line of surrounding context, embedded but never displayed or keyword-indexed


@lru_cache(maxsize=None)
def _parser(grammar_module: str, grammar_func: str = "language") -> Parser:
    mod = import_module(grammar_module)
    return Parser(Language(getattr(mod, grammar_func)())) #pyright: ignore[reportDeprecated]


def chunk_file(repo: str, path, text: str) -> list[Chunk]:
    path = str(path).replace("\\", "/")
    language = language_for(path)
    lines = [ln.rstrip("\r") for ln in text.split("\n")]

    cfg = config_for(path)
    if cfg:
        try:
            chunks = _chunk_structural(repo, path, cfg, text, lines)
            if chunks:
                return chunks
            if text.strip():      # an empty __init__.py is normal, not worth a warning
                log.warning("%s: no structural chunks, using fallback", path)
        except Exception as e:  # never crash on one bad file
            log.warning("%s: tree-sitter failed (%s), using fallback", path, e)
    return _chunk_by_lines(repo, path, language, lines)


# ---------- fallback ----------

def _chunk_by_lines(repo, path, language, lines) -> list[Chunk]:
    out: list[Chunk] = []
    n = len(lines)
    step = FALLBACK_CHUNK_LINES - FALLBACK_OVERLAP_LINES
    for s in range(0, n, step):
        e = min(s + FALLBACK_CHUNK_LINES, n) - 1
        code = "\n".join(lines[s : e + 1])
        if code.strip():
            out.append(Chunk(repo, path, language, "", "file", s + 1, e + 1, code))
        if e >= n - 1:
            break
    return out


# ---------- structural ----------

def _windows(lines, start, end):
    """Yield (start, end) row ranges (0-based, inclusive), each <= MAX_CHUNK_LINES.
    Long ranges are cut at a blank line when possible, with a little overlap."""
    if end - start + 1 <= MAX_CHUNK_LINES:
        yield start, end
        return
    s = start
    while True:
        limit = min(s + MAX_CHUNK_LINES - 1, end)
        e = limit
        if limit < end:
            for i in range(limit, max(s, limit - 50), -1):
                if not lines[i].strip():
                    e = i
                    break
        yield s, e
        if e >= end:
            return
        s = max(e + 1 - SPLIT_OVERLAP_LINES, s + 1)


_GLUE = re.compile(r"^\s*(import\s.*|from\s+\S+\s+import\s.*|try:|except\b.*:|else:|finally:|if\s.*:|elif\s.*:|with\s.*:|pass|#.*)?\s*$")


def _is_glue(rows: list[str]) -> bool:
    """True when the rows carry no code of their own: only imports, comments and the keyword lines
    (try:/except:/else:/if ...:) that held a definition we have already cut out."""
    return all(_GLUE.match(r) for r in rows)


def _remainder_rows(lo: int, hi: int, holes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Row ranges of [lo, hi] left after removing the definitions inside it, which are chunks of
    their own (a `def` inside a top-level try/if). With no definition inside it is [(lo, hi)]."""
    inside = sorted(h for h in holes if lo <= h[0] and h[1] <= hi)
    out, cur = [], lo
    for s, e in inside:
        if s > cur:
            out.append((cur, s - 1))
        cur = max(cur, e + 1)
    if cur <= hi:
        out.append((cur, hi))
    return out


def _chunk_structural(repo, path, cfg: LanguageConfig, text: str, lines) -> list[Chunk]:
    src = text.encode("utf-8")
    tree = _parser(cfg.grammar_module, cfg.grammar_func).parse(src)
    if tree.root_node.has_error:
        log.warning("%s: parse errors, chunking anyway", path)

    out: list[Chunk] = []
    def_ranges: list[tuple[int, int]] = []   # rows of every definition chunk (cut out of module chunks)

    def name_of(node) -> str:
        n = node.child_by_field_name("name")
        return src[n.start_byte : n.end_byte].decode("utf-8", "replace") if n else "<anonymous>"

    def unwrap(node):
        """A decorated definition wraps the function/class it decorates; chunk the inner node
        but start the chunk at the wrapper so decorators stay with their definition."""
        field = cfg.wrapper_nodes.get(node.type)
        return (node.child_by_field_name(field) if field else None) or node

    def with_docs(row: int) -> int:
        while row > 0 and lines[row - 1].strip().startswith(cfg.doc_comment_prefix):
            row -= 1
        return row

    def emit_rows(symbol, kind, start, end, continued=""):
        """`continued` is put into the embedded text of every window after the first, so a
        function cut at MAX_CHUNK_LINES still carries its signature there (display code and line
        numbers are not touched)."""
        for s, e in _windows(lines, start, end):
            code = "\n".join(lines[s : e + 1])
            if code.strip():
                out.append(Chunk(repo, path, cfg.name, symbol, kind, s + 1, e + 1, code,
                                 continued if s > start else ""))

    def unit(node, stack, outer=None):
        top = outer or node
        symbol = ".".join(stack + [name_of(node)])
        kind = cfg.unit_nodes[node.type]
        if stack and kind == "function":      # a function inside a class is a method
            kind = "method"
        def_ranges.append((with_docs(top.start_point[0]), node.end_point[0]))
        continued = ""
        if cfg.window_signature_context:
            body = node.child_by_field_name("body")
            head = src[node.start_byte : (body.start_byte if body else node.end_byte)].decode("utf-8", "replace")
            continued = "continues " + " ".join(head.split())[:240]
        emit_rows(symbol, kind, with_docs(top.start_point[0]), node.end_point[0], continued)

    def signature(k, inner) -> str:
        body = inner.child_by_field_name("body")
        end = body.start_byte if body else k.end_byte
        sig = src[k.start_byte : end].decode("utf-8", "replace").strip()
        return sig + (cfg.signature_suffix if body else "")

    def summary(top, node, body, symbol, kind):
        """Class header + fields/properties + method signatures, no method bodies."""
        ds = with_docs(top.start_point[0])
        head = "\n".join(lines[ds : top.start_point[0]])
        decl = src[top.start_byte : body.start_byte].decode("utf-8", "replace").rstrip()
        parts = ([head] if head else []) + [decl] + ([cfg.block_open] if cfg.block_open else [])
        for k in body.children:
            if k.type in ("{", "}"):
                continue
            inner = unwrap(k)
            if inner.type in cfg.unit_nodes:
                parts.append("    " + signature(k, inner))
            elif inner.type in cfg.container_nodes:
                parts.append(f"    // nested {cfg.container_nodes[inner.type]}: {name_of(inner)}")
            else:
                parts.append("    " + src[k.start_byte : k.end_byte].decode("utf-8", "replace"))
        if cfg.block_close:
            parts.append(cfg.block_close)
        out.append(Chunk(repo, path, cfg.name, symbol, kind + SUMMARY_KIND_SUFFIX,
                         top.start_point[0] + 1, node.end_point[0] + 1, "\n".join(parts)))

    def container(node, stack, outer=None):
        top = outer or node
        stack = stack + [name_of(node)]
        symbol = ".".join(stack)
        kind = cfg.container_nodes[node.type]
        start, end = top.start_point[0], node.end_point[0]
        def_ranges.append((with_docs(start), end))

        body = node.child_by_field_name("body")
        members = [(k, unwrap(k)) for k in (body.children if body else [])]
        has_members = any(i.type in cfg.unit_nodes or i.type in cfg.container_nodes for _, i in members)

        # small container, or nothing to split (e.g. enum): one chunk
        if (end - start + 1) <= SMALL_CONTAINER_LINES or not has_members:
            emit_rows(symbol, kind, with_docs(start), end)
            return

        summary(top, node, body, symbol, kind)
        for k, inner in members:
            if inner.type in cfg.unit_nodes:
                unit(inner, stack, k)
            elif inner.type in cfg.container_nodes:
                container(inner, stack, k)

    def walk(node, stack):
        for child in node.children:
            inner = unwrap(child)
            if inner.type in cfg.unit_nodes:
                unit(inner, stack, child)
            elif inner.type in cfg.container_nodes:
                container(inner, stack, child)
            elif child.type in cfg.passthrough_nodes:
                walk(child, stack)

    def module_level():
        """Top-level code outside any definition (scripts, routes, constants, the module
        docstring). Runs of it between definitions become `module` chunks, unless a run is only
        imports and comments. A definition nested in a top-level if/try/with block is a chunk of
        its own, so it is cut out of the run, and rows left with only glue (try:/else:/imports)
        produce no chunk."""
        runs, run = [], []
        for child in tree.root_node.children:
            inner = unwrap(child)
            if inner.type in cfg.unit_nodes or inner.type in cfg.container_nodes:
                runs.append(run)
                run = []
            else:
                run.append(child)
        runs.append(run)
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        for r in runs:
            while r and r[-1].type == "comment":     # a comment right above a definition belongs to it
                r = r[:-1]
            if r and any(n.type not in cfg.trivia_nodes for n in r):
                for a, b in _remainder_rows(r[0].start_point[0], r[-1].end_point[0], def_ranges):
                    if not _is_glue(lines[a : b + 1]):
                        emit_rows(stem, "module", a, b)

    walk(tree.root_node, [])
    if cfg.module_chunks:
        module_level()
    return out
