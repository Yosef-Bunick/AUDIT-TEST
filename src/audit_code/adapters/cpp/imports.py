"""C/C++'s part of the import graph (`audit-test graph <file>`)."""

import os
import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps
from audit_code.adapters.cpp.source import (
    EXTENSIONS,
    mask_comments,
)
from audit_code.core.config import is_build_dir

_INCLUDE = re.compile(r'(?m)^\s*#\s*include\s*(?P<open>["<])(?P<spec>[^">]+)[">]')
# Where projects keep the headers their build adds to the include path.
_INCLUDE_DIRS = ("", "include", "src", "inc")


class IncludeIndex:
    """Finds the project header an ``#include`` names.

    The real include path lives in the build system, so this looks beside the
    including file, then in the usual directories, then for the one project
    header whose path ends with what was written. Two matches is no answer.
    """

    def __init__(self, root: Path, skip: set[str]):
        self.root = root.resolve()
        self._by_name: dict[str, list[Path]] = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            here = Path(dirpath)
            dirnames[:] = sorted(
                d for d in dirnames if d not in skip and not is_build_dir(here, d)
            )
            for name in filenames:
                if name.endswith(EXTENSIONS):
                    self._by_name.setdefault(name, []).append(here / name)

    def find(self, including: Path, spec: str, quoted: bool) -> Path | None:
        parts = tuple(p for p in spec.replace("\\", "/").split("/") if p != ".")
        if quoted:
            beside = (including.parent / spec).resolve()
            if beside.is_file():
                return beside
        for d in _INCLUDE_DIRS:
            candidate = self.root / d / spec
            if candidate.is_file():
                return candidate.resolve()
        matches = [
            p
            for p in self._by_name.get(parts[-1], ())
            if p.relative_to(self.root).parts[-len(parts) :] == parts
        ]
        # `<string.h>` is the system's, even if some folder has a string.h
        if not quoted and len(parts) == 1:
            matches = [p for p in matches if p.parent.name in _INCLUDE_DIRS[1:]]
        return matches[0] if len(matches) == 1 else None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* includes."""
    path = path.resolve()
    if "index" not in state:
        state["index"] = IncludeIndex(root, set(skip))
    try:
        text = mask_comments(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return []
    found = [
        state["index"].find(path, m["spec"], m["open"] == '"')
        for m in _INCLUDE.finditer(text)
    ]
    return [str(p) for p in dict.fromkeys(found) if p is not None and p != path]


IMPORTS = ImportSteps(
    extensions=EXTENSIONS,
    resolve=_resolve,
    dialects=((".c", "c"), (".h", "c")),
)
