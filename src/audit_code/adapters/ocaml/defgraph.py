"""OCaml's part of the def graph (`audit-test graph <file> --def`)."""

from pathlib import Path

from audit_code.adapters._language import DefGraphSteps
from audit_code.engines.defgraph import ts_def_graph

# let_binding covers top-level and local `let`; _binding_name keeps only
# the function-shaped ones (parameters, or a fun/function body).
_DEFS = frozenset({"let_binding"})
_CALLS = frozenset({"application_expression"})


def _parser(ext: str):
    """A tree-sitter parser, or None when the grammar is not installed."""
    try:
        import tree_sitter as ts
        import tree_sitter_ocaml as tsocaml
        from tree_sitter import Language

        return ts.Parser(Language(tsocaml.language_ocaml()))
    except ImportError:
        return None


def _binding_name(node, src: bytes) -> str | None:
    """Name of a function-shaped OCaml let_binding; None for plain values."""
    pattern = node.child_by_field_name("pattern")
    if pattern is None or pattern.type != "value_name":
        return None
    body = node.child_by_field_name("body")
    is_function = any(c.type == "parameter" for c in node.children) or (
        body is not None and body.type in ("fun_expression", "function_expression")
    )
    return src[pattern.start_byte : pattern.end_byte].decode() if is_function else None


def _build(path: Path, text: str) -> dict[str, set[str]] | None:
    """{def_name: {called_def_names}} for one file, or None without a parser."""
    return ts_def_graph(
        text, _parser(path.suffix), _DEFS, _CALLS, def_name=_binding_name
    )


DEF_GRAPH = DefGraphSteps(extensions=(".ml",), build=_build)
