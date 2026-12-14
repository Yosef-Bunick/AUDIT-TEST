"""Go's part of the import graph (`audit-test graph <file>`)."""

import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("\\bexec\\.Command\\s*\\(\\s*[\\\"']([^\\\"']+)", "subprocess", ""),
)


def _parse_go_imports(filepath: Path) -> set[str]:
    """Extract local package imports from a .go file."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    imports: set[str] = set()
    # import "pkg/path"  (single line)
    # import ( "a" ; "b" )  (multi-line block)
    for m in re.finditer(r'"([^"]+)"', text):
        pkg = m.group(1)
        # Skip stdlib (no dots in first segment) and external URLs
        if "." not in pkg.split("/")[0] and "/" in pkg:
            imports.add(pkg)
    return imports


def _resolve_go_local(base_dir: Path, spec: str) -> str | None:
    """Resolve a Go import path to a directory (go packages are dirs, not files)."""
    # Walk up to find go.mod, extract module path
    d = base_dir
    mod_root = None
    mod_path = ""
    while d != d.parent:
        gomod = d / "go.mod"
        if gomod.exists():
            mod_root = d
            # Extract module name from go.mod first line
            first = gomod.read_text(encoding="utf-8", errors="replace").split("\n")[0]
            if first.startswith("module "):
                mod_path = first[7:].strip()
            break
        d = d.parent
    if not mod_root or not mod_path:
        return None
    # If spec starts with module path, strip it
    if spec.startswith(mod_path):
        rel = spec[len(mod_path) :].lstrip("/")
        target = mod_root / rel
        if target.is_dir():
            return str(target)
    # Try relative to module root directly
    target = mod_root / spec
    if target.is_dir():
        return str(target)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [
        f for spec in _parse_go_imports(path) if (f := _resolve_go_local(base, spec))
    ]


IMPORTS = ImportSteps(
    extensions=(".go",),
    resolve=_resolve,
    cross_patterns=_CROSS_PATTERNS,
)
