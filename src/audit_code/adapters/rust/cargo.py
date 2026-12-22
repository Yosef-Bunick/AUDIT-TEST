"""Finding the Cargo project a file belongs to, and running its suite."""

import re
from pathlib import Path

from audit_code.adapters.base import which

_WORKSPACE = re.compile(r"(?m)^\[workspace\b")


def project_dir(root: Path, rel: str) -> Path | None:
    """The directory to run cargo in for the file *rel*: its outermost
    workspace under *root*, else its own crate, else None."""
    nearest: Path | None = None
    workspace: Path | None = None
    here = (root / rel).parent
    while True:
        manifest = here / "Cargo.toml"
        if manifest.is_file():
            nearest = nearest or here
            if _WORKSPACE.search(
                manifest.read_text(encoding="utf-8", errors="replace")
            ):
                workspace = here
        if here == root or here == here.parent:
            return workspace or nearest
        here = here.parent


def project_dirs(root: Path, rels: list[str]) -> tuple[list[Path], list[str]]:
    """``(cargo directories, files outside any crate)`` for *rels*."""
    dirs: list[Path] = []
    loose: list[str] = []
    for rel in rels:
        found = project_dir(root, rel)
        if found is None:
            loose.append(rel)
        elif found not in dirs:
            dirs.append(found)
    return dirs, loose


def cargo_test(*extra: str) -> list[str]:
    """`cargo test` over the whole workspace, with *extra* flags."""
    return [which("cargo") or "cargo", "test", "-q", "--workspace", *extra]
