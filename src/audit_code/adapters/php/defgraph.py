"""PHP's part of the def graph (`audit-test graph <file> --def`)."""

from pathlib import Path

from audit_code.adapters._language import DefGraphSteps
from audit_code.engines.defgraph import ts_def_graph

_DEFS = frozenset(
    {
        "function_definition",
        "method_declaration",
    }
)
_CALLS = frozenset(
    {
        "function_call_expression",
        "member_call_expression",
        "object_creation_expression",
        "scoped_call_expression",
    }
)


def _parser(ext: str):
    """A tree-sitter parser, or None when the grammar is not installed."""
    try:
        import tree_sitter as ts
        import tree_sitter_php as tsphp
        from tree_sitter import Language

        return ts.Parser(Language(tsphp.language_php()))
    except ImportError:
        return None


def _build(path: Path, text: str) -> dict[str, set[str]] | None:
    """{def_name: {called_def_names}} for one file, or None without a parser."""
    return ts_def_graph(text, _parser(path.suffix), _DEFS, _CALLS)


DEF_GRAPH = DefGraphSteps(extensions=(".php", ".phtml"), build=_build)
