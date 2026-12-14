"""Python's part of the def graph (`audit-test graph <file> --def`)."""

from pathlib import Path

from audit_code.adapters._language import DefGraphSteps


def _py_def_graph(text: str) -> dict[str, set[str]] | None:
    """Build {def_name: {called_def_names}} for a Python file via ast."""
    import ast

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None

    def_nodes: list[tuple[str, ast.AST]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            def_nodes.append((node.name, node))

    defined = {name for name, _ in def_nodes}
    calls: dict[str, set[str]] = {name: set() for name in defined}
    def_ids = {id(n) for _, n in def_nodes}

    def _body_walk(node):
        """Walk descendants without descending into nested defs."""
        for child in ast.iter_child_nodes(node):
            yield child
            if id(child) not in def_ids:
                yield from _body_walk(child)

    for name, node in def_nodes:
        for inner in _body_walk(node):
            if not isinstance(inner, ast.Call):
                continue
            fn = inner.func
            callee = None
            if isinstance(fn, ast.Name):
                callee = fn.id
            elif isinstance(fn, ast.Attribute):
                callee = fn.attr
            if callee and callee in defined and callee != name:
                calls[name].add(callee)
    return calls


def _build(path: Path, text: str) -> dict[str, set[str]] | None:
    """{def_name: {called_def_names}} for one Python file."""
    return _py_def_graph(text)


DEF_GRAPH = DefGraphSteps(extensions=(".py",), build=_build)
