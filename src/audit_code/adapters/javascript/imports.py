"""JavaScript/TypeScript's part of the import graph (`audit-test graph <file>`)."""

from pathlib import Path

from audit_code.adapters._language import ImportSteps

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (
        "\\bchild_process\\.(?:exec|spawn|fork|execSync|spawnSync)\\s*\\(\\s*[\\\"']([^\\\"']+)",
        "subprocess",
        "",
    ),
    ("\\b(?:exec|spawn|fork)\\s*\\(\\s*[\\\"']([^\\\"']+)", "subprocess", ""),
)


def _get_js_parser():
    """Lazy-load tree-sitter JS parser (same setup as ast_rules.py)."""
    try:
        import tree_sitter as _ts
        import tree_sitter_javascript as _tsjs
        import tree_sitter_typescript as _tsts
        from tree_sitter import Language as _Lang
    except ImportError:
        return None, None

    _js_lang = _Lang(_tsjs.language())
    _ts_lang = _Lang(_tsts.language_typescript())
    return _ts.Parser(_js_lang), _ts.Parser(_ts_lang)


def _parse_js_imports(filepath: Path) -> set[str]:
    """Extract local import paths from a .js/.ts file using tree-sitter."""
    js_parser, ts_parser = _get_js_parser()
    if js_parser is None or ts_parser is None:
        return set()

    parser = ts_parser if filepath.suffix in (".ts", ".tsx") else js_parser

    try:
        src = filepath.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()

    tree = parser.parse(src.encode())
    src_bytes = src.encode()
    imports: set[str] = set()

    for node in _walk_ts(tree.root_node):
        # ES module: import ... from 'specifier'
        if node.type == "import_statement":
            spec = _ts_child_by_field(node, "source")
            if spec and spec.type == "string":
                raw = _ts_string_value(spec, src_bytes)
                if raw and not raw.startswith(("@", "node:")) and "/" in raw:
                    imports.add(raw)
            continue

        if node.type != "call_expression":
            continue

        fn = _ts_child_by_field(node, "function")
        if fn is None:
            continue

        # Dynamic: import('specifier')
        if fn.type == "import":
            args = _ts_child_by_field(node, "arguments")
            if args:
                strings = [
                    c for c in args.children if c.is_named and c.type == "string"
                ]
                if strings:
                    raw = _ts_string_value(strings[0], src_bytes)
                    if raw and not raw.startswith(("@", "node:")) and "/" in raw:
                        imports.add(raw)
            continue

        # CJS: require('specifier')
        if fn.type == "identifier":
            name = src_bytes[fn.start_byte : fn.end_byte].decode()
            if name == "require":
                args = _ts_child_by_field(node, "arguments")
                if args:
                    strings = [
                        c for c in args.children if c.is_named and c.type == "string"
                    ]
                    if strings:
                        raw = _ts_string_value(strings[0], src_bytes)
                        if raw and not raw.startswith(("@", "node:")) and "/" in raw:
                            imports.add(raw)

    return imports


def _resolve_js_local(base_dir: Path, spec: str) -> str | None:
    """Resolve a JS/TS import spec relative to base_dir.

    './foo' → base_dir/foo.js | foo/index.js | foo.ts
    Returns absolute path as string, or None if unresolvable.
    """
    if spec.startswith(("@", "node:", "http:", "https:")):
        return None

    candidate = (base_dir / spec).resolve()

    # Exact match
    if candidate.is_file():
        return str(candidate)

    # Extension probing
    for ext in (
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        "/index.js",
        "/index.jsx",
        "/index.ts",
        "/index.tsx",
    ):
        probe = (
            Path(str(candidate) + ext)
            if not ext.startswith("/")
            else candidate / ext.lstrip("/")
        )
        if probe.is_file():
            return str(probe)

    return None


def _ts_child_by_field(node, field):
    """tree-sitter child_by_field_name that returns None on missing field."""
    try:
        return node.child_by_field_name(field)
    except Exception:
        return None


def _ts_string_value(node, src: bytes) -> str | None:
    """Extract the string value from a tree-sitter string node (strips quotes)."""
    try:
        raw = src[node.start_byte : node.end_byte].decode()
        if len(raw) >= 2 and raw[0] in ('"', "'", "`") and raw[-1] == raw[0]:
            return raw[1:-1]
        return raw
    except Exception:
        return None


def _walk_ts(node):
    """Yield all nodes in a tree-sitter tree (like _walk in ast_rules.py)."""
    yield node
    for child in node.children:
        yield from _walk_ts(child)


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [
        f for spec in _parse_js_imports(path) if (f := _resolve_js_local(base, spec))
    ]


IMPORTS = ImportSteps(
    extensions=(".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"),
    resolve=_resolve,
    dialects=((".ts", "typescript"), (".tsx", "typescript")),
    cross_patterns=_CROSS_PATTERNS,
)
