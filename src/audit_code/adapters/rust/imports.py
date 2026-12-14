"""Rust's part of the import graph (`audit-test graph <file>`)."""

import re
from pathlib import Path

from audit_code.adapters._language import ImportSteps

# (pattern, edge_type, target_language_hint): subprocess / FFI calls
# written in this language; the graph engine tries them on every file.
_CROSS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ('\\bextern\\s+\\"C\\"', "ffi", "c"),
    ("#\\[no_mangle\\]", "ffi", "c"),
)


def _parse_rust_imports(filepath: Path) -> set[str]:
    """Extract local crate/module imports from a .rs file."""
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    imports: set[str] = set()
    # use crate::X::Y  |  use super::X  |  use self::X
    for m in re.finditer(r"\buse\s+(crate|super|self)::(\S+)", text):
        imports.add(f"{m.group(1)}::{m.group(2).rstrip(';')}")
    # mod foo;  (inline module declaration — resolves to foo.rs or foo/mod.rs)
    for m in re.finditer(r"\bmod\s+(\w+)\s*;", text):
        imports.add(f"mod:{m.group(1)}")
    return imports


def _resolve_rust_local(base_dir: Path, spec: str) -> str | None:
    """Resolve a Rust import to a file path."""
    if spec.startswith("mod:"):
        name = spec[4:]
        for candidate in [base_dir / f"{name}.rs", base_dir / name / "mod.rs"]:
            if candidate.is_file():
                return str(candidate)
        return None
    # crate::engine::core → src/engine/core.rs or src/engine/core/mod.rs
    if spec.startswith("crate::"):
        parts = spec[7:].split("::")
        # Walk up to find project root (where Cargo.toml lives)
        d = base_dir
        while d != d.parent and not (d / "Cargo.toml").exists():
            d = d.parent
        root = d if (d / "Cargo.toml").exists() else base_dir
        # Try src/ prefix first (most common), then root
        for prefix in ["src", ""]:
            r = root / prefix
            if not r.exists():
                continue
            path = r.joinpath(*parts)
            for candidate in [path.with_suffix(".rs"), path / "mod.rs"]:
                if candidate.is_file():
                    return str(candidate)
        return None
    # super::X → ../x.rs
    if spec.startswith("super::"):
        parts = spec[7:].split("::")
        d = base_dir
        for _ in range(parts.count("super") + 1 if "super" in spec else 1):
            d = d.parent
        path = d.joinpath(*[p for p in parts if p != "super"])
        for candidate in [path.with_suffix(".rs"), path / "mod.rs"]:
            if candidate.is_file():
                return str(candidate)
    return None


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Absolute paths of the project files *path* imports."""
    base = path.resolve().parent
    return [
        f
        for spec in _parse_rust_imports(path)
        if (f := _resolve_rust_local(base, spec))
    ]


IMPORTS = ImportSteps(
    extensions=(".rs",),
    resolve=_resolve,
    cross_patterns=_CROSS_PATTERNS,
)
