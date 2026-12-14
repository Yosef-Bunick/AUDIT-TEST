"""Python's part of the import graph (`audit-test graph <file>`)."""

from pathlib import Path

from audit_code.adapters._language import ImportSteps

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (
        "\\bsubprocess\\.(?:run|call|Popen|check_output)\\s*\\(\\s*\\[[\\\"'][^\\\"']+[\\\"']\\s*,\\s*[\\\"']([^\\\"']+)",
        "subprocess",
        "",
    ),
    (
        "\\bsubprocess\\.(?:run|call|Popen|check_output)\\s*\\(\\s*[\\\"']([^\\\"']+)",
        "subprocess",
        "",
    ),
    ("\\bos\\.system\\s*\\(\\s*[\\\"']([^\\\"']+)", "subprocess", ""),
    ("\\bctypes\\.CDLL\\s*\\(|ctypes\\.cdll\\.", "ffi", "c"),
    ("\\bcffi\\.FFI\\s*\\(|cffi\\.dlopen\\s*\\(", "ffi", "c"),
)


def _parse_imports(filepath: Path) -> set[str]:
    """Extract local module names imported by a .py file."""
    import ast

    try:
        tree = ast.parse(filepath.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return set()

    pkg = _package_root(filepath)
    imports: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)

    # Resolve local modules: "audit_code.core.config" → ".../audit_code/core/config.py"
    resolved: set[str] = set()
    for name in imports:
        found = _resolve_local(pkg, name)
        if found:
            resolved.add(found)
    return resolved


def _package_root(filepath: Path) -> Path | None:
    """Walk up to find the project root (where pyproject.toml lives)."""
    d = filepath.resolve().parent
    while d != d.parent:
        if (d / "pyproject.toml").exists() or (d / "setup.py").exists():
            return d
        d = d.parent
    return None


def _resolve_local(pkg_root: Path | None, name: str) -> str | None:
    """Resolve an import name to an absolute .py path, or None if external."""
    if not pkg_root:
        return None
    # Common source roots: project root, or src/ subdirectory
    roots = [pkg_root]
    src = pkg_root / "src"
    if src.is_dir():
        roots.append(src)
    for root in roots:
        # Direct module: audit_code/config.py
        parts = name.split(".")
        candidate = root.joinpath(*parts).with_suffix(".py")
        if candidate.exists():
            return str(candidate)
        # Package: audit_code → audit_code/__init__.py
        candidate = root.joinpath(*parts) / "__init__.py"
        if candidate.exists():
            return str(candidate)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> set[str]:
    """Absolute paths of the project modules *path* imports."""
    return _parse_imports(path)


IMPORTS = ImportSteps(
    extensions=(".py",),
    resolve=_resolve,
    cross_patterns=_CROSS_PATTERNS,
)
