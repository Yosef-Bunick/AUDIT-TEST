"""Kotlin's part of the import graph (`audit-test graph <file>`)."""

from pathlib import Path

from audit_code.adapters._language import ImportSteps
from audit_code.adapters.java.imports import (
    _parse_java_imports,
    _resolve_java_local,
)


def _resolve(path: Path, root: Path, skip: set[str], state: dict) -> list[str]:
    """Kotlin shares Java's import syntax and package layout, with its own
    source root and extensions as the fallback."""
    base = path.resolve().parent
    out = []
    for spec in _parse_java_imports(path):
        found = _resolve_java_local(base, spec, root)
        if found is None:
            # Kotlin: same package structure, different extension
            pkg = spec.replace("static ", "", 1)
            parts = pkg.split(".")
            for src_cand in [
                base,
                root / "src" / "main" / "kotlin",
                root / "src",
                root,
            ]:
                if not src_cand.exists():
                    continue
                c = src_cand.joinpath(*parts)
                for ext_try in (".kt", ".kts"):
                    cf = c.with_suffix(ext_try)
                    if cf.is_file():
                        found = str(cf)
                        break
                if found:
                    break
        if found:
            out.append(found)
    return out


IMPORTS = ImportSteps(
    extensions=(".kt", ".kts"),
    resolve=_resolve,
)
