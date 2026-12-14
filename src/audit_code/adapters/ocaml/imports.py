"""OCaml's part of the import graph (`audit-test graph <file>`)."""

import os
import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps
from audit_code.adapters.ocaml.spec import mask_ocaml_comments

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ('\\bSys\\.command\\s*\\(?\\s*\\"([^\\"]+)', "subprocess", ""),
    ("\\bexternal\\s+[a-z_][\\w']*\\s*:[^=]*=\\s*\\\"", "ffi", "c"),
)


_OCAML_EXTS = frozenset({".ml", ".mli"})


# OCaml has no import statements: a module is used by naming it. Collect the
# head of every qualified path (`Foo.bar`, `Foo.(e)`), `open`/`include`
# targets, module aliases and functor arguments.
_OCAML_MODULE_REFS = (
    re.compile(r"(?<![.\w'])([A-Z][\w']*)\s*\."),
    re.compile(r"\b(?:open!?|include)\s+([A-Z][\w']*)"),
    re.compile(r"\bmodule\s+[A-Z][\w']*\s*(?::[^=\n]*)?=\s*([A-Z][\w']*)"),
    re.compile(r"[A-Z][\w']*\s*\(\s*([A-Z][\w']*)\s*\)"),
)


_OCAML_STRING_LIT = re.compile(r'"(?:[^"\\]|\\.)*"|\{([a-z_]*)\|.*?\|\1\}', re.S)


def _parse_ocaml_imports(filepath: Path) -> set[str]:
    """Module names referenced by a .ml/.mli file (comments and strings
    ignored). Names are returned as written; resolution decides which are
    project modules and which are stdlib/external."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    text = _OCAML_STRING_LIT.sub('""', mask_ocaml_comments(text))
    return {m.group(1) for rx in _OCAML_MODULE_REFS for m in rx.finditer(text)}


def _ocaml_module_index(root: Path, skip: set[str]) -> dict[str, list[Path]]:
    """Lower-cased module name → implementation (or interface-only) files."""
    found: dict[str, dict[str, Path]] = {}
    for dirpath, dirnames, filenames in os.walk(os.fspath(root)):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fname in filenames:
            p = Path(dirpath) / fname
            if p.suffix in _OCAML_EXTS:
                key = (p.stem.lower(), str(p.parent))
                # one entry per module: the .ml wins over its .mli
                slot = found.setdefault(key[0], {})
                if p.suffix == ".ml" or key[1] not in slot:
                    slot[key[1]] = p
    return {name: list(by_dir.values()) for name, by_dir in found.items()}


def _resolve_ocaml_local(
    filepath: Path, spec: str, index: dict[str, list[Path]]
) -> str | None:
    """Resolve module `spec` to a project file: same directory first (a dune
    library's own modules), else the unique project-wide match."""
    candidates = index.get(spec.lower(), [])
    if not candidates:
        return None
    same_dir = [c for c in candidates if c.parent == filepath.parent]
    pick = (
        same_dir[0] if same_dir else (candidates[0] if len(candidates) == 1 else None)
    )
    if pick is None or pick.with_suffix("") == filepath.with_suffix(""):
        return None  # ambiguous, or the file's own interface/implementation
    return str(pick)


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Project modules *path* names; the module index is built once per graph."""
    if "index" not in state:
        state["index"] = _ocaml_module_index(root, skip)
    index = state["index"]
    return [
        f
        for spec in _parse_ocaml_imports(path)
        if (f := _resolve_ocaml_local(path, spec, index))
    ]


IMPORTS = ImportSteps(
    extensions=(".ml", ".mli"),
    resolve=_resolve,
    cross_patterns=_CROSS_PATTERNS,
)
