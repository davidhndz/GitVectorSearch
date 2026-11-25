from dataclasses import dataclass, field
from pathlib import PurePath

@dataclass(frozen=True)
class LanguageConfig:
    name: str
    extensions: tuple[str, ...]
    grammar_module: str
    unit_nodes: dict[str, str]          # node type -> chunk kind (a "function" inside a class becomes "method")
    container_nodes: dict[str, str]
    passthrough_nodes: frozenset[str]
    doc_comment_prefix: str             # comment lines directly above a definition stay with it
    grammar_func: str = "language"      # some packages expose several grammars (typescript / tsx)
    wrapper_nodes: dict[str, str] = field(default_factory=dict)   # wrapper node type -> field holding the definition (decorators)
    block_open: str = "{"               # how a class summary opens and closes its member list
    block_close: str = "}"
    signature_suffix: str = " { ... }"  # appended to a member signature in a class summary
    module_chunks: bool = False         # also chunk top-level code that sits outside any definition
    trivia_nodes: frozenset[str] = frozenset()   # top-level nodes that alone do not justify a module chunk
    window_signature_context: bool = False        # windows after the first of a long function get its signature in the embedded text
    split_oversized: bool = False       # cut big module chunks into blocks and give very long functions "_part" sub-chunks (config.py)
    module_glue: bool = False           # drop module-chunk rows that only hold keyword glue (Python try:/else:) once definitions are cut out
    # --- JavaScript / TypeScript: functions that are values, not declarations ---
    function_values: frozenset[str] = frozenset()   # node types of a function used as a value (arrow, function expression)
    binding_nodes: frozenset[str] = frozenset()     # `const f = () => ...` statements; the function is named after the variable
    field_nodes: frozenset[str] = frozenset()       # class members that can hold a function: `handle = () => ...`
    assignment_nodes: frozenset[str] = frozenset()  # statements like `app.use = function ...`; named after the assigned target
    decorator_nodes: frozenset[str] = frozenset()   # decorators that sit as siblings before a class member
    doc_block_start: str = ""           # a block comment opening with this (JSDoc `/**`) directly above a definition stays with it
    trivia_text: str = ""               # regex (DOTALL, fullmatch) for single top-level statements that alone do not justify a module chunk

_ES_TRIVIA = (
    r"""(?:(?:const|let|var)\s+[^=;]+=\s*require\s*\([^)]*\)(?:\.[\w$]+)*\s*;?"""
    r"""|['"]use strict['"]\s*;?"""
    r"""|(?:module\.)?exports(?:\.[\w$]+)?\s*=\s*[\w$.]+\s*;?"""
    r"""|export\s+default\s+[\w$]+\s*;?"""
    r"""|export\s+(?:type\s+)?(?:\*(?:\s+as\s+[\w$]+)?|\{[^}]*\})\s*(?:from\s*['"][^'"]*['"])?\s*;?)"""
)

def _ecmascript(name: str, extensions: tuple[str, ...], module: str, func: str = "language") -> LanguageConfig:
    """JavaScript / TypeScript / TSX share node names; only the grammar differs. Baseline: declarations,
    classes, methods, TS types, with `export` unwrapped."""
    return LanguageConfig(
        name=name,
        extensions=extensions,
        grammar_module=module,
        grammar_func=func,
        unit_nodes={"function_declaration": "function",
                    "generator_function_declaration": "function",
                    "method_definition": "method"},
        container_nodes={"class_declaration": "class",
                         "class": "class",                      # `export default class { ... }`
                         "abstract_class_declaration": "class",
                         "interface_declaration": "type",       # not "interface": that kind is hidden from results (C# marker interfaces)
                         "enum_declaration": "enum",
                         "type_alias_declaration": "type"},
        # declare module / namespace blocks are walked so the declarations inside become chunks
        passthrough_nodes=frozenset({"program", "ambient_declaration", "module", "internal_module", "statement_block"}),
        doc_comment_prefix="//",
        doc_block_start="/**",
        wrapper_nodes={"export_statement": "declaration"},
        module_chunks=True,
        trivia_nodes=frozenset({"import_statement", "comment", "hash_bang_line"}),
        trivia_text=_ES_TRIVIA,
        window_signature_context=True,
        split_oversized=True,
        function_values=frozenset({"arrow_function", "function_expression", "function", "generator_function"}),
        binding_nodes=frozenset({"lexical_declaration", "variable_declaration"}),
        field_nodes=frozenset({"public_field_definition", "field_definition"}),
        assignment_nodes=frozenset({"expression_statement"}),
        decorator_nodes=frozenset({"decorator"}),
    )


LANGUAGES: dict[str, LanguageConfig] = {
    "javascript": _ecmascript("javascript", (".js", ".jsx", ".mjs", ".cjs"), "tree_sitter_javascript"),
    "typescript": _ecmascript("typescript", (".ts", ".mts", ".cts"), "tree_sitter_typescript", "language_typescript"),
    "tsx": _ecmascript("typescript", (".tsx",), "tree_sitter_typescript", "language_tsx"),   # reported as typescript
    "csharp" : LanguageConfig(
        name="csharp",
        extensions=(".cs",),
        grammar_module="tree_sitter_c_sharp",
        unit_nodes= {
            "method_declaration": "method",
            "constructor_declaration": "constructor",
        },
        container_nodes={
            "class_declaration": "class",
            "interface_declaration": "interface",
            "struct_declaration": "struct",
            "record_declaration": "record",
            "record_struct_declaration": "record",
            "enum_declaration": "enum",
        },
        passthrough_nodes=frozenset({
            "compilation_unit",
            "namespace_declaration",
            "file_scoped_namespace_declaration",
            "declaration_list",
            "preproc_if",
            "preproc_else",
            "preproc_elif",
            "preproc_region",
        }),
        doc_comment_prefix="///",
    ),
    "python": LanguageConfig(
        name="python",
        extensions=(".py",),
        grammar_module="tree_sitter_python",
        unit_nodes={"function_definition": "function"},     # async def is the same node type
        container_nodes={"class_definition": "class"},
        passthrough_nodes=frozenset({"if_statement", "try_statement", "with_statement", "elif_clause",
                                     "else_clause", "except_clause", "finally_clause", "block"}),
        doc_comment_prefix="#",
        wrapper_nodes={"decorated_definition": "definition"},
        block_open="",                                       # indentation, not braces
        block_close="",
        signature_suffix=" ...",
        module_chunks=True,
        trivia_nodes=frozenset({"import_statement", "import_from_statement",
                                "future_import_statement", "comment"}),
        window_signature_context=True,
        split_oversized=True,
        module_glue=True,
    ),
}

TEXT_LANGUAGES = {
    ".md": "markdown",
    ".json": "json",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".csproj": "xml",
}

_BY_EXT = {ext: cfg for cfg in LANGUAGES.values() for ext in cfg.extensions}

def _ext(path) -> str:
    return PurePath(str(path)).suffix.lower()


def config_for(path) -> LanguageConfig | None:
    return _BY_EXT.get(_ext(path))


def language_for(path) -> str:
    cfg = config_for(path)
    if cfg:
        return cfg.name
    return TEXT_LANGUAGES.get(_ext(path), "text")


def code_extensions() -> set[str]:
    return set(_BY_EXT)
