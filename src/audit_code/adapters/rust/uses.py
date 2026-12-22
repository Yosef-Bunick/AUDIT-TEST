"""Rust `use` declarations: which local name stands for which path."""

import re

_USE = re.compile(r"\buse\s+([^;]+);")
_SPACE = re.compile(r"\s+")

# (path segments, local name); the name is "*" for a glob import.
UseEntry = tuple[tuple[str, ...], str]


def _split_top(group: str) -> list[str]:
    """Split a `{...}` body on its top-level commas."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(group):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(group[start:i])
            start = i + 1
    parts.append(group[start:])
    return [p for p in parts if p.strip()]


def expand_use(tree: str, prefix: tuple[str, ...] = ()) -> list[UseEntry]:
    """Flatten one use tree: `a::{b, c as d, e::*}` gives three entries."""
    tree = tree.strip()
    head, brace, rest = tree.partition("{")
    if brace:
        base = prefix + tuple(s.strip() for s in head.split("::") if s.strip())
        body = rest[: rest.rfind("}")]
        return [entry for part in _split_top(body) for entry in expand_use(part, base)]
    path, _, alias = _SPACE.sub(" ", tree).partition(" as ")
    segs = prefix + tuple(
        s.strip().removeprefix("r#") for s in path.split("::") if s.strip()
    )
    if segs and segs[-1] == "self" and len(segs) > 1:
        segs = segs[:-1]
    if not segs:
        return []
    return [(segs, alias.strip() or segs[-1])]


def find_uses(code: str) -> list[tuple[int, UseEntry]]:
    """``(offset, entry)`` for every use declaration in comment-free *code*."""
    return [
        (m.start(), entry) for m in _USE.finditer(code) for entry in expand_use(m[1])
    ]


def use_map(code: str) -> dict[str, tuple[str, ...]]:
    """``{local name: full path}`` for a file, globs left out."""
    return {name: segs for _pos, (segs, name) in find_uses(code) if name != "*"}
