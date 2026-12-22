"""Rust's part of the import graph (`audit-test graph <file>`)."""

import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps
from audit_code.adapters.rust.crates import CrateIndex, enclosing, inline_modules
from audit_code.adapters.rust.source import mask_code, mask_comments
from audit_code.adapters.rust.uses import find_uses

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ('\\bextern\\s+\\"C\\"', "ffi", "c"),
    ("#\\[no_mangle\\]", "ffi", "c"),
)

_MOD_DECL = re.compile(
    r'(?:#\[\s*path\s*=\s*"(?P<path>[^"]+)"\s*\]\s*)?'
    r"(?:pub(?:\([^)]*\))?\s+)?\bmod\s+(?:r#)?(?P<name>\w+)\s*;"
)
# A path written out where it is used, with no `use` line.
_INLINE_PATH = re.compile(r"\b(?:crate|super|self)(?:::\w+)+")


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    path = path.resolve()
    if "index" not in state:
        state["index"] = CrateIndex(root, skip)
    index: CrateIndex = state["index"]
    info = index.files.get(path)
    if info is None:
        return []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    text, code = mask_comments(raw), mask_code(raw)
    mods = inline_modules(code)
    found: list[Path] = []
    for m in _MOD_DECL.finditer(text):
        if m["path"]:
            target = (path.parent / m["path"]).resolve()
            if target.is_file():
                found.append(target)
            continue
        child = index.module(
            info, info.mod_path + enclosing(mods, m.start()) + (m["name"],)
        )
        if child is not None:
            found.append(child.path)
    paths = [(pos, segs) for pos, (segs, _name) in find_uses(code)]
    paths += [
        (m.start(), tuple(m.group().split("::"))) for m in _INLINE_PATH.finditer(code)
    ]
    for pos, segs in paths:
        hit = index.locate(info, enclosing(mods, pos), segs)
        if hit is not None:
            found.append(hit[0].path)
    return [str(p) for p in dict.fromkeys(found) if p != path]


IMPORTS = ImportSteps(
    extensions=(".rs",),
    resolve=_resolve,
    cross_patterns=_CROSS_PATTERNS,
)
