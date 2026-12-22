"""Rust side of ``profile`` / ``compare`` — one tree-sitter parse per file.

The tallies the Python ``ast`` walk feeds the profiler, mapped to Rust: the
public API is the ``pub fn`` outside any impl; types stand in for classes and
list their ``pub`` methods; loops are ``for`` / ``while`` / ``loop``; imports
are the crates `use` lines start from; heavy-library calls are paths starting
with a configured ``heavy_libs`` name.
"""

import time

from audit_code.adapters.rust.phd import (
    PARSER,
    callee_path,
    function_name,
    path_segments,
)
from audit_code.adapters.rust.uses import expand_use
from audit_code.engines.polyglot.treepack import (
    ancestors,
    node_line,
    node_text,
    walk,
)

_LOOPS = frozenset({"for_expression", "while_expression", "loop_expression"})
_LOCAL_PATHS = frozenset({"crate", "self", "super"})


def _is_pub(node, src: bytes) -> bool:
    return any(
        c.type == "visibility_modifier" and node_text(c, src) == "pub"
        for c in node.children
    )


def _impl_type(function, src: bytes) -> str | None:
    """The type a method belongs to, or None for a free function."""
    for a in ancestors(function):
        if a.type == "impl_item":
            kind = a.child_by_field_name("type")
            return path_segments(kind, src)[-1] if kind is not None else None
        if a.type == "trait_item":
            return function_name(a, src)
        if a.type == "function_item":
            return None
    return None


def profile_file(src: bytes, rel: str, heavy_libs) -> dict:
    t0 = time.monotonic()
    root = PARSER.parse(src).root_node
    parse_seconds = time.monotonic() - t0
    public: list[dict] = []
    modules: dict[str, list[str]] = {}
    imports: set[str] = set()
    uses: dict[str, str] = {}
    functions = loops = compute_ops = 0
    for node in walk(root):
        kind = node.type
        if kind == "function_item":
            functions += 1
            name, owner = function_name(node, src), _impl_type(node, src)
            if not _is_pub(node, src):
                continue
            if owner is not None:
                modules.setdefault(owner, []).append(name)
            else:
                params = node.child_by_field_name("parameters")
                args = sum(c.type == "parameter" for c in params.named_children)
                public.append(
                    {"name": name, "file": rel, "line": node_line(node), "args": args}
                )
        elif kind in ("struct_item", "enum_item", "trait_item"):
            modules.setdefault(function_name(node, src), [])
        elif kind in _LOOPS:
            loops += 1
        elif kind == "use_declaration":
            arg = node.child_by_field_name("argument")
            for segs, name in expand_use(node_text(arg, src)) if arg else ():
                if segs[0] not in _LOCAL_PATHS:
                    imports.add(segs[0])
                    uses[name] = segs[0]
        elif kind == "call_expression":
            path = callee_path(node, src)
            if path and uses.get(path[0], path[0]) in heavy_libs:
                compute_ops += 1
    return {
        "functions": functions,
        "public": public,
        "modules": {name: sorted(fns) for name, fns in modules.items()},
        "loops": loops,
        "imports": imports,
        "compute_ops": compute_ops,
        "parse_seconds": parse_seconds,
    }
