import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module

from tree_sitter import Language, Parser
from typing import Any, cast

from codesearch.config import (
    BLOCK_TARGET_CHARS,
    FALLBACK_CHUNK_LINES,
    FALLBACK_OVERLAP_LINES,
    LONG_FUNCTION_CHARS,
    MAX_CHUNK_LINES,
    MODULE_SPLIT_MIN_CHARS,
    PART_KIND_SUFFIX,
    SMALL_CONTAINER_LINES,
    SPLIT_FUNCTIONS,
    SPLIT_MODULES,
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


_COMMENT_ROW = re.compile(r"^\s*(#|//|/\*|\*)")


def _chars(lines, start, end) -> int:
    return sum(len(lines[r]) + 1 for r in range(start, end + 1))


def _split_blocks(lines, start, end, target=BLOCK_TARGET_CHARS):
    """Row ranges (0-based, inclusive) that cover rows start..end in blocks of about `target` characters.
    A block starts only where a reader would pause: on the first row after blank lines, or on a comment
    that follows code. When no such row turns up before the block reaches twice the target it is cut
    at the last one seen (or, with none, at the row itself). Trailing blank rows are left out of a block,
    and a tail under a third of the target joins the block before it."""
    def starts_block(i: int) -> bool:
        cur, prev = lines[i], lines[i - 1]
        if not cur.strip():
            return False
        return not prev.strip() or (bool(_COMMENT_ROW.match(cur)) and not _COMMENT_ROW.match(prev))

    spans: list[tuple[int, int]] = []
    s, size, last_cut = start, 0, None
    for i in range(start, end + 1):
        if i > s and starts_block(i):
            if size >= target:
                spans.append((s, i - 1))
                s, size, last_cut = i, 0, None
            else:
                last_cut = i
        elif i > s and size >= 2 * target:
            cut = last_cut if last_cut is not None else i
            spans.append((s, cut - 1))
            size = _chars(lines, cut, i - 1)
            s, last_cut = cut, None
        size += len(lines[i]) + 1
    spans.append((s, end))
    if len(spans) > 1 and _chars(lines, *spans[-1]) < target // 3:
        spans[-2:] = [(spans[-2][0], spans[-1][1])]
    out = []
    for a, b in spans:
        while b > a and not lines[b].strip():
            b -= 1
        out.append((a, b))
    return out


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

    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    trivia_re = re.compile(cfg.trivia_text, re.DOTALL) if cfg.trivia_text else None

    def text_of(node) -> str:
        return src[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def name_of(node) -> str:
        n = node.child_by_field_name("name")
        return text_of(n) if n else stem        # an unnamed default export is named after its file

    def unwrap(node):
        """A decorated definition wraps the function/class it decorates; chunk the inner node
        but start the chunk at the wrapper so decorators stay with their definition."""
        field = cfg.wrapper_nodes.get(node.type)
        return (node.child_by_field_name(field) if field else None) or node

    def with_docs(row: int) -> int:
        while row > 0:
            prev = lines[row - 1].strip()
            if prev.startswith(cfg.doc_comment_prefix):
                row -= 1
            elif cfg.doc_block_start and prev.endswith("*/"):
                r = row - 1                      # a /** ... */ block directly above: find where it opens
                while r >= 0 and "/*" not in lines[r]:
                    r -= 1
                if r < 0 or not lines[r].strip().startswith(cfg.doc_block_start):
                    break
                row = r
            else:
                break
        return row

    def fn_like(v) -> bool:
        """A function used as a value: an arrow/function expression, or a call that is handed one
        (memo(() => ...), useCallback(...), forwardRef(...), createAsyncThunk('x', async () => ...))."""
        while v is not None and v.type in ("parenthesized_expression", "as_expression", "satisfies_expression",
                                            "non_null_expression") and v.named_child_count:
            v = v.named_children[0]
        if v is None:
            return False
        if v.type in cfg.function_values:
            return True
        if v.type == "call_expression":
            args = v.child_by_field_name("arguments")
            return args is not None and any(fn_like(a) for a in args.named_children)
        return False

    def bound(node):
        """(name, function value) when `node` binds a function to a name: `const f = () => ...`,
        a class field `f = () => ...`, `a.b = function ...` (a.prototype.b is named a.b); else None."""
        t = node.type
        if t in cfg.wrapper_nodes and cfg.binding_nodes:     # `export default () => ...` / `export default function () {}`
            v = node.child_by_field_name("value")
            return (stem, v) if fn_like(v) else None
        if t in cfg.binding_nodes:
            for d in node.named_children:
                if d.type == "variable_declarator":
                    n, v = d.child_by_field_name("name"), d.child_by_field_name("value")
                    if n is not None and n.type == "identifier" and fn_like(v):
                        return text_of(n), v
            return None
        if t in cfg.field_nodes:
            n = node.child_by_field_name("name") or node.child_by_field_name("property")
            v = node.child_by_field_name("value")
            return (text_of(n), v) if n is not None and fn_like(v) else None
        if t in cfg.assignment_nodes and node.named_child_count == 1:
            e = node.named_children[0]
            if e.type == "assignment_expression":
                left, right = e.child_by_field_name("left"), e.child_by_field_name("right")
                if left is not None and left.type in ("identifier", "member_expression") and fn_like(right):
                    return text_of(left).replace(".prototype.", "."), right
        return None

    def emit_rows(symbol, kind, start, end, continued=""):
        """`continued` is put into the embedded text of every window after the first, so a
        function cut at MAX_CHUNK_LINES still carries its signature there (display code and line
        numbers are not touched)."""
        if kind == "module" and cfg.split_oversized and SPLIT_MODULES and _chars(lines, start, end) > MODULE_SPLIT_MIN_CHARS:
            # constants, routes and scripts: blocks of about BLOCK_TARGET_CHARS, one vector each
            for s, e in _split_blocks(lines, start, end):
                code = "\n".join(lines[s : e + 1])
                if code.strip():
                    out.append(Chunk(repo, path, cfg.name, symbol, kind, s + 1, e + 1, code))
            return
        for s, e in _windows(lines, start, end):
            code = "\n".join(lines[s : e + 1])
            if code.strip():
                out.append(Chunk(repo, path, cfg.name, symbol, kind, s + 1, e + 1, code,
                                 continued if s > start else ""))

    def emit_parts(symbol, kind, start, end, head):
        """A very long function keeps its whole-function chunk (emit_rows) and also gets sub-chunks, so a
        question about one step of it can match a small vector. Each carries the signature in its
        embedded text; search shows a part as its parent function."""
        if not (cfg.split_oversized and SPLIT_FUNCTIONS) or _chars(lines, start, end) <= LONG_FUNCTION_CHARS:
            return
        spans = _split_blocks(lines, start, end)
        if len(spans) < 2:
            return
        for k, (s, e) in enumerate(spans):
            code = "\n".join(lines[s : e + 1])
            if code.strip():
                out.append(Chunk(repo, path, cfg.name, symbol, kind + PART_KIND_SUFFIX, s + 1, e + 1, code,
                                 head if k else ""))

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
        emit_parts(symbol, kind, with_docs(top.start_point[0]), node.end_point[0], continued)

    def bound_unit(node, name, value, stack, outer=None):
        """A function bound to a name (const f = () => ..., f = function ..., field = () => ...)."""
        top = outer or node
        symbol = ".".join(stack + [name])
        start = with_docs(top.start_point[0])
        def_ranges.append((start, node.end_point[0]))
        continued = ""
        if cfg.window_signature_context:
            body = value.child_by_field_name("body") if value.type in cfg.function_values else None
            head = src[node.start_byte : (body.start_byte if body else node.end_byte)].decode("utf-8", "replace")
            continued = "continues " + " ".join(head.split())[:240]
        emit_rows(symbol, "method" if stack else "function", start, node.end_point[0], continued)
        emit_parts(symbol, "method" if stack else "function", start, node.end_point[0], continued)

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
            elif inner.type in cfg.field_nodes and bound(inner):
                fn_body = bound(inner)[1].child_by_field_name("body")
                head = src[k.start_byte : (fn_body.start_byte if fn_body else k.end_byte)].decode("utf-8", "replace")
                parts.append("    " + head.strip() + cfg.signature_suffix)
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
        members, deco = [], None             # (member, unwrapped member, first decorator sitting before it)
        for k in (body.children if body else []):
            if k.type in cfg.decorator_nodes:
                deco = deco or k
                continue
            members.append((k, unwrap(k), deco))
            deco = None
        has_members = any(i.type in cfg.unit_nodes or i.type in cfg.container_nodes or bound(i)
                          for _, i, _ in members)

        # small container, or nothing to split (e.g. enum): one chunk
        if (end - start + 1) <= SMALL_CONTAINER_LINES or not has_members:
            emit_rows(symbol, kind, with_docs(start), end)
            return

        summary(top, node, body, symbol, kind)
        for k, inner, deco in members:
            if inner.type in cfg.unit_nodes:
                unit(inner, stack, deco or k)
            elif inner.type in cfg.container_nodes:
                container(inner, stack, deco or k)
            elif (b := bound(inner)):
                bound_unit(inner, b[0], b[1], stack, deco or k)

    def walk(node, stack):
        for child in node.children:
            inner = unwrap(child)
            if inner.type in cfg.unit_nodes:
                unit(inner, stack, child)
            elif inner.type in cfg.container_nodes:
                container(inner, stack, child)
            elif (b := bound(inner)):
                bound_unit(inner, b[0], b[1], stack, child)
            elif child.type in cfg.passthrough_nodes or inner.type in cfg.passthrough_nodes:
                walk(inner, stack)
            elif child.type in cfg.assignment_nodes and child.named_child_count == 1 \
                    and child.named_children[0].type in cfg.passthrough_nodes:
                walk(child.named_children[0], stack)      # `namespace N { ... }` is an expression statement

    def module_level():
        """Top-level code outside any definition (scripts, routes, constants, the module
        docstring). Runs of it between definitions become `module` chunks, unless a run is only
        imports and comments. A definition nested in a top-level if/try/with block is a chunk of
        its own, so it is cut out of the run, and rows left with only glue (try:/else:/imports)
        produce no chunk."""
        runs, run = [], []
        for child in tree.root_node.children:
            inner = unwrap(child)
            if inner.type in cfg.unit_nodes or inner.type in cfg.container_nodes or bound(inner):
                runs.append(run)
                run = []
            else:
                run.append(child)
        runs.append(run)

        def trivial(n) -> bool:
            return n.type in cfg.trivia_nodes or bool(trivia_re and trivia_re.fullmatch(text_of(n).strip()))

        for r in runs:
            while r and r[-1].type == "comment":     # a comment right above a definition belongs to it
                r = r[:-1]
            if r and not all(trivial(n) for n in r):
                for a, b in _remainder_rows(r[0].start_point[0], r[-1].end_point[0], def_ranges):
                    if not (cfg.module_glue and _is_glue(lines[a : b + 1])):
                        emit_rows(stem, "module", a, b)

    walk(tree.root_node, [])
    if cfg.module_chunks:
        module_level()
    return out
