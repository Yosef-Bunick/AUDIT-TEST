"""OCaml side of ``profile`` / ``compare`` — one tree-sitter parse per file.

Produces the same tallies the Python ``ast`` walk feeds the profiler, mapped
to OCaml: functions are function-shaped ``let`` bindings (any depth); the
public API is the top-level ones an ``.mli`` exposes (all of them without an
``.mli``, ``_``-prefixed names excluded); modules stand in for classes, listing
their public functions; loops are ``for`` / ``while``; imports are the root
modules of ``open`` and every qualified path; heavy-library calls are
applications whose path starts with a configured ``heavy_libs`` name.
"""

import re
import time

import tree_sitter as ts
import tree_sitter_ocaml as tsocaml

from audit_code.adapters.ocaml.phd import _is_function_binding

_PARSER = ts.Parser(ts.Language(tsocaml.language_ocaml()))
_MLI_VAL = re.compile(r"(?m)^\s*(?:val|external)\s+([a-z_]\w*'*)")


def _text(node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _binding_name(node, src: bytes) -> str | None:
    pat = node.child_by_field_name("pattern")
    return _text(pat, src) if pat is not None and pat.type == "value_name" else None


def _top_functions(container, src: bytes):
    """Function bindings defined directly in *container* (a structure)."""
    for d in container.named_children:
        if d.type != "value_definition":
            continue
        for b in d.named_children:
            if b.type == "let_binding" and _is_function_binding(b):
                name = _binding_name(b, src)
                if name:
                    yield name, b


def profile_file(src: bytes, rel_path: str, mli: str | None, heavy_libs) -> dict:
    """Tallies for one ``.ml``; *mli* is its interface text, if any."""
    t0 = time.monotonic()
    root = _PARSER.parse(src).root_node
    parse_seconds = time.monotonic() - t0
    exported = set(_MLI_VAL.findall(mli)) if mli is not None else None

    public = [
        {
            "name": name,
            "file": rel_path,
            "line": b.start_point[0] + 1,
            "args": sum(c.type == "parameter" for c in b.children),
        }
        for name, b in _top_functions(root, src)
        if not name.startswith("_") and (exported is None or name in exported)
    ]
    functions = loops = compute_ops = 0
    imports: set[str] = set()
    modules: dict[str, list[str]] = {}
    stack = [root]
    while stack:
        n = stack.pop()
        t = n.type
        if t == "let_binding" and _is_function_binding(n):
            functions += 1
        elif t in ("for_expression", "while_expression"):
            loops += 1
        elif t in ("module_path", "extended_module_path") and (
            n.parent is None or n.parent.type not in ("module_path",)
        ):
            imports.add(_text(n, src).split(".")[0].strip())
        elif t == "module_binding":
            name = n.child_by_field_name("name") or next(
                (c for c in n.named_children if c.type == "module_name"), None
            )
            body = next((c for c in n.named_children if c.type == "structure"), None)
            if name is not None and body is not None:
                modules[_text(name, src)] = sorted(
                    fn for fn, _b in _top_functions(body, src) if not fn.startswith("_")
                )
        elif t == "application_expression":
            fn = n.child_by_field_name("function")
            if fn is not None and fn.type == "value_path":
                head = _text(fn, src).split(".")[0].strip()
                if "." in _text(fn, src) and head in heavy_libs:
                    compute_ops += 1
        stack.extend(n.children)
    return {
        "functions": functions,
        "public": public,
        "modules": modules,
        "loops": loops,
        "imports": imports,
        "compute_ops": compute_ops,
        "parse_seconds": parse_seconds,
    }
