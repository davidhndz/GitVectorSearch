import re

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# HTTPServer -> HTTP, Server; getUserId -> get, User, Id; ABC2 -> ABC, 2
_PARTS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def split_identifiers(text: str) -> str:
    """Extra keyword-search terms: the lowercase words inside camelCase, PascalCase and
    snake_case identifiers. Single-word identifiers add nothing (the original text already
    contains them). Duplicates are dropped; order of first appearance is kept."""
    seen: dict[str, None] = {}
    for ident in _IDENT.findall(text):
        parts = [p.lower() for p in _PARTS.findall(ident)]
        if len(parts) > 1:
            for p in parts:
                seen.setdefault(p, None)
    return " ".join(seen)


def build_fts_text(symbol: str, path: str, code: str) -> str:
    """What the keyword index sees: symbol, path and code (no repo/language header, which
    would match every chunk), followed by the split words of every identifier in them."""
    body = f"{symbol}\n{path}\n{code}"
    return f"{body}\n{split_identifiers(body)}"
