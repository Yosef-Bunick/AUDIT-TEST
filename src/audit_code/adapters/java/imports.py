"""Java's part of the import graph (`audit-test graph <file>`)."""

import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("\\bSystem\\.loadLibrary\\s*\\(", "ffi", "c"),
)


def _parse_java_imports(filepath: Path) -> set[str]:
    """Extract local package imports from a .java file."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    imports: set[str] = set()
    for m in re.finditer(r"^import\s+((?:static\s+)?[\w.]+)", text, re.MULTILINE):
        imports.add(m.group(1))
    return imports


def _resolve_java_local(base_dir: Path, spec: str, target_root: Path) -> str | None:
    """Resolve a Java import to a .java file path."""
    # Strip 'static ' prefix if present
    pkg = spec.replace("static ", "", 1)
    parts = pkg.split(".")
    # Walk up to find a source root (where the package tree starts)
    # Common source roots: src/main/java, src, .
    for src_candidate in [
        base_dir,  # relative to current file
        target_root / "src" / "main" / "java",
        target_root / "src",
        target_root,
    ]:
        if not src_candidate.exists():
            continue
        candidate = src_candidate.joinpath(*parts).with_suffix(".java")
        if candidate.is_file():
            return str(candidate)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [
        f
        for spec in _parse_java_imports(path)
        if (f := _resolve_java_local(base, spec, root))
    ]


IMPORTS = ImportSteps(
    extensions=(".java",),
    resolve=_resolve,
    cross_patterns=_CROSS_PATTERNS,
)
