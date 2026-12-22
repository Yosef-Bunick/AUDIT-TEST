"""Where Rust modules live: crates, module paths and the files behind them.

Shared by the import graph and the call graph, so `use crate::a::b` means the
same file in both.
"""

import os
import re
from collections.abc import Iterable
from pathlib import Path

from audit_code.core.config import is_build_dir
from audit_code.engines.polyglot.masking import brace_end

_PACKAGE = re.compile(r"(?ms)^\[package\](.*?)(?=^\[|\Z)")
_LIB = re.compile(r"(?ms)^\[lib\](.*?)(?=^\[|\Z)")
_NAME = re.compile(r'(?m)^\s*name\s*=\s*"([^"]+)"')
_INLINE_MOD = re.compile(r"\bmod\s+(?:r#)?(\w+)\s*\{")
_ROOT_STEMS = ("lib", "main")
# Every file directly in these directories is a crate root of its own.
_TARGET_DIRS = (("src", "bin"), ("tests",), ("benches",), ("examples",))

ModPath = tuple[str, ...]


def _crate_name(manifest: Path) -> str | None:
    """The name other crates import this one by."""
    try:
        text = manifest.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for table in (_LIB, _PACKAGE):
        section = table.search(text)
        name = _NAME.search(section[1]) if section else None
        if name:
            return name[1].replace("-", "_")
    return None


class ModuleFile:
    """One source file's place in the module tree."""

    __slots__ = ("path", "crate", "base", "mod_path", "is_root")

    def __init__(self, path: Path, crate: Path):
        rel = path.relative_to(crate).with_suffix("").parts
        target = next(
            (d for d in _TARGET_DIRS if rel[: len(d)] == d and len(rel) > len(d)), None
        )
        prefix = target or (("src",) if rel[0] == "src" and len(rel) > 1 else ())
        parts = rel[len(prefix) :]
        self.path, self.crate, self.base = path, crate, prefix
        self.is_root = len(parts) == 1 and (
            target is not None or parts[0] in _ROOT_STEMS
        )
        self.mod_path: ModPath = (
            () if self.is_root else parts[:-1] if parts[-1] == "mod" else parts
        )

    @property
    def tree(self) -> tuple[Path, ModPath]:
        """Files with the same tree can reach each other through `crate::`."""
        return self.crate, self.base


class CrateIndex:
    """Every Rust file of a project, by module path."""

    def __init__(self, root: Path, skip: Iterable[str] = ()):
        self.root = root.resolve()
        self.files: dict[Path, ModuleFile] = {}
        self.names: dict[str, Path] = {}  # crate name -> crate directory
        self._modules: dict[tuple[Path, ModPath, ModPath], ModuleFile] = {}
        self._roots: dict[tuple[Path, str], ModuleFile] = {}
        sources, crates = self._scan(set(skip))
        for path in sources:
            crate = next((p for p in path.parents if p in crates), self.root)
            info = ModuleFile(path, crate)
            self.files[path] = info
            if info.is_root and info.base in ((), ("src",)):
                self._roots[(crate, path.stem)] = info
            parts = path.relative_to(crate).with_suffix("").parts[len(info.base) :]
            if not (info.is_root and path.stem in _ROOT_STEMS):
                key = parts[:-1] if parts[-1] == "mod" else parts
                self._modules[(crate, info.base, key)] = info

    def _scan(self, skip: set[str]) -> tuple[list[Path], set[Path]]:
        sources: list[Path] = []
        crates: set[Path] = set()
        for dirpath, dirnames, filenames in os.walk(self.root):
            here = Path(dirpath)
            dirnames[:] = sorted(
                d for d in dirnames if d not in skip and not is_build_dir(here, d)
            )
            sources += [here / f for f in sorted(filenames) if f.endswith(".rs")]
            if "Cargo.toml" in filenames:
                name = _crate_name(here / "Cargo.toml")
                if name:
                    crates.add(here)
                    self.names.setdefault(name, here)
        return sources, crates

    def root_of(self, info: ModuleFile) -> ModuleFile | None:
        """The crate root `crate::` names from *info*."""
        if info.is_root:
            return info
        for stem in _ROOT_STEMS:
            found = self._roots.get((info.crate, stem))
            if found is not None and found.base == info.base:
                return found
        return None

    def module(self, info: ModuleFile, path: ModPath) -> ModuleFile | None:
        """The file that holds module *path* of the tree *info* is in."""
        if not path:
            return self.root_of(info)
        return self._modules.get((info.crate, info.base, path))

    def _own_library(self, info: ModuleFile, name: str) -> bool:
        """A library file cannot import itself by name; its tests, bins and
        main.rs can."""
        return (
            self.names[name] == info.crate
            and info.base in ((), ("src",))
            and info.path.stem != "main"
        )

    def locate(
        self, info: ModuleFile, inline: ModPath, segs: ModPath
    ) -> tuple[ModuleFile, ModPath] | None:
        """The file a path leads to, and the segments left inside that file.

        *inline* names the `mod x { ... }` blocks around the path. ``None``
        for std, dependencies, and names the file defines itself.
        """
        here = info.mod_path + inline
        first = segs[0]
        relative = False
        if first == "crate":
            full = segs[1:]
        elif first in ("self", "super"):
            full = here
            rest = segs
            while rest and rest[0] in ("self", "super"):
                if rest[0] == "super":
                    full = full[:-1]
                rest = rest[1:]
            full = full + rest
        elif first in self.names and not self._own_library(info, first):
            lib = self._roots.get((self.names[first], "lib"))
            if lib is None:
                return None
            info, full = lib, segs[1:]
        else:
            full, relative = here + segs, True
        for n in range(len(full), 0, -1):
            found = self.module(info, full[:n])
            if found is not None:
                if relative and n <= len(here):
                    return None
                return found, full[n:]
        root = None if relative else self.root_of(info)
        return (root, full) if root is not None else None


def inline_modules(code: str) -> list[tuple[int, int, str]]:
    """``(start, end, name)`` of each `mod x { ... }` in mask_code output."""
    return [
        (m.start(), brace_end(code, m.start()), m[1])
        for m in _INLINE_MOD.finditer(code)
    ]


def enclosing(mods: list[tuple[int, int, str]], pos: int) -> ModPath:
    """Names of the inline modules around offset *pos*, outermost first."""
    return tuple(name for start, end, name in mods if start < pos < end)
