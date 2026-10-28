from dataclasses import dataclass
from pathlib import PurePath

@dataclass(frozen=True)
class LanguageConfig:
    name: str
    extensions: tuple[str, ...]
    grammar_module: str
    unit_nodes: dict[str, str]
    container_nodes: dict[str,str]
    passthrough_nodes: frozenset[str]
    doc_comment_prefix: str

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
    )}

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