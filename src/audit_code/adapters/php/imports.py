"""PHP's part of the import graph (`audit-test graph <file>`)."""

import os
import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps


def _parse_php_imports(filepath: Path) -> set[str]:
    """Extract require/include + use Namespace from .php files."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    imports: set[str] = set()
    # require 'file.php', include 'file.php', require_once, include_once
    for m in re.finditer(r"(?:require|include)(?:_once)?\s*['\"]([^'\"]+)['\"]", text):
        p = m.group(1)
        if p.endswith(".php") and "/" in p:
            imports.add(p)
    # use Namespace\Class;
    for m in re.finditer(r"^use\s+([\w\\]+)", text, re.MULTILINE):
        imports.add(m.group(1))
    return imports


def _resolve_php_local(base_dir: Path, spec: str, target_root: Path) -> str | None:
    """Resolve PHP require/include or use to a file path."""
    # Relative path (require './foo.php')
    if spec.endswith(".php") and ("/" in spec or spec.startswith(".")):
        candidate = (base_dir / spec).resolve()
        if candidate.is_file():
            return str(candidate)
    # use Namespace\Class → Namespace/Class.php
    if "\\" in spec:
        parts = spec.replace("\\", "/").split("/")
        for dirpath, dirnames, filenames in os.walk(os.fspath(target_root)):
            dirnames[:] = [
                d for d in dirnames if d not in {".git", "vendor", "node_modules"}
            ]
            for fn in filenames:
                if fn == f"{parts[-1]}.php":
                    return str(Path(dirpath) / fn)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [
        f
        for spec in _parse_php_imports(path)
        if (f := _resolve_php_local(base, spec, root))
    ]


IMPORTS = ImportSteps(
    extensions=(".php", ".phtml"),
    resolve=_resolve,
)
