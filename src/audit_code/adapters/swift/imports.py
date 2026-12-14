"""Swift's part of the import graph (`audit-test graph <file>`)."""

import os
import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps


def _parse_swift_imports(filepath: Path) -> set[str]:
    """Extract import ModuleName from .swift files."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    imports: set[str] = set()
    for m in re.finditer(r"^import\s+(\w+)", text, re.MULTILINE):
        imports.add(m.group(1))
    return imports


def _resolve_swift_local(base_dir: Path, spec: str, target_root: Path) -> str | None:
    """Resolve a Swift module name to a .swift file by name matching."""
    for dirpath, dirnames, filenames in os.walk(os.fspath(target_root)):
        dirnames[:] = [
            d for d in dirnames if d not in {".git", "build", ".build", "DerivedData"}
        ]
        for fn in filenames:
            if fn == f"{spec}.swift":
                return str(Path(dirpath) / fn)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [
        f
        for spec in _parse_swift_imports(path)
        if (f := _resolve_swift_local(base, spec, root))
    ]


IMPORTS = ImportSteps(
    extensions=(".swift",),
    resolve=_resolve,
)
