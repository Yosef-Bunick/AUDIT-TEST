"""C#'s part of the import graph (`audit-test graph <file>`)."""

import os
import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("\\[DllImport\\s*\\([\\\"']([^\\\"']+)", "ffi", "c"),
    ("\\bProcess\\.Start\\s*\\(\\s*[\\\"']([^\\\"']+)", "subprocess", ""),
)


def _parse_csharp_imports(filepath: Path) -> set[str]:
    """Extract using directives from a .cs file."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    imports: set[str] = set()
    for m in re.finditer(r"^using\s+((?:static\s+)?[\w.]+)", text, re.MULTILINE):
        imports.add(m.group(1))
    return imports


def _resolve_csharp_local(base_dir: Path, spec: str, target_root: Path) -> str | None:
    """Resolve a C# using directive to a .cs file."""
    ns = spec.replace("static ", "", 1)
    name = ns.split(".")[-1]  # last segment is usually the class name
    # Search for matching .cs file
    for dirpath, dirnames, filenames in os.walk(os.fspath(target_root)):
        dirnames[:] = [
            d for d in dirnames if d not in {".git", "bin", "obj", "node_modules"}
        ]
        for fn in filenames:
            if fn == f"{name}.cs" and fn.endswith(".cs"):
                return str(Path(dirpath) / fn)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [
        f
        for spec in _parse_csharp_imports(path)
        if (f := _resolve_csharp_local(base, spec, root))
    ]


IMPORTS = ImportSteps(
    extensions=(".cs",),
    resolve=_resolve,
    cross_patterns=_CROSS_PATTERNS,
)
