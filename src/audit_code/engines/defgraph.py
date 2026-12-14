"""defgraph.py — intra-file function call graph.

Traces which defs call which other defs inside a single file. Same vybe as
graph: +N steps forward (callees), -N steps back (callers).

Each language builds its own def graph in ``adapters/<lang>/defgraph.py``,
reached through the registry's ``def_graph`` hook; tree-sitter languages share
``ts_def_graph`` below. Edges are restricted to names defined in the same
file — cross-file resolution is graph.py's job.
"""

import os
from pathlib import Path

from audit_code.core.models import AuditResult, AuditStatus
from audit_code.engines.graph import format_tree, trace_downstream, trace_upstream

# Node types that carry a simple name inside a call target
_IDENTIFIER_TYPES = frozenset(
    {
        "identifier",
        "field_identifier",
        "property_identifier",
        "simple_identifier",
        "type_identifier",
        "name",
        "value_name",  # OCaml
    }
)


# ── tree-sitter extraction ────────────────────────────────────────────────


def _def_name(node, src: bytes) -> str | None:
    """Extract the defined name from a def node (name field, else declarator dig)."""
    named = node.child_by_field_name("name")
    if named is not None and named.type in _IDENTIFIER_TYPES:
        return src[named.start_byte : named.end_byte].decode()
    # C/C++: function_definition → declarator → ... → identifier
    decl = node.child_by_field_name("declarator")
    while decl is not None:
        if decl.type in _IDENTIFIER_TYPES:
            return src[decl.start_byte : decl.end_byte].decode()
        nxt = decl.child_by_field_name("declarator") or decl.child_by_field_name("name")
        if nxt is None:
            # Fall back to first identifier child
            nxt = next((c for c in decl.children if c.type in _IDENTIFIER_TYPES), None)
            if nxt is not None:
                return src[nxt.start_byte : nxt.end_byte].decode()
        decl = nxt
    if named is not None:
        return src[named.start_byte : named.end_byte].decode()
    return None


def _call_name(node, src: bytes) -> str | None:
    """Extract the simple called name from a call node.

    obj.method(), Mod::func(), ptr->fn() all reduce to the last identifier
    of the call target.
    """
    target = (
        node.child_by_field_name("function")
        or node.child_by_field_name("name")
        or node.child_by_field_name("constructor")
        or node.child_by_field_name("type")
    )
    if target is None:
        # Kotlin/Swift call_expression: target is the first child
        target = node.children[0] if node.children else None
    if target is None:
        return None
    if target.type in _IDENTIFIER_TYPES:
        return src[target.start_byte : target.end_byte].decode()
    # Take the last identifier in the target subtree (a.b.c() → c)
    last = None
    stack = [target]
    while stack:
        cur = stack.pop(0)
        if cur.type in _IDENTIFIER_TYPES:
            last = cur
        stack.extend(cur.children)
    if last is not None:
        return src[last.start_byte : last.end_byte].decode()
    return None


def _walk_stop(node, stop_types: frozenset[str]):
    """Yield descendants of node, not descending into nested stop_types nodes."""
    for child in node.children:
        yield child
        if child.type not in stop_types:
            yield from _walk_stop(child, stop_types)


def ts_def_graph(
    text: str,
    parser,
    def_types: frozenset[str],
    call_types: frozenset[str],
    def_name=None,
) -> dict[str, set[str]] | None:
    """Build {def_name: {called_def_names}} via tree-sitter, or None if no parser.

    Languages call this from their ``defgraph.py`` with their grammar's def and
    call node types; *def_name(node, src)* replaces the generic name lookup.
    """
    if parser is None:
        return None
    name_of = def_name or _def_name

    src = text.encode()
    tree = parser.parse(src)

    def_nodes: list[tuple[str, object]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in def_types:
            name = name_of(node, src)
            if name:
                def_nodes.append((name, node))
        stack.extend(node.children)

    defined = {name for name, _ in def_nodes}
    calls: dict[str, set[str]] = {name: set() for name in defined}

    for name, node in def_nodes:
        # Calls inside nested defs belong to the nested def, not this one
        for inner in _walk_stop(node, def_types):
            if inner.type in call_types:
                callee = _call_name(inner, src)
                if callee and callee in defined and callee != name:
                    calls[name].add(callee)
    return calls


# ── file resolution ───────────────────────────────────────────────────────

_SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules", "dist", "build"}


def _find_file(target_root: Path, module: str) -> Path | None:
    """Resolve a file argument like 'cli.py' or 'src/audit_code/cli.py'.

    The target project wins over the cwd: with `--path`, a same-named file in
    the current directory must not shadow the one being graphed.
    """
    direct = Path(module)
    if direct.is_absolute() and direct.is_file():
        return direct
    candidate = target_root / module
    if candidate.is_file():
        return candidate
    if direct.is_file():  # a cwd-relative path pointing into the target
        return direct
    # Fuzzy: walk the tree for a basename match
    want = Path(module).name
    for dirpath, dirnames, filenames in os.walk(os.fspath(target_root)):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        if want in filenames:
            return Path(dirpath) / want
    return None


# ── main entry ─────────────────────────────────────────────────────────────


def build_def_graph(filepath: Path) -> dict[str, set[str]] | None:
    """Build the intra-file call graph for one file, or None if unparseable."""
    from audit_code.adapters._registry import LANGUAGES

    steps = next(
        (
            lang.def_graph
            for lang in LANGUAGES
            if lang.def_graph is not None
            and filepath.suffix in lang.def_graph.extensions
        ),
        None,
    )
    if steps is None:
        return None
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return steps.build(filepath, text)


def run(
    target_root: Path,
    module: str,
    def_name: str,
    forward: int = 2,
    back: int = 2,
    json_out: bool = False,
) -> AuditResult:
    """Main entry point for audit-test graph <file> --def <name>."""
    filepath = _find_file(Path(target_root).resolve(), module)
    if filepath is None:
        return AuditResult(
            audit_id="graph",
            status=AuditStatus.ERROR,
            stderr=f"file not found: {module}",
        )

    graph = build_def_graph(filepath)
    if graph is None:
        return AuditResult(
            audit_id="graph",
            status=AuditStatus.ERROR,
            stderr=f"cannot build def graph for {filepath.name} "
            f"(unsupported extension, syntax error, or missing grammar)",
        )

    node = def_name
    if node not in graph:
        # Fuzzy: substring match
        matches = sorted(k for k in graph if def_name in k)
        if len(matches) == 1:
            node = matches[0]
        else:
            hint = f" — did you mean: {', '.join(matches[:8])}?" if matches else ""
            available = ", ".join(sorted(graph)[:20])
            return AuditResult(
                audit_id="graph",
                status=AuditStatus.ERROR,
                stderr=f"def not found: {def_name}{hint}\n"
                f"defs in {filepath.name}: {available}",
            )

    upstream = trace_upstream(graph, node, back)
    downstream = trace_downstream(graph, node, forward)

    if json_out:
        import json as _json

        edges = []
        for src in {node} | set(upstream) | set(downstream):
            for tgt in graph.get(src, set()):
                if tgt in upstream or tgt in downstream or tgt == node or src == node:
                    edges.append({"from": src, "to": tgt, "type": "call"})
        result = {
            "file": str(filepath),
            "def": node,
            "upstream": sorted([n for n in upstream if n != node]),
            "downstream": sorted([n for n in downstream if n != node]),
            "edges": edges,
        }
        return AuditResult(
            audit_id="graph",
            status=AuditStatus.PASS,
            stdout=_json.dumps(result, indent=2, ensure_ascii=False),
        )

    tree = format_tree(node, upstream, downstream, graph)
    return AuditResult(
        audit_id="graph",
        status=AuditStatus.PASS,
        stdout=f"{filepath.name}\n{tree}",
    )
