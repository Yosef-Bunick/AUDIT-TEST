"""JavaScript/TypeScript's part of the def graph (`audit-test graph <file> --def`)."""

from pathlib import Path

from audit_code.adapters._language import DefGraphSteps
from audit_code.engines.defgraph import ts_def_graph

_DEFS = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "method_definition",
    }
)
_CALLS = frozenset(
    {
        "call_expression",
        "new_expression",
    }
)


def _parser(ext: str):
    """A tree-sitter parser for *ext* (TypeScript grammar for .ts/.tsx)."""
    try:
        import tree_sitter as ts
        from tree_sitter import Language

        if ext in (".ts", ".tsx"):
            import tree_sitter_typescript as tsts

            return ts.Parser(Language(tsts.language_typescript()))
        import tree_sitter_javascript as tsjs

        return ts.Parser(Language(tsjs.language()))
    except ImportError:
        return None


def _build(path: Path, text: str) -> dict[str, set[str]] | None:
    """{def_name: {called_def_names}} for one file, or None without a parser."""
    return ts_def_graph(text, _parser(path.suffix), _DEFS, _CALLS)


DEF_GRAPH = DefGraphSteps(
    extensions=(".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"), build=_build
)
