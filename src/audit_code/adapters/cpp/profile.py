"""C and C++ side of ``profile`` / ``compare`` — one tree-sitter parse per file.

The tallies the Python ``ast`` walk feeds the profiler, mapped to C++: the
public API is the free functions other files can link to; classes list the
methods declared ``public``; loops are ``for`` / ``while`` / ``do``; imports
are the ``#include`` names; heavy-library calls are ones qualified with, or in
C prefixed by, a configured ``heavy_libs`` name.
"""

import time
from pathlib import PurePosixPath

from audit_code.adapters.cpp.phd import (
    PARSER,
    TEST_MACROS,
    callee_path,
    declared_function,
    function_path,
    has_specifier,
    in_anonymous_namespace,
    in_class,
    name_segments,
)
from audit_code.engines.polyglot.treepack import node_line, node_text, walk

_LOOPS = frozenset(
    {"for_statement", "for_range_loop", "while_statement", "do_statement"}
)
_PARAMETERS = frozenset({"parameter_declaration", "optional_parameter_declaration"})


def _public_methods(body, src: bytes, is_public: bool) -> list[str]:
    names = []
    for member in body.named_children:
        if member.type == "access_specifier":
            is_public = node_text(member, src).strip().startswith("public")
        elif is_public and (found := declared_function(member)) is not None:
            names.append(
                name_segments(found.child_by_field_name("declarator"), src)[-1]
            )
    return names


def profile_file(src: bytes, rel: str, heavy_libs) -> dict:
    t0 = time.monotonic()
    root = PARSER.parse(src).root_node
    parse_seconds = time.monotonic() - t0
    public: list[dict] = []
    modules: dict[str, list[str]] = {}
    imports: set[str] = set()
    functions = loops = compute_ops = 0
    for node in walk(root):
        kind = node.type
        if kind == "function_definition":
            functions += 1
            path = function_path(node, src)
            hidden = (
                in_class(node)
                or has_specifier(node, src, "static")
                or in_anonymous_namespace(node)
            )
            if path and path[0] not in TEST_MACROS and not hidden:
                params = declared_function(node).child_by_field_name("parameters")
                args = sum(c.type in _PARAMETERS for c in params.named_children)
                public.append(
                    {
                        "name": "::".join(path),
                        "file": rel,
                        "line": node_line(node),
                        "args": args,
                    }
                )
        elif kind in ("class_specifier", "struct_specifier"):
            name, body = node.child_by_field_name("name"), node.child_by_field_name(
                "body"
            )
            if name is not None and body is not None:
                modules.setdefault(node_text(name, src), []).extend(
                    _public_methods(body, src, kind == "struct_specifier")
                )
        elif kind in _LOOPS:
            loops += 1
        elif kind == "preproc_include":
            target = node.child_by_field_name("path")
            if target is not None:
                spec = PurePosixPath(node_text(target, src).strip('<>"'))
                imports.add(spec.with_suffix("").as_posix())
        elif kind == "call_expression":
            path = callee_path(node, src)
            head = path[0] if len(path) > 1 else "".join(path).split("_")[0]
            compute_ops += head in heavy_libs
    return {
        "functions": functions,
        "public": public,
        "modules": {name: sorted(set(fns)) for name, fns in modules.items()},
        "loops": loops,
        "imports": imports,
        "compute_ops": compute_ops,
        "parse_seconds": parse_seconds,
    }
