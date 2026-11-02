import logging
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
    kind: str          # method, constructor, class, class_summary, interface, enum, file ...
    start_line: int    # 1-based, inclusive
    end_line: int
    code: str


@lru_cache(maxsize=None)
def _parser(grammar_module: str) -> Parser:
    mod = import_module(grammar_module)
    return Parser(Language(mod.language())) #pyright: ignore[reportDeprecated]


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


def _chunk_structural(repo, path, cfg: LanguageConfig, text: str, lines) -> list[Chunk]:
    src = text.encode("utf-8")
    tree = _parser(cfg.grammar_module).parse(src)
    if tree.root_node.has_error:
        log.warning("%s: parse errors, chunking anyway", path)

    out: list[Chunk] = []

    def name_of(node) -> str:
        n = node.child_by_field_name("name")
        return src[n.start_byte : n.end_byte].decode("utf-8", "replace") if n else "<anonymous>"

    def with_docs(row: int) -> int:
        while row > 0 and lines[row - 1].strip().startswith(cfg.doc_comment_prefix):
            row -= 1
        return row

    def emit_rows(symbol, kind, start, end):
        for s, e in _windows(lines, start, end):
            code = "\n".join(lines[s : e + 1])
            if code.strip():
                out.append(Chunk(repo, path, cfg.name, symbol, kind, s + 1, e + 1, code))

    def unit(node, stack):
        symbol = ".".join(stack + [name_of(node)])
        emit_rows(symbol, cfg.unit_nodes[node.type],
                  with_docs(node.start_point[0]), node.end_point[0])

    def signature(k) -> str:
        body = k.child_by_field_name("body")
        end = body.start_byte if body else k.end_byte
        sig = src[k.start_byte : end].decode("utf-8", "replace").strip()
        return sig + (" { ... }" if body else "")

    def summary(node, body, kids, symbol, kind):
        """Class header + fields/properties + method signatures, no method bodies."""
        ds = with_docs(node.start_point[0])
        head = "\n".join(lines[ds : node.start_point[0]])
        decl = src[node.start_byte : body.start_byte].decode("utf-8", "replace").rstrip()
        parts = ([head] if head else []) + [decl, "{"]
        for k in body.children:
            if k.type in ("{", "}"):
                continue
            if k.type in cfg.unit_nodes:
                parts.append("    " + signature(k))
            elif k.type in cfg.container_nodes:
                parts.append(f"    // nested {cfg.container_nodes[k.type]}: {name_of(k)}")
            else:
                parts.append("    " + src[k.start_byte : k.end_byte].decode("utf-8", "replace"))
        parts.append("}")
        out.append(Chunk(repo, path, cfg.name, symbol, kind + SUMMARY_KIND_SUFFIX,
                         node.start_point[0] + 1, node.end_point[0] + 1, "\n".join(parts)))

    def container(node, stack):
        stack = stack + [name_of(node)]
        symbol = ".".join(stack)
        kind = cfg.container_nodes[node.type]
        start, end = node.start_point[0], node.end_point[0]

        body = node.child_by_field_name("body")
        kids = list(body.children) if body else []
        has_members = any(k.type in cfg.unit_nodes or k.type in cfg.container_nodes for k in kids)

        # small container, or nothing to split (e.g. enum): one chunk
        if (end - start + 1) <= SMALL_CONTAINER_LINES or not has_members:
            emit_rows(symbol, kind, with_docs(start), end)
            return

        summary(node, body, kids, symbol, kind)
        for k in kids:
            if k.type in cfg.unit_nodes:
                unit(k, stack)
            elif k.type in cfg.container_nodes:
                container(k, stack)

    def walk(node, stack):
        for child in node.children:
            if child.type in cfg.unit_nodes:
                unit(child, stack)
            elif child.type in cfg.container_nodes:
                container(child, stack)
            elif child.type in cfg.passthrough_nodes:
                walk(child, stack)

    walk(tree.root_node, [])
    return out