"""C#'s part of the def graph (`audit-test graph <file> --def`)."""

from pathlib import Path

from audit_code.adapters._language import DefGraphSteps
from audit_code.engines.defgraph import ts_def_graph

_DEFS = frozenset(
    {
        "constructor_declaration",
        "local_function_statement",
        "method_declaration",
    }
)
_CALLS = frozenset(
    {
        "invocation_expression",
        "object_creation_expression",
    }
)


def _parser(ext: str):
    """A tree-sitter parser, or None when the grammar is not installed."""
    try:
        import tree_sitter as ts
        import tree_sitter_c_sharp as tscsharp
        from tree_sitter import Language

        return ts.Parser(Language(tscsharp.language()))
    except ImportError:
        return None


def _build(path: Path, text: str) -> dict[str, set[str]] | None:
    """{def_name: {called_def_names}} for one file, or None without a parser."""
    return ts_def_graph(text, _parser(path.suffix), _DEFS, _CALLS)


DEF_GRAPH = DefGraphSteps(extensions=(".cs",), build=_build)
