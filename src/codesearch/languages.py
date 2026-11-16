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

LANGUAGES: dict[str, LanguageConfig] = {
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
