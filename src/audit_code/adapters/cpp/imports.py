"""C/C++'s part of the import graph (`audit-test graph <file>`)."""

import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps


def _parse_c_imports(filepath: Path) -> set[str]:
    """Extract local #include directives from a C/C++ file."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    imports: set[str] = set()
    for m in re.finditer(r'#include\s+"([^"]+)"', text):
        imports.add(m.group(1))
    return imports


def _resolve_c_local(base_dir: Path, spec: str) -> str | None:
    """Resolve a #include "file.h" to an absolute path."""
    candidate = (base_dir / spec).resolve()
    if candidate.is_file():
        return str(candidate)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [f for spec in _parse_c_imports(path) if (f := _resolve_c_local(base, spec))]


IMPORTS = ImportSteps(
    extensions=(".c", ".h", ".cpp", ".hpp", ".cc", ".hh"),
    resolve=_resolve,
    dialects=((".c", "c"), (".h", "c")),
)
